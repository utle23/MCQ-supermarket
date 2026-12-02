"""
MCQ Supermarket — backend API (Flask blueprint + SQLite).

Per-store isolation is enforced on EVERY route. The API is exposed as a Flask
Blueprint so it can run standalone (local dev) OR be mounted inside the single
deployment app (flask_app.py) that also serves the frontend on the same origin.

Run standalone (local API only):
  cd server && python3 -m pip install -r requirements.txt
  python3 app.py            # http://localhost:8001
"""
import os, io, sys, json, time, secrets, base64, re, hmac, hashlib, urllib.request, urllib.error, unicodedata
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))   # so `import db` works when imported as server.app too
import db
import cloudstore
import ai
import statements
import temp_seed
import meat_catalog
import ssl as _ssl
try:
    import certifi as _certifi
    _TLS = _ssl.create_default_context(cafile=_certifi.where())
except Exception:
    _TLS = _ssl.create_default_context()
from flask import Blueprint, Flask, request, jsonify, send_file, abort, Response

api = Blueprint('api', __name__)

# ---------- helpers ----------
def current_auth():
    h = request.headers.get('Authorization', '')
    tok = h[7:] if h.startswith('Bearer ') else (request.args.get('token') or '')
    return db.auth_from_token(tok)

def require_auth():
    au = current_auth()
    if not au: abort(401)
    return au

def require_store(au, store_id):
    if store_id not in db.STORES: abort(404)
    if not db.can_access(au, store_id): abort(403)

def require_write(au):
    if not db.can_write(au): abort(403)   # Chú Ba (ba) is read-only

def uid(au):
    return (au['role'] + ':' + (au['store_id'] or '')) if au else 'system'

def who(au):
    """Human-readable audit identity: name + account/staff id + role."""
    if not au: return 'system'
    name = au.get('staff_name') or ''
    ident = au.get('account_id') or au.get('staff_id') or ''
    return ('%s (%s · %s)' % (name or au.get('role'), ident or '-', au.get('role') or '')).strip()

def db_safe(s):
    return ''.join(c if c.isalnum() else '-' for c in str(s).lower()).strip('-') or 'store'

# ---------- health ----------
@api.route('/api/health')
def health():
    size = os.path.getsize(db.DB_PATH) if os.path.exists(db.DB_PATH) else 0
    # cloud: which photo backend is live (no secrets) — lets the ImageKit migration be confirmed
    cloud = 'imagekit' if cloudstore.IK_ENABLED else 'local'
    # rev: which commit is live (Render sets RENDER_GIT_COMMIT) — lets deploys be confirmed
    # sso / people: whether the two MCQ DevOps secrets have landed on THIS service.
    # Booleans only — never the values — so a deploy can be confirmed from outside
    # without signing in, which is otherwise impossible: the ticket endpoint checks
    # the caller's login first and so always answers 401 to an anonymous probe.
    return jsonify(ok=True, time=db.now(), db_bytes=size, stores=len(db.STORES), cloud=cloud,
                   sso=bool(db.SSO_SECRET), people_api=bool(db.MASTER_API_KEY),
                   ai=(ai.MODEL if ai.configured() else None),
                   ai_notes=(ai.STRONG_MODEL if ai.configured() else None),
                   rev=(os.environ.get('RENDER_GIT_COMMIT') or '')[:8] or None)

# ---------- 9:30 PM daily digest, triggerable by an external cron (cron-job.org) ----------
# Protect with a shared secret in the URL: /api/cron/daily-digest?key=<CRON_SECRET>
# (&email=someone@x.com to test-send to one address). Runs in a background thread so the
# cron caller gets an instant 200 and never times out while 6 PDFs build + email.
@api.route('/api/cron/daily-digest', methods=['GET', 'POST'])
def cron_daily_digest():
    secret = os.environ.get('CRON_SECRET', '')
    if not secret or (request.args.get('key') or '') != secret:
        abort(403)
    override = request.args.get('email') or None
    import threading, daily_digest
    threading.Thread(target=lambda: daily_digest.run(override), daemon=True).start()
    return jsonify(ok=True, started=True, note='digest is building & emailing in the background')

# Proactive overdue-checklist alerts. Have cron-job.org hit this a few times across store
# hours (e.g. every 30 min) — it only alerts once per store/session/day after each deadline.
@api.route('/api/cron/overdue-check', methods=['GET', 'POST'])
def cron_overdue_check():
    secret = os.environ.get('CRON_SECRET', '')
    if not secret or (request.args.get('key') or '') != secret:
        abort(403)
    return jsonify(**db.check_overdue_and_alert())

# ---------- auth ----------
def _client_ip():
    xff = request.headers.get('X-Forwarded-For', '')
    return (xff.split(',')[0].strip() if xff else '') or request.remote_addr or 'unknown'

@api.route('/api/login', methods=['POST'])
def login():
    d = request.get_json(force=True, silent=True) or {}
    ip = _client_ip(); lid = d.get('id')
    lock = db.login_lock_remaining(ip, lid)
    if lock:
        mins = max(1, (lock + 59) // 60)
        return jsonify(ok=False, locked=True,
                       error='Too many failed attempts. Please wait %d minute%s and try again.'
                             % (mins, '' if mins == 1 else 's')), 429
    res = db.verify_login(d.get('mode'), d.get('store'), d.get('password'), login_id=lid)
    if isinstance(res, dict) and res.get('wrong_tab'):
        db.login_note_fail(ip, lid); time.sleep(0.4)
        return jsonify(ok=False, error='This ID belongs to a %s account — please use the %s tab.'
                       % (res['wrong_tab'], res['wrong_tab'])), 401
    if isinstance(res, dict) and res.get('need_id'):
        return jsonify(ok=False, error='Managers & Department Leads now sign in with their personal ID + password. Enter your 4-digit ID. No account yet? Ask Head Office to set up your access.'), 401
    if isinstance(res, dict) and res.get('archived'):
        db.login_note_fail(ip, lid); time.sleep(0.4)
        return jsonify(ok=False, error='This account has been archived — please contact your manager or Head Office to restore access.'), 403
    if not res:
        db.login_note_fail(ip, lid); time.sleep(0.4)   # slow down scripted guessing
        return jsonify(ok=False, error='Invalid credentials'), 401
    db.login_note_ok(ip, lid)
    role, store = res[0], res[1]
    meta = res[2] if len(res) > 2 else {}
    tok = db.issue_token(role, store, meta.get('staff_id'), meta.get('staff_name'), meta.get('account_id'))
    return jsonify(ok=True, token=tok, role=role, store=store, home_store=meta.get('home_store'),
                   staff_id=meta.get('staff_id'), staff_name=meta.get('staff_name'),
                   account_id=meta.get('account_id'), needs_profile=bool(meta.get('needs_profile')),
                   acct_admin=db.is_account_admin({'account_id': meta.get('account_id')}) if meta.get('account_id') else False,
                   stores=db.STORES if role in ('super', 'ba') else [store])

@api.route('/api/logout', methods=['POST'])
def logout_route():
    h = request.headers.get('Authorization', '')
    tok = h[7:] if h.startswith('Bearer ') else ''
    db.revoke_token(tok)
    return jsonify(ok=True)

# ---------- Deputy attendance (clock-in/out webhooks → lateness, warnings, inbox) ----------
def _deputy_norm(topic, d):
    """Normalise a Deputy timesheet payload into our attendance event. Deputy field names vary
    by install/version, so we accept several aliases and fall back gracefully."""
    def pick(*keys):
        for k in keys:
            if isinstance(d, dict) and d.get(k) not in (None, '', 0): return d.get(k)
        return None
    actual_start = db._to_epoch(pick('StartTime', 'Start', 'startTime', 'TimeStart'))
    actual_end   = db._to_epoch(pick('EndTime', 'End', 'endTime', 'TimeEnd'))
    sched_start  = db._to_epoch(pick('RosterStartTime', 'ScheduledStart', 'rosterStart', 'StartTimeScheduled'))
    sched_end    = db._to_epoch(pick('RosterEndTime', 'ScheduledEnd', 'rosterEnd', 'EndTimeScheduled'))
    # optionally enrich scheduled times from the linked Roster via the Deputy API (if configured)
    roster_id = pick('RosterId', 'Roster')
    if (sched_start is None) and roster_id and os.environ.get('DEPUTY_HOST') and os.environ.get('DEPUTY_TOKEN'):
        try:
            req = urllib.request.Request(
                os.environ['DEPUTY_HOST'].rstrip('/') + '/api/v1/resource/Roster/' + str(roster_id),
                headers={'Authorization': 'OAuth ' + os.environ['DEPUTY_TOKEN'], 'Accept': 'application/json'})
            ro = json.loads(urllib.request.urlopen(req, timeout=8, context=_TLS).read().decode())
            sched_start = db._to_epoch(ro.get('StartTime')); sched_end = db._to_epoch(ro.get('EndTime'))
        except Exception:
            pass
    event = 'clockout' if actual_end else 'clockin'
    meta = d.get('_DPMetaData') if isinstance(d, dict) else None
    name = pick('EmployeeName', 'DisplayName') or (meta.get('EmployeeName') if isinstance(meta, dict) else None)
    email = pick('EmployeeEmail', 'Email', 'email')
    emp = pick('Employee', 'EmployeeId')
    late = over = 0
    if event == 'clockin' and actual_start and sched_start:
        late = max(0, round((actual_start - sched_start) / 60))
    if event == 'clockout' and actual_end and sched_end:
        over = max(0, round((actual_end - sched_end) / 60))
    return {'ts_id': pick('Id', 'id'), 'event': event, 'deputy_employee': emp, 'name': name, 'email': email,
            'actual_start': str(actual_start or ''), 'actual_end': str(actual_end or ''),
            'scheduled_start': str(sched_start or ''), 'scheduled_end': str(sched_end or ''),
            'late_min': late, 'over_min': over}

def _fmt_hm(epoch):
    try: return time.strftime('%d %b %H:%M', time.gmtime(int(epoch) + 8 * 3600))   # Perth (UTC+8)
    except Exception: return ''

@api.route('/api/deputy/webhook', methods=['POST'])
def deputy_webhook():
    raw = request.get_data() or b''
    secret = os.environ.get('DEPUTY_WEBHOOK_SECRET', '')
    if secret:   # verify Deputy's signature when the private key is configured
        sig = request.headers.get('X-Deputy-Secret', '')
        calc = hmac.new(secret.encode(), raw, hashlib.sha256).hexdigest()
        if not hmac.compare_digest(calc, sig):
            abort(401)
    try: body = json.loads(raw.decode() or '{}')
    except Exception: return jsonify(ok=False, error='bad json'), 400
    topic = str(body.get('topic') or '')
    if 'timesheet' not in topic.lower() and body.get('data') is None:
        return jsonify(ok=True, ignored=topic)   # ack non-timesheet events
    data = body.get('data'); items = data if isinstance(data, list) else [data]
    processed = 0
    for d in items:
        if not isinstance(d, dict): continue
        ev = _deputy_norm(topic, d)
        m = db._match_staff_for_deputy(ev.get('email'), ev.get('name'), ev.get('deputy_employee'))
        if not m or not m.get('id'):
            continue   # employee not matched to any MCQ staff — skip (logged by count)
        ev['store_id'] = m['store']; ev['staff_id'] = m['id']; ev['staff_name'] = m['name']
        res = db.record_attendance(ev)
        processed += 1
        # notify the employee's inbox
        try:
            au = {'role': 'super', 'store_id': None, 'staff_id': None, 'staff_name': '⏱ Attendance'}
            _md = (d.get('_DPMetaData') or {}) if isinstance(d, dict) else {}
            _oui = _md.get('OperationalUnitInfo') or {}
            _dept = str((d.get('OperationalUnitName') if isinstance(d, dict) else '') or _oui.get('OperationalUnitName') or '')
            _loc = str((d.get('CompanyName') if isinstance(d, dict) else '') or _oui.get('CompanyName') or '')
            if ev['event'] == 'clockin' and res['late_min'] > db.LATE_GRACE_MIN:
                # full late pipeline: violation record + staff inbox + managers copy + email
                _deputy_late_effects(m, ev, res, dept_name=_dept, loc_name=_loc)
                continue
            if ev['event'] == 'clockout' and res['over_min'] > db.LATE_GRACE_MIN:
                # late clock-out → silent NON-violation record (management-only); no employee message
                _deputy_late_clockout(m, ev, dept_name=_dept, loc_name=_loc)
                continue
            if ev['event'] == 'clockin':
                subj = '✅ Clock-in recorded — on time'
                body_html = '<p>Thanks — you clocked in on time%s. Have a great shift! 💚</p>' % (' at ' + _fmt_hm(ev['actual_start']) if ev['actual_start'] else '')
            else:
                subj = '👋 Clock-out recorded'
                body_html = '<p>You clocked out%s. Thanks! 👋</p>' % (' at ' + _fmt_hm(ev['actual_end']) if ev['actual_end'] else '')
            db.send_message(au, ev['store_id'], 'message', subj, body_html, to_staff_id=ev['staff_id'], to_super=False, to_managers=False)
        except Exception:
            pass
    return jsonify(ok=True, processed=processed, received=len(items))

def _deputy_late_effects(m, ev, res, dept_name='', loc_name=''):
    """Everything that happens for ONE late clock-in (>10 min past the rostered start):
    a violation record in that store's Violation module (Khoi's 6-month ladder step),
    an inbox notice to the employee + a copy to the store's managers/super, and a
    branded email to the employee's gmail. `m` = matched MCQ staff {store,id,name,email}."""
    if db.vio_is_hidden(m.get('name')):
        return None                           # hidden from violations: no record, notice or email
    step = res.get('warning') or 'Verbal Discussion'
    nth = res.get('warning_number') or 1
    late = res.get('late_min') or 0
    at_hm = _fmt_hm(ev.get('actual_start')) if ev.get('actual_start') else ''
    sched_hm = _fmt_hm(ev.get('scheduled_start')) if ev.get('scheduled_start') else ''
    sev = 'Minor' if step == 'Verbal Discussion' else 'Serious' if step == 'Written Warning' else 'Major'
    desc = ('Clocked in %d minutes late%s%s%s%s.'
            % (late, (' at ' + at_hm) if at_hm else '', (' (rostered ' + sched_hm + ')') if sched_hm else '',
               (' · Location: ' + loc_name) if loc_name else '',
               (' · Deputy department: ' + dept_name) if dept_name else ''))
    rec = {'id': 'VIO-ATT-' + secrets.token_hex(4).upper(), 'created': db.now()[:16],
           'staffName': m.get('name') or '', 'store': m['store'], 'category': 'Late clock-in',
           'severity': sev, 'step': step, 'status': step, 'description': desc,
           'actionTaken': 'Automatic attendance monitor (Deputy)', 'followUpDate': '',
           'reportedBy': 'Attendance monitor', 'auto': True}
    try: db.add_violation_record(m['store'], rec)
    except Exception: pass
    icon = {'Verbal Discussion': '🟠', 'Written Warning': '🔴', 'Final Warning': '⛔', 'Termination Referral': '🚫'}.get(step, '🟠')
    subj = '%s Late clock-in — %d min · %s' % (icon, late, step)
    body_html = ('<p>You clocked in <b>%d minutes late</b>%s%s%s%s.</p>'
                 '<p>This is lateness <b>#%d</b> in the last 6 months → <b>%s</b>.</p>'
                 '<p>Reference %s · Please speak with your manager — if they accept your reason they will remove the violation. This is a formal record.</p>'
                 % (late, (' at <b>' + at_hm + '</b>') if at_hm else '',
                    (' (rostered ' + sched_hm + ')') if sched_hm else '',
                    (' · Location: <b>' + esc_html(loc_name) + '</b>') if loc_name else '',
                    (' · Deputy department: <b>' + esc_html(dept_name) + '</b>') if dept_name else '',
                    nth, step, rec['id']))
    au = {'role': 'super', 'store_id': None, 'staff_id': None, 'staff_name': '⏱ Attendance'}
    try:
        db.send_message(au, m['store'], 'violation', subj, body_html, to_staff_id=m['id'], to_super=True, to_managers=False)
        db.send_message(au, m['store'], 'message',
                        '⏱ %s — %s (late %dm, lateness #%d)' % (m.get('name') or '', step, late, nth),
                        body_html, to_managers=True, to_super=True)
    except Exception: pass
    email = str(m.get('email') or '').strip()
    if email and '@' in email:
        html = ('<div style="font-family:Arial,Helvetica,sans-serif;max-width:600px;margin:auto">'
                '<div style="background:linear-gradient(135deg,#0e9f6e,#0891b2);color:#fff;padding:18px 22px;border-radius:12px 12px 0 0">'
                '<b style="font-size:17px">MCQ Supermarket</b><div style="font-size:12px;opacity:.9">Attendance notice · %s</div></div>'
                '<div style="border:1px solid #e5e7eb;border-top:0;padding:20px 22px;border-radius:0 0 12px 12px;font-size:14px;line-height:1.65;color:#334155">'
                '<p>Dear %s,</p>%s<p style="color:#64748b;font-size:12px">Sent automatically from the MCQ attendance monitor (Deputy clock-in data). Do not reply.</p></div></div>'
                % (m['store'], m.get('name') or 'team member', body_html))
        try: _brevo_send([{'email': email, 'name': m.get('name') or email}],
                         'MCQ %s · Late clock-in — %s' % (m['store'], step), html)
        except Exception: pass
    return rec['id']

def _deputy_late_clockout(m, ev, dept_name='', loc_name='', created=None):
    """Clocked out PAST the rostered finish (> LATE_GRACE_MIN) → recorded in the store's
    Violation module as a NON-violation 'Late clock-out' entry so Super/Manager can see it.
    Deliberately SILENT: no employee notification, no email, and it never counts as a strike
    (Khoi's rule — clocking out late is not a violation, just tracked). `created` overrides the
    timestamp (used by the backfill so a historical entry is dated when it actually happened)."""
    if db.vio_is_hidden(m.get('name')):
        return None
    over = ev.get('over_min') or 0
    out_hm = _fmt_hm(ev.get('actual_end')) if ev.get('actual_end') else ''
    end_hm = _fmt_hm(ev.get('scheduled_end')) if ev.get('scheduled_end') else ''
    desc = ('Clocked out %d minutes past the rostered finish%s%s%s%s.'
            % (over, (' at ' + out_hm) if out_hm else '', (' (rostered ' + end_hm + ')') if end_hm else '',
               (' · Location: ' + loc_name) if loc_name else '',
               (' · Deputy department: ' + dept_name) if dept_name else ''))
    rec = {'id': 'ATT-OUT-' + secrets.token_hex(4).upper(), 'created': created or db.now()[:16],
           'staffName': m.get('name') or '', 'store': m['store'], 'category': 'Late clock-out',
           'severity': 'Info', 'step': '', 'status': 'Logged', 'description': desc,
           'actionTaken': 'Automatic attendance monitor (Deputy)', 'followUpDate': '',
           'reportedBy': 'Attendance monitor', 'auto': True, 'nonViolation': True}
    try: db.add_violation_record(m['store'], rec)
    except Exception: pass
    return rec['id']

def esc_html(s):
    return str(s or '').replace('&', '&amp;').replace('<', '&lt;').replace('>', '&gt;')

# ---------- Deputy POLLING (no webhook needed): cron-job.org hits this every ~10 min ----------
_dep_emp_cache = {}
def _deputy_get(host, token, path):
    req = urllib.request.Request(host + path, headers={'Authorization': 'OAuth ' + token, 'Accept': 'application/json'})
    return json.loads(urllib.request.urlopen(req, timeout=15, context=_TLS).read().decode())

def _deputy_employee_email(host, token, emp_id):
    """Employee email, cached. Deputy keeps it on Employee or on the linked Contact record."""
    key = str(emp_id)
    if key in _dep_emp_cache: return _dep_emp_cache[key]
    email = ''; name = ''
    try:
        e = _deputy_get(host, token, '/api/v1/resource/Employee/' + key)
        name = str(e.get('DisplayName') or e.get('FirstName', '') or '')
        for f in ('Email', 'EmailAddress'):
            if e.get(f): email = str(e[f]); break
        if not email and e.get('Contact'):
            c = _deputy_get(host, token, '/api/v1/resource/Contact/' + str(e['Contact']))
            for f in ('Email', 'Email1', 'Email2'):
                if c.get(f): email = str(c[f]); break
    except Exception:
        pass
    _dep_emp_cache[key] = (email, name)
    return email, name

def _deputy_poll():
    """Pull today's Deputy timesheets and run every NEW clock-in through the lateness
    pipeline. Only Deputy employees whose gmail (or exact name) exists in MCQ Staff
    Members are processed — everyone else is skipped, per store isolation."""
    host, token = db.deputy_cfg()
    if not host or not token:
        return {'error': 'Deputy not configured — POST /api/deputy/config {host, token} as Super', 'processed': 0}
    today = db.now()[:10]
    q = {'search': {'d': {'field': 'Date', 'type': 'eq', 'data': today}},
         'join': ['OperationalUnitObject'], 'max': 500}
    req = urllib.request.Request(host + '/api/v1/resource/Timesheet/QUERY',
                                 data=json.dumps(q).encode(),
                                 headers={'Authorization': 'OAuth ' + token, 'Content-Type': 'application/json', 'Accept': 'application/json'},
                                 method='POST')
    rows = json.loads(urllib.request.urlopen(req, timeout=25, context=_TLS).read().decode())
    if not isinstance(rows, list):
        return {'error': 'unexpected Deputy response', 'processed': 0}
    seen = skipped = late_n = over_n = processed = 0
    for t in rows:
        if not isinstance(t, dict): continue
        ts_id = str(t.get('Id') or '')
        actual_start = db._to_epoch(t.get('StartTime'))
        actual_end = db._to_epoch(t.get('EndTime'))
        if not ts_id or not actual_start: continue
        need_in = not db.attendance_seen(ts_id, 'clockin')
        co_rec = db.attendance_clockout(ts_id) if actual_end else None
        need_out = bool(actual_end) and co_rec is None
        # Deputy pre-fills EndTime with the ROSTERED end while a shift is still open, then swaps in
        # the REAL punch once the person clocks out. So a clock-out first seen at the rostered time
        # (over_min 0) must be RE-EVALUATED when Deputy's EndTime later changes — otherwise a genuine
        # late clock-out is recorded as on-time and never corrected (the bug: no Late clock-out data).
        co_changed = bool(actual_end) and co_rec is not None and int(co_rec.get('actual_end') or 0) != int(actual_end)
        if not need_in and not need_out and not co_changed: seen += 1; continue
        email, dep_name = _deputy_employee_email(host, token, t.get('Employee'))
        ou = t.get('OperationalUnitObject') if isinstance(t.get('OperationalUnitObject'), dict) else {}
        dept_name = str(ou.get('OperationalUnitName') or '')
        loc_name = str(ou.get('CompanyName') or '')   # Deputy location, e.g. "MCQ Supermarket Armadale"
        m = db._match_staff_for_deputy(email, dep_name, t.get('Employee'))
        if not m or not m.get('id'): skipped += 1; continue   # gmail not in MCQ → not ours to notify
        sched_start = sched_end = None
        if t.get('Roster'):
            try:
                ro = _deputy_get(host, token, '/api/v1/resource/Roster/' + str(t['Roster']))
                sched_start = db._to_epoch(ro.get('StartTime')); sched_end = db._to_epoch(ro.get('EndTime'))
            except Exception: pass
        if need_in:
            late = max(0, round((actual_start - sched_start) / 60)) if sched_start else 0
            ev = {'ts_id': ts_id, 'event': 'clockin', 'store_id': m['store'], 'staff_id': m['id'],
                  'staff_name': m['name'], 'deputy_employee': str(t.get('Employee') or ''),
                  'scheduled_start': sched_start, 'actual_start': actual_start,
                  'scheduled_end': sched_end, 'actual_end': None, 'late_min': late, 'over_min': 0}
            res = db.record_attendance(ev)
            processed += 1
            if res['late_min'] > db.LATE_GRACE_MIN:
                late_n += 1
                try: _deputy_late_effects(m, ev, res, dept_name=dept_name, loc_name=loc_name)
                except Exception: pass
        if need_out or co_changed:
            over = max(0, round((actual_end - sched_end) / 60)) if sched_end else 0
            ev = {'ts_id': ts_id, 'event': 'clockout', 'store_id': m['store'], 'staff_id': m['id'],
                  'staff_name': m['name'], 'deputy_employee': str(t.get('Employee') or ''),
                  'scheduled_start': sched_start, 'actual_start': actual_start,
                  'scheduled_end': sched_end, 'actual_end': actual_end, 'late_min': 0, 'over_min': over}
            if need_out:
                db.record_attendance(ev)
            else:                                   # Deputy updated the finish → correct the record
                db.update_clockout(ts_id, sched_end, actual_end, over)
            processed += 1
            # late clock-out → silent NON-violation record, ONCE per timesheet (dedup marker) so a
            # re-evaluation doesn't create duplicates
            if over > db.LATE_GRACE_MIN and not db.get_setting('lateout:' + ts_id):
                over_n += 1
                try:
                    _deputy_late_clockout(m, ev, dept_name=dept_name, loc_name=loc_name)
                    db.set_setting('lateout:' + ts_id, 1)
                except Exception: pass
    return {'processed': processed, 'late': late_n, 'overtime_reminders': over_n,
            'already_seen': seen, 'skipped_unmatched': skipped, 'timesheets': len(rows), 'date': today}

@api.route('/api/cron/deputy-late', methods=['GET', 'POST'])
def cron_deputy_late():
    secret = os.environ.get('CRON_SECRET', '')
    if not secret or (request.args.get('key') or '') != secret:
        abort(403)
    try:
        return jsonify(ok=True, **_deputy_poll())
    except Exception as e:
        return jsonify(ok=False, error=str(e)[:300]), 500

@api.route('/api/deputy/raw', methods=['GET'])
def deputy_raw():
    """Super-only debug: dump the RAW Deputy timesheet fields for a date so we can see whether the
    true (un-capped) clock-out punch is available in some field, or whether Deputy rounds the finish
    to the roster. ?date=YYYY-MM-DD (default today) & ?limit=N (default 6)."""
    au = require_auth()
    if au['role'] != 'super': abort(403)
    host, token = db.deputy_cfg()
    if not host or not token: return jsonify(ok=False, error='Deputy not configured')
    date = request.args.get('date') or db.now()[:10]
    limit = min(int(request.args.get('limit') or 6), 20)
    q = {'search': {'d': {'field': 'Date', 'type': 'eq', 'data': date}}, 'join': ['OperationalUnitObject'], 'max': 500}
    req = urllib.request.Request(host + '/api/v1/resource/Timesheet/QUERY', data=json.dumps(q).encode(),
        headers={'Authorization': 'OAuth ' + token, 'Content-Type': 'application/json', 'Accept': 'application/json'}, method='POST')
    rows = json.loads(urllib.request.urlopen(req, timeout=25, context=_TLS).read().decode())
    if not isinstance(rows, list): return jsonify(ok=False, error='unexpected Deputy response')
    out = []
    for t in rows[:limit]:
        if not isinstance(t, dict): continue
        # every scalar field + a Roster fetch so we can compare finish vs roster end
        flat = {k: v for k, v in t.items() if not isinstance(v, (dict, list))}
        ro = {}
        if t.get('Roster'):
            try:
                rr = urllib.request.Request(host + '/api/v1/resource/Roster/' + str(t['Roster']),
                    headers={'Authorization': 'OAuth ' + token, 'Accept': 'application/json'})
                rj = json.loads(urllib.request.urlopen(rr, timeout=15, context=_TLS).read().decode())
                ro = {k: rj.get(k) for k in ('StartTime', 'EndTime', 'StartTimeLocalized', 'EndTimeLocalized')}
            except Exception: pass
        out.append({'timesheet_fields': flat, 'roster': ro})
    return jsonify(ok=True, date=date, count=len(rows), samples=out)

def _deputy_backfill(days):
    """Re-scan the last `days` days of Deputy timesheets and, using the REAL (now-final) EndTime,
    correct each clock-out's over_min and create any missing 'Late clock-out' record (dated when it
    happened). Recovers late clock-outs that were first recorded at the rostered placeholder time.
    Idempotent: dedups the Late record per timesheet via a 'lateout:<ts_id>' marker."""
    host, token = db.deputy_cfg()
    if not host or not token: return
    base = time.time() + 8 * 3600
    scanned = updated = made = 0
    for dback in range(int(days)):
        date = time.strftime('%Y-%m-%d', time.gmtime(base - dback * 86400))
        try:
            q = {'search': {'d': {'field': 'Date', 'type': 'eq', 'data': date}}, 'join': ['OperationalUnitObject'], 'max': 500}
            req = urllib.request.Request(host + '/api/v1/resource/Timesheet/QUERY', data=json.dumps(q).encode(),
                headers={'Authorization': 'OAuth ' + token, 'Content-Type': 'application/json', 'Accept': 'application/json'}, method='POST')
            rows = json.loads(urllib.request.urlopen(req, timeout=25, context=_TLS).read().decode())
        except Exception:
            continue
        if not isinstance(rows, list): continue
        for t in rows:
            if not isinstance(t, dict): continue
            ts_id = str(t.get('Id') or '')
            actual_end = db._to_epoch(t.get('EndTime'))
            actual_start = db._to_epoch(t.get('StartTime'))
            if not ts_id or not actual_end: continue
            email, dep_name = _deputy_employee_email(host, token, t.get('Employee'))
            m = db._match_staff_for_deputy(email, dep_name, t.get('Employee'))
            if not m or not m.get('id'): continue
            ou = t.get('OperationalUnitObject') if isinstance(t.get('OperationalUnitObject'), dict) else {}
            dept_name = str(ou.get('OperationalUnitName') or ''); loc_name = str(ou.get('CompanyName') or '')
            sched_end = None
            if t.get('Roster'):
                try:
                    ro = _deputy_get(host, token, '/api/v1/resource/Roster/' + str(t['Roster']))
                    sched_end = db._to_epoch(ro.get('EndTime'))
                except Exception: pass
            over = max(0, round((actual_end - sched_end) / 60)) if sched_end else 0
            scanned += 1
            ev = {'ts_id': ts_id, 'event': 'clockout', 'store_id': m['store'], 'staff_id': m['id'], 'staff_name': m['name'],
                  'deputy_employee': str(t.get('Employee') or ''), 'scheduled_start': None, 'actual_start': actual_start,
                  'scheduled_end': sched_end, 'actual_end': actual_end, 'late_min': 0, 'over_min': over}
            co_rec = db.attendance_clockout(ts_id)
            if co_rec is None:
                db.record_attendance(ev); updated += 1
            elif int(co_rec.get('actual_end') or 0) != int(actual_end) or int(co_rec.get('over_min') or 0) != over:
                db.update_clockout(ts_id, sched_end, actual_end, over); updated += 1
            if over > db.LATE_GRACE_MIN and not db.get_setting('lateout:' + ts_id):
                try:
                    _deputy_late_clockout(m, ev, dept_name=dept_name, loc_name=loc_name, created=date + ' 00:00')
                    db.set_setting('lateout:' + ts_id, 1); made += 1
                except Exception: pass
    db.set_setting('deputy_backfill_result', {'scanned': scanned, 'updated': updated, 'late_records_made': made, 'days': days, 'at': db.now()[:16]})

@api.route('/api/deputy/backfill', methods=['POST', 'GET'])
def deputy_backfill():
    """Super-only: recover historical Late clock-outs from the last N days (default 7, max 30)."""
    au = require_auth()
    if au['role'] != 'super': abort(403)
    days = min(max(int(request.args.get('days') or 7), 1), 30)
    import threading
    threading.Thread(target=lambda: _deputy_backfill(days), daemon=True).start()
    return jsonify(ok=True, started=True, days=days, note='Backfill running in the background — check /api/deputy/status or the Violation module in ~1-2 min.')

@api.route('/api/deputy/status', methods=['GET'])
def deputy_status():
    """Deputy attendance monitor health + today's numbers. Super sees every store (plus a
    per-store breakdown, optionally ?store=X); a store Manager sees ONLY their own store."""
    au = require_auth()
    if au['role'] not in ('super', 'admin'): abort(403)
    host, token = db.deputy_cfg()
    last = db.get_setting('deputy_poll_slot')
    today = db.now()[:10]
    store = au.get('store_id') if au['role'] == 'admin' else (request.args.get('store') or None)
    if store and store not in db.STORES: store = None
    conn = db.connect()
    if store:
        rows = conn.execute("SELECT event,warning,over_min,store_id FROM attendance WHERE created_at LIKE ? AND store_id=?",
                            (today + '%', store)).fetchall()
    else:
        rows = conn.execute("SELECT event,warning,over_min,store_id FROM attendance WHERE created_at LIKE ?",
                            (today + '%',)).fetchall()
    conn.close()
    per = {}
    clockins = late = overs = 0
    for r in rows:
        s = r['store_id'] or '—'
        d = per.setdefault(s, {'clockins': 0, 'late': 0, 'over': 0})
        if r['event'] == 'clockin':
            clockins += 1; d['clockins'] += 1
            if (r['warning'] or ''): late += 1; d['late'] += 1
        elif r['event'] == 'clockout' and (r['over_min'] or 0) > db.LATE_GRACE_MIN:
            overs += 1; d['over'] += 1
    last_hm = _fmt_hm(float(last)) if last else None
    return jsonify(ok=True, configured=bool(host and token),
                   host=(host or None) if au['role'] == 'super' else None,
                   last_poll=last_hm, store=store,
                   clockins_today=clockins, late_today=late, overtime_today=overs,
                   stores=(per if au['role'] == 'super' and not store else None),
                   self_polling=not bool(os.environ.get('MCQ_NO_BG_POLL')))

@api.route('/api/deputy/config', methods=['POST'])
def deputy_config():
    """Super only: store the Deputy install URL + permanent token in the settings table
    (never in the repo). Validates the pair with a live /api/v1/me call."""
    au = require_auth()
    if au['role'] != 'super': abort(403)
    d = request.get_json(force=True, silent=True) or {}
    host = str(d.get('host') or '').strip().rstrip('/')
    token = str(d.get('token') or '').strip()
    if host and not host.startswith('http'): host = 'https://' + host
    if not host or not token: return jsonify(ok=False, error='host and token required'), 400
    try:
        me = _deputy_get(host, token, '/api/v1/me')
        who = str((me or {}).get('Name') or (me or {}).get('Login') or 'ok')
    except Exception as e:
        return jsonify(ok=False, error='Deputy rejected the host/token: ' + str(e)[:200]), 400
    db.set_setting('deputy_host', host)
    db.set_setting('deputy_token', token)
    db.write_audit(uid(au), 'ALL', 'save', 'deputy_config', host, None, {'who': who})
    return jsonify(ok=True, host=host, connected_as=who)

@api.route('/api/attendance/<store_id>/<staff_id>', methods=['GET'])
def attendance_view(store_id, staff_id):
    au = require_auth(); require_store(au, store_id)
    if au['role'] not in ('super', 'admin', 'staff') and str(au.get('staff_id') or '') != str(staff_id): abort(403)
    return jsonify(ok=True, stats=db.attendance_stats(store_id, staff_id))

# ---------- Face ID / passkey device credentials ----------
@api.route('/api/device/enroll', methods=['POST'])
def device_enroll():
    au = require_auth(); require_write(au)
    d = request.get_json(force=True, silent=True) or {}
    if not d.get('cred_id'): abort(400)
    res = db.enroll_device(au, d.get('cred_id'), d.get('label'))
    db.write_audit(uid(au), au.get('store_id') or '', 'enroll', 'device', res['device_id'], None, {'label': d.get('label')})
    return jsonify(ok=True, **res)

@api.route('/api/device/login', methods=['POST'])
def device_login():
    d = request.get_json(force=True, silent=True) or {}
    res = db.device_login(d.get('device_id'), d.get('secret'))
    if not res:
        time.sleep(0.8)   # slow down guessing
        return jsonify(ok=False, error='Face ID sign-in failed — please re-enrol on this device'), 401
    role, store, meta = res
    tok = db.issue_token(role, store, meta.get('staff_id'), meta.get('staff_name'), meta.get('account_id'))
    return jsonify(ok=True, token=tok, role=role, store=store, home_store=meta.get('home_store'),
                   staff_id=meta.get('staff_id'), staff_name=meta.get('staff_name'),
                   account_id=meta.get('account_id'), needs_profile=bool(meta.get('needs_profile')),
                   acct_admin=db.is_account_admin({'account_id': meta.get('account_id')}) if meta.get('account_id') else False,
                   stores=db.STORES if role in ('super', 'ba') else [store])

@api.route('/api/me')
def me():
    """Session restore: Android kills the browser tab while the camera app is open, wiping
    sessionStorage — but the sliding 7-day token survives in localStorage. The client boots,
    calls this with the token, and rebuilds the signed-in session instead of bouncing the
    person to the login page. Returns the same shape as /api/login (minus the token)."""
    au = require_auth()
    role, store = au['role'], au.get('store_id') or ''
    needs_profile, acct_admin, home_store = False, False, None
    aid = au.get('account_id')
    if aid:
        conn = db.connect()
        arow = conn.execute('SELECT store_id, needs_profile FROM accounts WHERE id=?', (str(aid),)).fetchone()
        conn.close()
        if arow:
            needs_profile = bool(arow['needs_profile'] if 'needs_profile' in arow.keys() else 0)
            if role == 'super' and (arow['store_id'] or '') in db.STORES: home_store = arow['store_id']
        try: acct_admin = bool(db.is_account_admin({'account_id': aid}))
        except Exception: acct_admin = False
    return jsonify(ok=True, role=role, store=store, home_store=home_store,
                   staff_id=au.get('staff_id'), staff_name=au.get('staff_name'),
                   account_id=aid, needs_profile=needs_profile, acct_admin=acct_admin,
                   stores=db.STORES if role in ('super', 'ba') else [store])

@api.route('/api/device/revoke', methods=['POST'])
def device_revoke():
    au = require_auth()
    d = request.get_json(force=True, silent=True) or {}
    ok = db.revoke_device(au, d.get('device_id'))
    if ok: db.write_audit(uid(au), au.get('store_id') or '', 'revoke', 'device', str(d.get('device_id')), None, None)
    return jsonify(ok=ok)

# ---------- account activation (Gmail must match the store's staff directory) ----------
@api.route('/api/activate/lookup', methods=['POST'])
def activate_lookup():
    d = request.get_json(force=True, silent=True) or {}
    if not d.get('email'): abort(400)
    return jsonify(ok=True, **db.activate_lookup(d.get('email')))

def _welcome_email_html(name, aid, password, access, store, app_url):
    first = (str(name or '').split(' ') or [''])[0].title() or 'there'
    chip = ('<span style="display:inline-block;background:#e7f7f0;color:#0e7a56;border:1px solid #b6ecd6;'
            'border-radius:999px;padding:4px 14px;font-weight:700;font-size:13px;margin:2px">%s</span>')
    chips = chip % ('🔑 ' + (access or 'Staff')) + ((chip % ('🏪 MCQ ' + store)) if store else '')
    return ('<div style="font-family:Arial,Helvetica,sans-serif;max-width:480px;margin:auto;color:#1f2937">'
            '<div style="background:linear-gradient(135deg,#f97316,#f59e0b);color:#fff;padding:26px 26px 22px;border-radius:16px 16px 0 0">'
            '<div style="font-size:20px;font-weight:800;letter-spacing:.02em">MCQ Supermarket</div>'
            '<div style="opacity:.92;font-size:14px;margin-top:3px">Your account is ready 🎉</div></div>'
            '<div style="border:1px solid #f1e3d4;border-top:none;border-radius:0 0 16px 16px;padding:26px;background:#fffdfa">'
            '<p style="font-size:15px;margin:0 0 6px"><b>Hi %s,</b> welcome aboard! 👋</p>'
            '<p style="color:#57534e;font-size:13.5px;margin:0 0 18px">Your MCQ Supermarket account has been activated. '
            'Here are your sign-in details — keep this email safe.</p>'
            '<div style="background:#fff7ed;border:1.6px dashed #fdba74;border-radius:14px;padding:18px;text-align:center;margin-bottom:10px">'
            '<div style="font-size:10px;font-weight:800;letter-spacing:.16em;color:#c2570f;text-transform:uppercase">Your ID</div>'
            '<div style="font-family:ui-monospace,Menlo,monospace;font-size:38px;font-weight:800;letter-spacing:.3em;color:#7c2d12;text-indent:.3em">%s</div></div>'
            '<div style="background:#fafaf9;border:1px solid #e7e5e4;border-radius:12px;padding:12px 16px;margin-bottom:14px">'
            '<span style="color:#78716c;font-size:12.5px;font-weight:700;margin-right:10px">PASSWORD</span>'
            '<span style="font-family:ui-monospace,Menlo,monospace;font-size:16px;font-weight:700;color:#1c1917">%s</span></div>'
            '<div style="text-align:center;margin-bottom:18px">%s</div>'
            '<a href="%s" style="display:block;text-align:center;background:linear-gradient(135deg,#f97316,#ea580c);color:#fff;'
            'text-decoration:none;font-weight:800;font-size:15px;padding:13px;border-radius:12px">Open the app →</a>'
            '<p style="color:#a8a29e;font-size:11.5px;margin:16px 0 0;text-align:center">Sign in with your ID + password. '
            'Keep this email private — anyone with these details can access your account.</p></div></div>'
            % (first, aid, password, chips, app_url))

@api.route('/api/activate', methods=['POST'])
def activate():
    d = request.get_json(force=True, silent=True) or {}
    if not d.get('email'): abort(400)
    res = db.activate_account(d.get('email'), password=d.get('password'))
    if res.get('error'):
        return jsonify(ok=False, error=res['error']), 400
    db.write_audit('activation', res.get('store') or '', 'create', 'account', res.get('id'), None, {'matched': res.get('matched')})
    # email the credentials to the person (nice to have — never blocks activation)
    emailed = False
    try:
        app_url = (request.url_root or '').rstrip('/') or 'https://mcq-supermarket.onrender.com'
        ok, _ = _brevo_send([{'email': d.get('email'), 'name': res.get('name') or d.get('email')}],
                            '🎉 Your MCQ Supermarket account — ID ' + str(res.get('id')),
                            _welcome_email_html(res.get('name'), res.get('id'), d.get('password'),
                                                res.get('tab'), res.get('store'), app_url))
        emailed = bool(ok)
    except Exception:
        pass
    return jsonify(ok=True, emailed=emailed, **res)

# ---------- central account management (account admin — Khoi Nguyen — only) ----------
def require_acct_admin():
    au = require_auth()
    if not db.is_account_admin(au): abort(403)
    return au

@api.route('/api/accounts', methods=['GET'])
def accounts_list():
    require_acct_admin()
    return jsonify(ok=True, accounts=db.list_accounts(request.args.get('q', '')))

@api.route('/api/dept-leads/<store_id>')
def dept_leads(store_id):
    au = require_auth(); require_store(au, store_id)
    return jsonify(ok=True, leads=db.get_dept_leads(store_id))

@api.route('/api/dept-lead/remove', methods=['POST'])
def dept_lead_remove():
    au = require_acct_admin()
    d = request.get_json(force=True, silent=True) or {}
    store = d.get('store'); require_store(au, store)
    res = db.remove_dept_lead(store, d.get('department'), d.get('email'))
    if res.get('error'):
        return jsonify(ok=False, error=res['error']), 400
    db.write_audit(uid(au), store, 'remove', 'dept-lead', res.get('id') or res.get('email'), None,
                   {'email': res.get('email'), 'department': res.get('department')})
    return jsonify(ok=True, **res)

@api.route('/api/checklist/submit', methods=['POST'])
def checklist_submit():
    au = require_auth(); require_write(au)
    d = request.get_json(force=True, silent=True) or {}
    sub = d.get('sub') or {}
    store = (sub.get('store') if au['role'] in ('super', 'ba') else au['store_id']) or au['store_id']
    if store not in db.STORES: abort(400)
    require_store(au, store)
    sub['store'] = store
    sid = db.save_checklist_submission(store, sub)
    if not sid: abort(400)
    dept = sub.get('dept') or sub.get('department')
    verified = str(sub.get('status') or '').strip().lower() == 'verified' or sub.get('verifiedBy')
    if verified:
        db.write_audit(uid(au), store, 'verify', 'checklist', sid, None,
                       {'dept': dept, 'session': sub.get('session'), 'by': sub.get('verifiedBy'), 'result': sub.get('overallResult')})
    else:
        db.write_audit(uid(au), store, 'submit', 'checklist', sid, None,
                       {'dept': dept, 'session': sub.get('session'), 'progress': sub.get('progress'), 'by': sub.get('by')})
    return jsonify(ok=True, id=sid)

@api.route('/api/staff/import', methods=['POST'])
def staff_import():
    au = require_auth(); require_write(au)
    if au['role'] not in ('super', 'admin'): abort(403)   # Super any store; Manager own store only
    d = request.get_json(force=True, silent=True) or {}
    rows = d.get('rows') or []
    allowed = None if au['role'] == 'super' else [au['store_id']]
    res = db.bulk_import_staff(rows, allowed_stores=allowed)
    db.write_audit(uid(au), au.get('store_id') or 'ALL', 'import', 'staff', 'csv', None,
                   {'added': len(res['added']), 'skipped': len(res['skipped']), 'errors': len(res['errors'])})
    return jsonify(ok=True, **res)

@api.route('/api/account/create', methods=['POST'])
def account_create():
    au = require_acct_admin()
    d = request.get_json(force=True, silent=True) or {}
    res = db.add_account(d.get('email'), d.get('name'), d.get('role'), d.get('store'), d.get('department'))
    if res.get('error'):
        return jsonify(ok=False, error=res['error']), 400
    db.write_audit(uid(au), d.get('store') or '', 'create', 'account', res.get('id'), None, {'email': d.get('email'), 'role': d.get('role')})
    return jsonify(ok=True, **res)

@api.route('/api/account/update', methods=['POST'])
def account_update():
    au = require_acct_admin()
    d = request.get_json(force=True, silent=True) or {}
    patch = d.get('patch') or {}
    ok = db.update_account(d.get('id'), patch)
    if isinstance(ok, dict) and ok.get('error'):
        return jsonify(ok=False, error=ok['error']), 400
    db.write_audit(who(au), '', 'update', 'account', str(d.get('id')), None, {'fields': list(patch.keys())})
    # switching an account off/on, or renaming it, is news MCQ DevOps needs
    try:
        if ok:
            person = db.person_by_account(d.get('id'))
            if person:
                if 'activated' in patch:
                    db.notify_devops(person, 'reactivated' if person.get('active') else 'deactivated')
                elif {'name', 'email', 'store_id', 'role'} & set(patch.keys()):
                    db.notify_devops(person, 'updated')
    except Exception:
        pass
    return jsonify(ok=bool(ok))

@api.route('/api/account/delete', methods=['POST'])
def account_delete():
    au = require_acct_admin()
    d = request.get_json(force=True, silent=True) or {}
    gone = None
    try: gone = db.person_by_account(d.get('id'))
    except Exception: gone = None
    db.delete_account(d.get('id'))
    db.write_audit(uid(au), '', 'delete', 'account', str(d.get('id')), None, None)
    if gone:
        gone['active'] = False
        db.notify_devops(gone, 'deactivated')
    return jsonify(ok=True)

@api.route('/api/accounts/staff-sync', methods=['POST'])
def accounts_staff_sync():
    """Super only. mode='audit' → per-store report of Account↔Staff mismatches (read-only);
    mode='fix' → create/relink the missing staff profiles and return what was fixed."""
    au = require_auth()
    if au['role'] != 'super': abort(403)
    d = request.get_json(force=True, silent=True) or {}
    fix = (str(d.get('mode') or 'audit').lower() == 'fix')
    only = d.get('only') if isinstance(d.get('only'), list) else None
    res = db.staff_sync(fix=fix, only=only)
    if fix:
        db.write_audit(uid(au), 'ALL', 'sync', 'staff', 'accounts-staff-sync', None,
                       {'fixed': len(res.get('fixed') or []), 'only': only})
    return jsonify(ok=True, mode='fix' if fix else 'audit', **res)

@api.route('/api/account/password', methods=['POST'])
def account_password():
    au = require_auth()
    d = request.get_json(force=True, silent=True) or {}
    ok = db.set_own_password(au, d.get('password'))
    return (jsonify(ok=True) if ok else (jsonify(ok=False, error='Password must be at least 6 characters'), 400))

@api.route('/api/activation-status/<store_id>', methods=['GET'])
def activation_status(store_id):
    au = require_auth(); require_store(au, store_id)
    if au['role'] not in ('super', 'admin', 'staff'): abort(403)
    return jsonify(ok=True, status=db.activation_status(store_id))

# ---------- staff accounts (Manager/Super create & view individual employee logins) ----------
@api.route('/api/staff-account', methods=['POST'])
def staff_account():
    au = require_auth(); require_write(au)
    d = request.get_json(force=True, silent=True) or {}
    store = d.get('store'); require_store(au, store)
    acct = db.create_staff_account(store, d.get('staff_id'), d.get('name'), reset=bool(d.get('reset')))
    if not acct: abort(400)
    db.write_audit(uid(au), store, 'account', 'staff', str(d.get('staff_id')), None, {'reset': bool(d.get('reset'))})
    return jsonify(ok=True, account=acct)

@api.route('/api/staff-accounts/<store_id>', methods=['GET'])
def staff_accounts(store_id):
    au = require_auth(); require_store(au, store_id)
    if au['role'] not in ('super', 'admin'): abort(403)
    return jsonify(ok=True, accounts=db.get_staff_accounts(store_id))

@api.route('/api/staff-account/delete', methods=['POST'])
def staff_account_delete():
    au = require_auth(); require_write(au)
    d = request.get_json(force=True, silent=True) or {}
    store = d.get('store'); require_store(au, store)
    db.delete_staff_account(store, d.get('staff_id'))
    return jsonify(ok=True)

@api.route('/api/staff-profile', methods=['POST'])
def staff_profile():
    au = require_auth(); require_write(au)
    d = request.get_json(force=True, silent=True) or {}
    store = d.get('store'); require_store(au, store)
    sid = str(d.get('staff_id') or '')
    if not sid: abort(400)
    # employees & dept leads may only edit their OWN row; Manager/Super may edit anyone in their store
    if au['role'] in ('employee', 'staff') and str(au.get('staff_id') or '') != sid: abort(403)
    if au['role'] not in ('employee', 'staff', 'admin', 'super'): abort(403)
    patch = d.get('patch') or {}
    cur = db.update_staff_profile(store, sid, patch)
    if isinstance(cur, dict) and set(cur.keys()) == {'error'}:   # e.g. duplicate email in this store
        return jsonify(ok=False, error=cur['error']), 400
    db.write_audit(uid(au), store, 'profile', 'staff', sid, None, {'fields': list(patch.keys()) if isinstance(patch, dict) else []})
    return jsonify(ok=True, staff=cur)

# ---------- inbox / messaging ----------
# who may originate each kind of message
_MSG_ALLOWED = {
    'employee': {'feedback', 'issue', 'reply', 'message'},
    'staff':    {'feedback', 'issue', 'reply', 'message'},
    'admin':    {'feedback', 'issue', 'reply', 'document', 'violation', 'message'},
    'super':    {'feedback', 'issue', 'reply', 'document', 'violation', 'announcement', 'message'},
}

@api.route('/api/my-password', methods=['GET'])
def my_password():
    au = require_auth()
    info = db.get_my_password(au) or {}
    return jsonify(ok=True, password=info.get('password'), account=info or None)
@api.route('/api/message', methods=['POST'])
def message_send():
    au = require_auth(); require_write(au)   # Chú Ba (ba) can't send
    d = request.get_json(force=True, silent=True) or {}
    role = au['role']; kind = d.get('kind') or 'document'
    # store is pinned to the caller's own store; only Super may target another store —
    # except a 'message' (question), which may be aimed at another store's management mailbox
    store = d.get('store') if role == 'super' else au['store_id']
    if not store: store = au['store_id']
    if kind == 'reply' and d.get('thread_id') and db.thread_store(d.get('thread_id')):
        # a reply belongs to its THREAD's store (Super has no store of its own, and a sender
        # replying in a cross-store thread must land in that thread, not their home store).
        # Access rule: you may only reply to a thread you can actually see.
        if not db.thread_messages(au, d.get('thread_id')): abort(403)
        store = db.thread_store(d.get('thread_id'))
    elif kind == 'message' and role != 'super' and d.get('store') and d.get('store') != store:
        # deliberate cross-store question — mailbox delivery only, never a broadcast
        if d.get('store') not in db.STORES: abort(404)
        store = d.get('store'); d['to_store_all'] = False
    else:
        require_store(au, store)
    if kind not in _MSG_ALLOWED.get(role, set()): abort(403)
    res = db.send_message(au, store, kind, d.get('subject'), d.get('body_html'),
                          to_staff_id=d.get('to_staff_id'), to_store_all=bool(d.get('to_store_all')),
                          thread_id=d.get('thread_id'), to_super=d.get('to_super'), to_managers=d.get('to_managers'),
                          attachments=d.get('attachments'))
    return jsonify(ok=True, **res)

@api.route('/api/messages', methods=['GET'])
def messages_list():
    au = require_auth()
    return jsonify(ok=True, **db.list_messages(au))

@api.route('/api/messages/unread', methods=['GET'])
def messages_unread():
    au = require_auth()
    return jsonify(ok=True, unread=db.unread_count(au))

@api.route('/api/cleanup', methods=['POST'])
def cleanup():
    au = require_auth(); require_write(au)
    if au['role'] not in ('super', 'admin'): abort(403)
    d = request.get_json(force=True, silent=True) or {}
    before = str(d.get('before') or '')[:10]
    if not re.match(r'^\d{4}-\d{2}-\d{2}$', before): abort(400)
    kinds = [k for k in (d.get('kinds') or []) if k in ('photos', 'checklistSubs', 'scheduleHistory', 'binRecords')]
    if not kinds: abort(400)
    stores = db.STORES if (au['role'] == 'super' and d.get('store') in (None, '', 'ALL')) else [d.get('store') or au['store_id']]
    total = {}
    for s in stores:
        if s not in db.STORES: continue
        require_store(au, s)
        for k, n in db.cleanup_old(s, before, kinds).items():
            total[k] = total.get(k, 0) + n
    db.write_audit(uid(au), ','.join(stores), 'cleanup', 'data', before, None, total)
    return jsonify(ok=True, deleted=total)

@api.route('/api/message/delete', methods=['POST'])
def message_delete():
    au = require_auth(); require_write(au)
    if au['role'] not in ('super', 'admin', 'staff'): abort(403)   # employees cannot delete inbox messages
    d = request.get_json(force=True, silent=True) or {}
    ok = db.delete_message(au, d.get('id'))
    if ok: db.write_audit(uid(au), au.get('store_id') or '', 'delete', 'message', str(d.get('id')), None, None)
    return jsonify(ok=ok)

@api.route('/api/message/read', methods=['POST'])
def message_read():
    au = require_auth()
    d = request.get_json(force=True, silent=True) or {}
    db.mark_message_read(au, d.get('id'))
    return jsonify(ok=True, unread=db.unread_count(au))

@api.route('/api/thread/<thread_id>', methods=['GET'])
def thread_view(thread_id):
    au = require_auth()
    return jsonify(ok=True, messages=db.thread_messages(au, thread_id))

# ---------- announcements ----------
@api.route('/api/announcements', methods=['GET'])
def announcements_list():
    au = require_auth()
    return jsonify(ok=True, announcements=db.list_announcements(au))

@api.route('/api/announcement', methods=['POST'])
def announcement_post():
    au = require_auth(); require_write(au)
    if au['role'] not in ('super', 'admin', 'staff'): abort(403)   # Super + Manager + Dept Lead post; employees read-only
    d = request.get_json(force=True, silent=True) or {}
    store = d.get('store') or au['store_id']
    if store == 'ALL':
        if au['role'] != 'super': abort(403)              # only Super posts to ALL stores
    else:
        require_store(au, store)                           # Manager pinned to own store
    aid = db.post_announcement(au, store, d.get('title'), d.get('body_html'), d.get('image_id'), d.get('department'), d.get('attachments'))
    db.write_audit(uid(au), store, 'post', 'announcement', str(aid), None, {'title': d.get('title')})
    db.emit_event('announcements')
    # Gmail the matching staff (general → everyone in scope; a team announcement → only
    # staff labelled that role) — off the request thread so posting stays instant.
    try:
        _notify_announcement(store, d.get('title'), d.get('body_html'), d.get('department'),
                             (au.get('name') if isinstance(au, dict) else None) or store)
    except Exception:
        pass
    return jsonify(ok=True, id=aid)

@api.route('/api/announcement/update', methods=['POST'])
def announcement_update():
    au = require_auth(); require_write(au)
    if au['role'] not in ('super', 'admin', 'staff'): abort(403)
    d = request.get_json(force=True, silent=True) or {}
    ok = db.update_announcement(au, d.get('id'), d.get('title'), d.get('body_html'), d.get('image_id'), d.get('attachments'), d.get('department'), d.get('store'))
    if ok:
        db.write_audit(uid(au), au.get('store_id') or '', 'update', 'announcement', str(d.get('id')), None, {'title': d.get('title')})
        db.emit_event('announcements')
    return jsonify(ok=ok)

@api.route('/api/announcement/delete', methods=['POST'])
def announcement_delete():
    au = require_auth(); require_write(au)
    d = request.get_json(force=True, silent=True) or {}
    ok = db.delete_announcement(au, d.get('id'))
    if not ok: abort(403)
    db.emit_event('announcements')
    return jsonify(ok=True)

@api.route('/api/announcement/pin', methods=['POST'])
def announcement_pin():
    au = require_auth(); require_write(au)
    d = request.get_json(force=True, silent=True) or {}
    ok = db.set_announcement_pin(au, d.get('id'), bool(d.get('pinned')))
    if not ok: abort(403)
    db.emit_event('announcements')
    return jsonify(ok=True)

@api.route('/api/announcement/read', methods=['POST'])
def announcement_read():
    au = require_auth()   # any signed-in reader may acknowledge (Chú Ba read-only is fine here)
    d = request.get_json(force=True, silent=True) or {}
    ok = db.mark_announcement_read(au, d.get('id'))
    return jsonify(ok=bool(ok))

# ---------- store list / summary ----------
@api.route('/api/stores')
def stores():
    au = require_auth()
    conn = db.connect()
    rows = conn.execute('SELECT store_id, length(state_json) AS bytes, updated_at FROM store_state').fetchall()
    conn.close()
    by = {r['store_id']: {'bytes': r['bytes'] or 0, 'updated_at': r['updated_at']} for r in rows}
    visible = db.STORES if au['role'] in ('super', 'ba') else [au['store_id']]
    return jsonify(ok=True, stores=[
        {'id': s, 'name': s, 'bytes': by.get(s, {}).get('bytes', 0),
         'updated_at': by.get(s, {}).get('updated_at')} for s in visible])

# ---------- per-store state (records/subs/history normalized into tables; lean blob keeps the rest) ----------
@api.route('/api/state/<store_id>', methods=['GET'])
def get_state(store_id):
    au = require_auth(); require_store(au, store_id)
    # routine load carries only recent checklist history (the full history is fetched on demand
    # by the History / Data Management / Photo views) — keeps loads fast as submissions pile up.
    state = db.load_state(store_id, subs_recent_days=CK_SUBS_RECENT_DAYS)
    return jsonify(ok=True, store=store_id, state=state, updated_at=db.state_updated_at(store_id))

CK_SUBS_RECENT_DAYS = 45   # routine /api/state window for checklist submissions

@api.route('/api/checklist/history', methods=['GET'])
def checklist_history():
    """Full checklist submission history, loaded on demand when the user opens History /
       Data Management / Photo Gallery (so those views + their deletes see EVERYTHING,
       while the routine app load stays light)."""
    au = require_auth()
    store = request.args.get('store') or au.get('store_id') or ''
    if store in ('', 'ALL', 'All stores'):
        if au['role'] not in ('super', 'ba'): abort(403)   # only Super/Chú Ba see every store
        subs = db.all_checklist_subs()
    else:
        require_store(au, store)
        subs = db.checklist_subs_for(store)
    return jsonify(ok=True, store=store or 'ALL', subs=subs)

@api.route('/api/state/<store_id>', methods=['POST'])
def post_state(store_id):
    au = require_auth(); require_write(au); require_store(au, store_id)
    d = request.get_json(force=True, silent=True) or {}
    state = d.get('state', d)
    if isinstance(state, dict):
        state['store'] = store_id    # a client can never write another store's id
    bytes_saved = db.save_state(store_id, state, who(au), client=d.get('client'))
    # (no audit row for routine saves — every autosave would flood the log; meaningful
    #  events like task add/remove and submit/verify are audited on their own paths)
    return jsonify(ok=True, store=store_id, bytes=bytes_saved, updated_at=db.now())

# ---------- store config ----------
@api.route('/api/store-config/<store_id>', methods=['GET'])
def get_config(store_id):
    """Store Config shows the store's LIVE workspace in real time — the same checklist
    template / staff / schedule the store is using right now (from its state blob),
    not a separate copy."""
    au = require_auth(); require_store(au, store_id)
    state = db.load_state(store_id) or {}
    items = state.get('checklistItems')
    if isinstance(items, str):
        try: items = json.loads(items)
        except Exception: items = []
    sched = state.get('scheduleTasks')
    if isinstance(sched, str):
        try: sched = json.loads(sched)
        except Exception: sched = []
    cfg = {'store': store_id,
           'staff': state.get('staff') or [],
           'checklistItems': items if isinstance(items, list) else [],
           'scheduleTasks': sched if isinstance(sched, list) else [],
           'auditLogs': (state.get('auditLogs') or [])[:50]}
    return jsonify(ok=True, store=store_id, config=cfg)

@api.route('/api/store-config/<store_id>', methods=['POST'])
def post_config(store_id):
    """Saving Store Config applies straight to the store's LIVE workspace (template
    version-bumped so every device at that store picks it up) — one store only."""
    au = require_auth(); require_write(au); require_store(au, store_id)
    d = request.get_json(force=True, silent=True) or {}
    cfg = d.get('config', d)
    # apply_store_config now writes per-task add/remove audit rows (traced to this person);
    # no coarse "saved config" row — the audit log only keeps meaningful events.
    res = db.apply_store_config(store_id, cfg if isinstance(cfg, dict) else {}, who(au))
    # keep a copy in store_config as a change-history trail
    conn = db.connect()
    conn.execute("""INSERT INTO store_config(store_id,config_json,updated_at) VALUES(?,?,?)
                    ON CONFLICT (store_id) DO UPDATE SET config_json=excluded.config_json, updated_at=excluded.updated_at""",
                 (store_id, json.dumps(cfg), db.now()))
    conn.commit(); conn.close()
    return jsonify(ok=True, store=store_id, **res)

# ---------- message attachments (Gmail-style, 30 MB per file) ----------
MAX_FILE_BYTES = 30 * 1024 * 1024

@api.route('/api/file', methods=['POST'])
def post_file():
    au = require_auth(); require_write(au)
    f = request.files.get('file')
    if not f: abort(400)
    f.stream.seek(0, 2); size = f.stream.tell(); f.stream.seek(0)
    if size > MAX_FILE_BYTES:
        return jsonify(ok=False, error='File is larger than 30 MB'), 413
    store_id = au['store_id'] if au['role'] not in ('super', 'ba') else 'ALL'
    fid = 'f_' + time.strftime('%Y%m%d', time.gmtime(time.time() + 8 * 3600)) + '_' + secrets.token_hex(9)
    name = (f.filename or 'file').replace('/', '_').replace('\\', '_')[-120:]
    mime = f.mimetype or 'application/octet-stream'
    cloud = None; chunks = 0
    if cloudstore.ENABLED:
        data = f.read()
        # free-plan cap is 10MB/file: oversize images get recompressed, other oversize
        # files are split losslessly into parts and re-joined on download
        cloud, chunks, size, mime = cloudstore.put_file(fid, data, mime)
    else:
        folder = os.path.join(db.UPLOADS, '_files'); os.makedirs(folder, exist_ok=True)
        f.save(os.path.join(folder, fid + '.bin'))
    conn = db.connect()
    conn.execute('INSERT INTO files(id,store_id,name,mime,size,filename,created_at,cloud,chunks) VALUES(?,?,?,?,?,?,?,?,?)',
                 (fid, store_id, name, mime, size, fid + '.bin', db.now(), cloud, chunks))
    conn.commit(); conn.close()
    return jsonify(ok=True, id=fid, name=name, size=size, mime=mime)

@api.route('/api/file/<fid>', methods=['GET'])
def get_file(fid):
    au = require_auth()
    row = db.file_meta(fid)
    if not row: abort(404)
    if not db.can_download_file(au, fid): abort(403)
    cloud = row['cloud'] if 'cloud' in row.keys() else None
    if cloud and cloudstore.ENABLED:
        try: data = cloudstore.get_file(cloud, row['chunks'] if 'chunks' in row.keys() else 1)
        except Exception: abort(404)
        resp = Response(data, mimetype=row['mime'] or 'application/octet-stream')
        resp.headers['Content-Disposition'] = 'attachment; filename="%s"' % (row['name'] or 'file').replace('"', '')
    else:
        path = os.path.join(db.UPLOADS, '_files', row['filename'])
        if not os.path.isfile(path): abort(404)
        resp = send_file(path, mimetype=row['mime'] or 'application/octet-stream',
                         as_attachment=True, download_name=row['name'] or 'file')
    resp.headers['Cache-Control'] = 'private, max-age=31536000, immutable'   # ids are unique → cache hard
    return resp

# ---------- photos: files + metadata row ----------
# In-RAM LRU of recently-served photo bytes. A store's photos are viewed by SEVERAL devices
# (iPads + manager phones) within minutes of each other — only the FIRST view pays the cloud
# round-trip; every other device gets RAM speed. Photos are immutable (unique ids) and the
# route 404s on a missing DB row BEFORE consulting the cache, so deletes can't leak. Uploads
# warm the cache so devices syncing seconds later never wait on the cloud at all. Per-worker.
import collections as _coll, threading as _thr
_PC = _coll.OrderedDict()          # pid -> (bytes, mime)
_PC_LOCK = _thr.Lock()
_PC_MAX = 64 * 1024 * 1024         # per gunicorn worker
_PC_ONE = 2 * 1024 * 1024          # don't let one oversize image evict dozens of normal ones
_PC_SIZE = [0]

def _pc_get(pid):
    with _PC_LOCK:
        v = _PC.get(pid)
        if v is not None: _PC.move_to_end(pid)
        return v

def _pc_put(pid, data, mime):
    if not data or len(data) > _PC_ONE: return
    with _PC_LOCK:
        old = _PC.pop(pid, None)
        if old: _PC_SIZE[0] -= len(old[0])
        _PC[pid] = (data, mime)
        _PC_SIZE[0] += len(data)
        while _PC_SIZE[0] > _PC_MAX and _PC:
            _pid, (d, _m) = _PC.popitem(last=False)
            _PC_SIZE[0] -= len(d)

@api.route('/api/photos', methods=['POST'])
def post_photo():
    au = require_auth(); require_write(au)
    store_id = request.form.get('store_id') or (au['store_id'] if au['role'] != 'super' else None)
    if not store_id or store_id not in db.STORES: abort(400)
    require_store(au, store_id)
    f = request.files.get('image')
    data_url = request.form.get('dataUrl')
    pid = request.form.get('id') or ('p_' + time.strftime('%Y%m%d', time.gmtime(time.time() + 8 * 3600)) + '_' + secrets.token_hex(5))
    pid = ''.join(c for c in pid if c.isalnum() or c in '_-')[:40] or ('p_' + secrets.token_hex(5))
    mime = 'image/jpeg'; ext = 'jpg'; data = None
    if f:
        mime = f.mimetype or mime; ext = (f.filename.rsplit('.', 1)[-1] if '.' in (f.filename or '') else 'jpg')[:5]
        data = f.read()
    elif data_url and ',' in data_url:
        import base64
        head, b64 = data_url.split(',', 1)
        if 'png' in head: mime, ext = 'image/png', 'png'
        data = base64.b64decode(b64)
    else:
        abort(400)
    cloud = None
    if cloudstore.ENABLED:
        cloud = cloudstore.put_photo(pid, data)
    else:
        folder = os.path.join(db.UPLOADS, db_safe(store_id)); os.makedirs(folder, exist_ok=True)
        with open(os.path.join(folder, pid + '.' + ext), 'wb') as out: out.write(data)
    _pc_put(pid, data, mime)   # warm: other devices sync this photo within seconds
    meta = {'area': request.form.get('area', ''), 'equipment': request.form.get('equipment', '')}
    conn = db.connect()
    conn.execute('INSERT INTO photos(id,store_id,filename,mime,meta_json,created_at,cloud) VALUES(?,?,?,?,?,?,?) ON CONFLICT (id) DO UPDATE SET filename=excluded.filename, mime=excluded.mime, meta_json=excluded.meta_json, created_at=excluded.created_at, cloud=excluded.cloud',
                 (pid, store_id, pid + '.' + ext, mime, json.dumps(meta), db.now(), cloud))
    conn.commit(); conn.close()
    return jsonify(ok=True, id=pid)

@api.route('/api/photos/<photo_id>', methods=['GET'])
def get_photo(photo_id):
    au = require_auth()
    conn = db.connect()
    row = conn.execute('SELECT store_id,filename,mime,cloud FROM photos WHERE id=?', (photo_id,)).fetchone()
    allowed = False
    if row:
        allowed = db.can_access(au, row['store_id'])
        if not allowed:
            # a photo attached to an announcement is readable by that announcement's audience —
            # company-wide ('ALL') by everyone, a store post by that store's people.
            ann = conn.execute('SELECT store_id FROM announcements WHERE image_id=? LIMIT 1', (photo_id,)).fetchone()
            if ann and (ann['store_id'] == 'ALL' or db.can_access(au, ann['store_id'])):
                allowed = True
    conn.close()
    if not row: abort(404)
    if not allowed: abort(403)
    cloud = row['cloud'] if 'cloud' in row.keys() else None
    if cloud and cloudstore.ENABLED:
        hit = _pc_get(photo_id)
        if hit is not None:
            data, mime = hit
        else:
            try: data = cloudstore.get_photo(cloud)
            except Exception: abort(404)
            mime = row['mime'] or 'image/jpeg'
            _pc_put(photo_id, data, mime)
        resp = Response(data, mimetype=mime or 'image/jpeg')
    else:
        path = os.path.join(db.UPLOADS, db_safe(row['store_id']), row['filename'])
        if not os.path.isfile(path): abort(404)
        resp = send_file(path, mimetype=row['mime'])
    resp.headers['Cache-Control'] = 'private, max-age=31536000, immutable'   # photo ids are unique → cache hard so images don't re-download
    return resp

@api.route('/api/photos/<photo_id>', methods=['DELETE'])
def delete_photo_admin(photo_id):
    """Super-only: remove ONE photo everywhere — cloud asset, local file, DB row.
    (Admin remediation for a wrong/inappropriate photo; also test-data cleanup.)"""
    au = require_auth()
    if au['role'] != 'super': abort(403)
    conn = db.connect()
    row = conn.execute('SELECT store_id FROM photos WHERE id=?', (photo_id,)).fetchone()
    if not row:
        conn.close(); abort(404)
    existed = db._photo_row_delete(conn, row['store_id'], photo_id)
    conn.commit(); conn.close()
    return jsonify(ok=True, deleted=photo_id, existed=bool(existed))

@api.route('/api/audit/<store_id>', methods=['GET'])
def audit_trail(store_id):
    """Audit trail — a store Manager sees THEIR OWN store; Super sees any store or ALL.
    (Dept Leads / staff have no access.)"""
    au = require_auth()
    if au['role'] == 'admin':
        if store_id != (au.get('store_id') or ''): abort(403)   # manager locked to own store
    elif au['role'] != 'super':
        abort(403)
    limit = min(500, int(request.args.get('limit') or 300))
    return jsonify(ok=True, store=store_id, rows=db.list_audit(store_id, limit))

@api.route('/api/state-snapshots/<store_id>', methods=['GET'])
def state_snapshots(store_id):
    au = require_auth()
    if au['role'] != 'super': abort(403)
    conn = db.connect()
    rows = conn.execute("""SELECT id, created_at, created_by, length(state_json) AS bytes
                           FROM store_state_snapshots WHERE store_id=? ORDER BY id DESC LIMIT 30""", (store_id,)).fetchall()
    conn.close()
    return jsonify(ok=True, store=store_id, snapshots=[{k: r[k] for k in r.keys()} for r in rows])

@api.route('/api/state-snapshot/<store_id>/<int:sid>', methods=['GET'])
def state_snapshot(store_id, sid):
    au = require_auth()
    if au['role'] != 'super': abort(403)
    conn = db.connect()
    row = conn.execute('SELECT state_json, created_at, created_by FROM store_state_snapshots WHERE store_id=? AND id=?', (store_id, sid)).fetchone()
    conn.close()
    if not row: abort(404)
    return jsonify(ok=True, store=store_id, created_at=row['created_at'], created_by=row['created_by'],
                   state=json.loads(row['state_json']))

# ---------- history (normalized rows + state snapshots + audit) ----------
@api.route('/api/history/<store_id>')
def history(store_id):
    au = require_auth(); require_store(au, store_id)
    conn = db.connect()
    snaps = conn.execute("""SELECT id, created_at, created_by, length(state_json) AS bytes
                            FROM store_state_snapshots WHERE store_id=? ORDER BY id DESC LIMIT 30""", (store_id,)).fetchall()
    sched = conn.execute("""SELECT data_json, created_at FROM schedule_history WHERE store_id=? ORDER BY id DESC LIMIT 50""", (store_id,)).fetchall()
    audits = conn.execute("""SELECT action, entity_type, entity_id, user_id, created_at
                             FROM audit_logs WHERE store_id=? ORDER BY id DESC LIMIT 30""", (store_id,)).fetchall()
    conn.close()
    return jsonify(ok=True, store=store_id, snapshots=[dict(r) for r in snaps],
                   scheduleHistory=[json.loads(r['data_json']) for r in sched if r['data_json']],
                   audit=[dict(a) for a in audits])

# ---------- audit log ----------
@api.route('/api/audit-log', methods=['POST'])
def audit_log():
    au = require_auth(); require_write(au)
    d = request.get_json(force=True, silent=True) or {}
    store_id = d.get('store_id') or (au['store_id'] if au['role'] != 'super' else 'ALL')
    if au['role'] != 'super' and store_id != au['store_id']: abort(403)
    db.write_audit(uid(au), store_id, d.get('action', 'update'), d.get('entity_type', 'record'),
                   d.get('entity_id', ''), d.get('before_json'), d.get('after_json'))
    return jsonify(ok=True)

# ---------- explicit delete (save() now MERGES, so real deletes go through here) ----------
@api.route('/api/delete', methods=['POST'])
def delete_records():
    au = require_auth(); require_write(au)
    d = request.get_json(force=True, silent=True) or {}
    store = d.get('store_id')
    table = d.get('table')
    if table not in ('records', 'staff', 'checklist_submissions', 'bin_records', 'schedule_history'):
        abort(400)
    idcol = 'rec_id' if table == 'schedule_history' else 'id'
    # scope: a specific store (admin or super), or ALL stores (super only). NOTE: do NOT
    # require_store on the raw value first — 'ALL' is a valid super scope and would 404.
    all_stores = (au['role'] == 'super' and store not in db.STORES)
    if not all_stores:
        require_store(au, store)   # a real store → must be accessible
    scope = '' if all_stores else ' store_id=?'
    base = [] if all_stores else [store]
    conn = db.connect()
    tomb = []          # (store_id, id) pairs to tombstone so a stale device can't re-add them
    sub_photos = {}    # store -> {photo pids} of the submissions being deleted → free their ImageKit assets
    try:
        # collect the (store_id, id) of the rows being deleted FIRST — so a stale device that
        # still holds them in its blob can't resurrect them on its next save
        if table in ('records', 'staff', 'bin_records', 'checklist_submissions'):
            if d.get('all'):
                sel = conn.execute('SELECT store_id,id FROM ' + table + (' WHERE' + scope if scope else ''), base).fetchall()
            else:
                ids0 = [str(x) for x in (d.get('ids') or []) if x is not None]
                sel = []
                for chunk in [ids0[i:i+400] for i in range(0, len(ids0), 400)]:
                    if not chunk: continue
                    cond = (scope + ' AND' if scope else '') + ' id IN (' + ','.join('?'*len(chunk)) + ')'
                    sel += conn.execute('SELECT store_id,id FROM ' + table + ' WHERE' + cond, base + chunk).fetchall()
            tomb = [(r['store_id'], r['id']) for r in sel]
        # collect the photos of the submissions being deleted (to free them on ImageKit after)
        if table == 'checklist_submissions':
            if d.get('all'):
                psel = conn.execute('SELECT store_id,data_json FROM checklist_submissions' + (' WHERE' + scope if scope else ''), base).fetchall()
            else:
                ids0 = [str(x) for x in (d.get('ids') or []) if x is not None]
                psel = []
                for chunk in [ids0[i:i+400] for i in range(0, len(ids0), 400)]:
                    if not chunk: continue
                    cond = (scope + ' AND' if scope else '') + ' id IN (' + ','.join('?'*len(chunk)) + ')'
                    psel += conn.execute('SELECT store_id,data_json FROM checklist_submissions WHERE' + cond, base + chunk).fetchall()
            for r in psel:
                sub_photos.setdefault(r['store_id'], set()).update(db._submission_photo_ids(r['data_json']))
        if d.get('all'):
            conn.execute('DELETE FROM ' + table + (' WHERE' + scope if scope else ''), base)
        else:
            ids = [str(x) for x in (d.get('ids') or []) if x is not None]
            for chunk in [ids[i:i+400] for i in range(0, len(ids), 400)]:
                if not chunk: continue
                cond = (scope + ' AND' if scope else '') + ' ' + idcol + ' IN (' + ','.join('?'*len(chunk)) + ')'
                conn.execute('DELETE FROM ' + table + ' WHERE' + cond, base + chunk)
        conn.commit()
    finally:
        conn.close()
    if tomb:
        try: db.tombstone_records(tomb)   # make record deletions final across all devices
        except Exception: pass
    for _st, _pids in sub_photos.items():
        try: db.gc_submission_photos(_st, _pids)   # free the deleted submissions' ImageKit photos
        except Exception: pass
    db.write_audit(uid(au), store, 'delete', table, 'ALL' if d.get('all') else ','.join((d.get('ids') or [])[:5]), None, None)
    return jsonify(ok=True)

# ---------- settings (super-admin only): digest recipients, etc. ----------
@api.route('/api/settings', methods=['GET'])
def get_settings():
    au = require_auth()
    if au['role'] != 'super': abort(403)
    key = request.args.get('key') or ''
    if not key: abort(400)
    return jsonify(ok=True, key=key, value=db.get_setting(key, []))

@api.route('/api/settings', methods=['POST'])
def post_settings():
    au = require_auth()
    if au['role'] != 'super': abort(403)
    d = request.get_json(force=True, silent=True) or {}
    key = d.get('key') or ''
    if not key: abort(400)
    db.set_setting(key, d.get('value'))
    return jsonify(ok=True)

# ============================================================================
# TEMPERATURE CHECK — the butcher display check, live for every store.
#
#   * temp_check            ONE company-wide document: the title, the check
#                           rounds (time + unit type) and the units to measure.
#                           Every store sees and prints the same sheet.
#   * temp_logs(store,day)  each store's OWN readings, one row per day, so a
#                           food-safety record is kept and two stores checking
#                           at the same time never overwrite each other.
#
# Structural edits are applied HERE, one operation at a time, so two managers
# editing at once cannot clobber each other's change.
# ============================================================================
TEMP_DOC_KEY = 'temp_check'
TEMP_TYPES = ('fridge', 'coolroom', 'freezer')


def _temp_doc():
    doc = db.get_setting(TEMP_DOC_KEY, None)
    if not isinstance(doc, dict) or not isinstance(doc.get('items'), list) or not isinstance(doc.get('rounds'), list):
        doc = temp_seed.default_doc()
        db.set_setting(TEMP_DOC_KEY, doc)
        return doc
    # The seeded unit list changed. Bring a sheet NOBODY has edited up to date —
    # recognised by it still carrying exactly the units the first version shipped
    # with. A sheet someone has already shaped is never touched.
    fresh = temp_seed.default_doc()
    dirty = False
    if int(doc.get('seed') or 1) < temp_seed.SEED_VERSION:
        names = [i.get('name') for i in doc.get('items') or []]
        if names in temp_seed.LEGACY_ITEM_NAMES:
            doc['items'] = fresh['items']        # untouched sheet -> bring it up to date
            doc['rounds'] = fresh['rounds']
        # Beef FZ was dropped; only touch a received list nobody has reshaped
        rnames = [c.get('name') for c in doc.get('recvCategories') or []]
        if rnames in temp_seed.LEGACY_RECV_NAMES:
            doc['recvCategories'] = fresh['recvCategories']
        doc['seed'] = temp_seed.SEED_VERSION
        dirty = True
    # the sheet used to be one department. Fold it in as the first sheet and add
    # the ones shipped since, without disturbing what anyone has already shaped.
    if not isinstance(doc.get('sheets'), list) or not doc.get('sheets'):
        first = {'id': 'sh_butcher', 'name': 'Butcher',
                 'title': doc.get('title') or fresh['sheets'][0]['title'],
                 'rounds': doc.get('rounds') or fresh['sheets'][0]['rounds'],
                 'items': doc.get('items') or fresh['sheets'][0]['items']}
        doc['sheets'] = [first] + [sh for sh in fresh['sheets'] if sh['id'] != 'sh_butcher']
        dirty = True
    else:
        have = {sh.get('id') for sh in doc['sheets']}
        for sh in fresh['sheets']:
            if sh['id'] not in have:
                doc['sheets'].append(sh)         # a department added in a later release
                dirty = True
    # the goods-received half was added later; give an existing sheet its defaults
    for key in ('recvTitle', 'recvCategories', 'qualities', 'recvBlankRows'):
        if doc.get(key) in (None, '', [], {}):
            doc[key] = fresh[key]
            dirty = True
    first = (doc.get('sheets') or [{}])[0]
    if doc.get('title') != first.get('title') or doc.get('rounds') is not first.get('rounds'):
        doc['title'] = first.get('title'); doc['rounds'] = first.get('rounds'); doc['items'] = first.get('items')
    if dirty:
        db.set_setting(TEMP_DOC_KEY, doc)
    return doc


def _temp_clean(v, limit=80):
    return ' '.join(str(v or '').split())[:limit]


def _temp_time(v):
    """Accept 8:00, 08:00, 5:30 PM, 17:30 -> 'HH:MM' 24h, or '' when unreadable."""
    t = str(v or '').strip().upper()
    m = re.match(r'^(\d{1,2})[:.](\d{2})\s*(AM|PM)?$', t)
    if not m:
        return ''
    h, mi, ap = int(m.group(1)), int(m.group(2)), m.group(3)
    if ap == 'PM' and h < 12: h += 12
    if ap == 'AM' and h == 12: h = 0
    if not (0 <= h <= 23 and 0 <= mi <= 59):
        return ''
    return '%02d:%02d' % (h, mi)


def require_temp_edit(au):
    """Managers and Super shape the sheet; everyone else records readings only.
    It is ONE sheet for every store, so a casual edit changes it everywhere."""
    require_write(au)
    if au.get('role') not in ('admin', 'super'):
        abort(403)


def _apply_temp_op(doc, op):
    """Apply ONE edit. Returns (ok, message). Ids are never reused, so readings
    already recorded stay attached to the right line and check."""
    sheets = doc.setdefault('sheets', [])
    sheet = None
    for sh in sheets:
        if sh.get('id') == op.get('sheet'):
            sheet = sh; break
    if sheet is None and sheets:
        sheet = sheets[0]
    if sheet is None:
        sheet = {'id': 'sh1', 'name': 'Sheet', 'title': 'Temperature check', 'rounds': [], 'items': []}
        sheets.append(sheet)
    rounds = sheet.setdefault('rounds', [])
    items = sheet.setdefault('items', [])
    kind = op.get('op') or ''

    def find(lst, oid):
        for i, x in enumerate(lst):
            if x.get('id') == oid:
                return i, x
        return -1, None

    def move(lst, oid, direction):
        i, x = find(lst, oid)
        if not x: return False, 'not found'
        to = max(0, min(len(lst) - 1, i + (1 if direction == 'down' else -1)))
        lst.insert(to, lst.pop(i))
        return True, ''

    if kind == 'title.set':
        t = _temp_clean(op.get('title'), 90)
        if not t: return False, 'a title is required'
        sheet['title'] = t
        return True, ''

    # ---- sheets: one per department ----
    if kind == 'sheet.add':
        name = _temp_clean(op.get('name'), 40) or 'New department'
        sh = {'id': 'sh' + secrets.token_hex(5), 'name': name,
              'title': name.upper() + ' \u2014 TEMPERATURE CHECK',
              'rounds': [dict(r, id='tr' + secrets.token_hex(5)) for r in temp_seed.SHEETS[0]['rounds'][:1]],
              'items': [{'id': 'ti' + secrets.token_hex(5), 'name': 'Sample 1'}]}
        sheets.append(sh)
        return True, sh['id']

    if kind == 'sheet.rename':
        n = _temp_clean(op.get('name'), 40)
        if not n: return False, 'a name is required'
        sheet['name'] = n
        return True, ''

    if kind == 'sheet.move':
        i = sheets.index(sheet)
        to = max(0, min(len(sheets) - 1, i + (1 if op.get('dir') == 'down' else -1)))
        sheets.insert(to, sheets.pop(i))
        return True, ''

    if kind == 'sheet.del':
        if len(sheets) <= 1: return False, 'there must be at least one sheet'
        sheets.remove(sheet)
        return True, ''

    if kind == 'round.add':
        t = _temp_time(op.get('time')) or '08:00'
        typ = op.get('type') if op.get('type') in TEMP_TYPES else 'fridge'
        r = {'id': 'tr' + secrets.token_hex(5), 'name': _temp_clean(op.get('name'), 40) or 'New check',
             'time': t, 'type': typ}
        rounds.append(r)
        rounds.sort(key=lambda x: x.get('time') or '')
        return True, r['id']

    if kind == 'round.set':
        i, r = find(rounds, op.get('id'))
        if not r: return False, 'check not found'
        if 'name' in op:
            n = _temp_clean(op.get('name'), 40)
            if not n: return False, 'a name is required'
            r['name'] = n
        if 'time' in op:
            t = _temp_time(op.get('time'))
            if not t: return False, 'enter the time as 08:00 or 5:30 PM'
            r['time'] = t
        if 'type' in op:
            if op.get('type') not in TEMP_TYPES: return False, 'unknown unit type'
            r['type'] = op.get('type')
        return True, ''

    if kind == 'round.move':
        return move(rounds, op.get('id'), op.get('dir'))

    if kind == 'round.del':
        i, r = find(rounds, op.get('id'))
        if not r: return False, 'check not found'
        if len(rounds) <= 1: return False, 'the sheet needs at least one check'
        rounds.pop(i)
        return True, ''

    if kind == 'item.add':
        it = {'id': 'ti' + secrets.token_hex(5), 'name': _temp_clean(op.get('name')) or 'New unit'}
        at = op.get('index')
        if isinstance(at, int) and 0 <= at <= len(items):
            items.insert(at, it)
        else:
            items.append(it)
        return True, it['id']

    if kind == 'item.rename':
        i, it = find(items, op.get('id'))
        if not it: return False, 'unit not found'
        n = _temp_clean(op.get('name'))
        if not n: return False, 'a name is required'
        it['name'] = n
        return True, ''

    if kind == 'item.move':
        return move(items, op.get('id'), op.get('dir'))

    if kind == 'item.del':
        i, it = find(items, op.get('id'))
        if not it: return False, 'unit not found'
        if len(items) <= 1: return False, 'the sheet needs at least one unit'
        items.pop(i)
        return True, ''

    # ---- goods received: the categories that arrive at the back door ----
    recv = doc.setdefault('recvCategories', [])
    if kind == 'recvTitle.set':
        t = _temp_clean(op.get('title'), 90)
        if not t: return False, 'a title is required'
        doc['recvTitle'] = t
        return True, ''

    if kind == 'recv.add':
        typ = op.get('type') if op.get('type') in TEMP_TYPES else 'fridge'
        cat = op.get('catalog') if op.get('catalog') in meat_catalog.PRODUCTS else 'beef'
        c = {'id': 'rc' + secrets.token_hex(5), 'name': _temp_clean(op.get('name'), 40) or 'New category',
             'type': typ, 'catalog': cat}
        recv.append(c)
        return True, c['id']

    if kind == 'recv.set':
        i, c = find(recv, op.get('id'))
        if not c: return False, 'category not found'
        if 'name' in op:
            n = _temp_clean(op.get('name'), 40)
            if not n: return False, 'a name is required'
            c['name'] = n
        if 'type' in op:
            if op.get('type') not in TEMP_TYPES: return False, 'unknown unit type'
            c['type'] = op.get('type')
        if 'catalog' in op:
            if op.get('catalog') not in meat_catalog.PRODUCTS: return False, 'unknown product list'
            c['catalog'] = op.get('catalog')
        return True, ''

    if kind == 'recv.move':
        return move(recv, op.get('id'), op.get('dir'))

    if kind == 'recv.del':
        i, c = find(recv, op.get('id'))
        if not c: return False, 'category not found'
        if len(recv) <= 1: return False, 'the log needs at least one category'
        recv.pop(i)
        return True, ''

    if kind == 'recv.rows':
        n = op.get('rows')
        try: n = int(n)
        except Exception: return False, 'enter a number'
        if not (1 <= n <= 20): return False, 'between 1 and 20 blank lines'
        doc['recvBlankRows'] = n
        return True, ''

    if kind == 'doc.restore':
        fresh = temp_seed.default_doc()
        doc['sheets'] = fresh['sheets']
        doc['title'] = fresh['title']; doc['rounds'] = fresh['rounds']; doc['items'] = fresh['items']
        doc['seed'] = fresh['seed']
        doc['recvTitle'] = fresh['recvTitle']; doc['recvCategories'] = fresh['recvCategories']
        doc['qualities'] = fresh['qualities']; doc['recvBlankRows'] = fresh['recvBlankRows']
        return True, 'restored'

    return False, 'unknown operation'


@api.route('/api/violations/hidden', methods=['GET'])
def vio_hidden_get():
    """Names left out of the Violation module. Managers need it to warn before recording."""
    au = require_auth()
    if au.get('role') not in ('admin', 'super', 'staff'): abort(403)
    return jsonify(ok=True, names=db.vio_hidden_names(), canEdit=(au.get('role') == 'super'))


@api.route('/api/violations/hidden', methods=['POST'])
def vio_hidden_set():
    au = require_auth(); require_write(au)
    if au.get('role') != 'super': abort(403)
    d = request.get_json(force=True, silent=True) or {}
    if not isinstance(d.get('names'), list): return jsonify(ok=False, error='names must be a list'), 400
    before = db.vio_hidden_names()
    names = db.set_vio_hidden(d['names'])
    try: db.write_audit(who(au), 'ALL', 'update', 'vio-hidden', 'violations', {'names': before}, {'names': names})
    except Exception: pass
    for st in db.STORES:                       # every device reloads, so the change shows at once
        try: db.emit_event('state', st)
        except Exception: pass
    return jsonify(ok=True, names=names)


@api.route('/api/bin-config/<store_id>', methods=['POST'])
def bin_config_save(store_id):
    """A store's bin collection days and bin task list (Bin Checklist -> Edit). The only
    way these change: an autosave from another device can no longer roll them back."""
    au = require_auth()
    require_store(au, store_id)
    require_write(au)
    if au.get('role') not in ('admin', 'super'): abort(403)   # same people who see Edit
    d = request.get_json(force=True, silent=True) or {}
    res = db.save_bin_config(store_id, d.get('activeDays'), d.get('checklist'), who(au))
    if res.get('error'): return jsonify(ok=False, error=res['error']), 400
    return jsonify(ok=True, **res)


@api.route('/api/temp-check', methods=['GET'])
def get_temp_check():
    require_auth()
    return jsonify(ok=True, doc=_temp_doc(), ranges=temp_seed.RANGES, catalog=meat_catalog.PRODUCTS)


@api.route('/api/temp-check/op', methods=['POST'])
def post_temp_op():
    au = require_auth(); require_temp_edit(au)
    d = request.get_json(force=True, silent=True) or {}
    ops = d.get('ops') if isinstance(d.get('ops'), list) else []
    doc = _temp_doc()
    before = json.dumps(doc, sort_keys=True)
    last = ''
    for op in ops[:50]:
        if not isinstance(op, dict):
            continue
        ok, msg = _apply_temp_op(doc, op)
        if not ok:
            return jsonify(ok=False, error=msg, doc=_temp_doc()), 400
        last = msg
    doc['rev'] = int(doc.get('rev') or 0) + 1
    doc['updatedAt'] = db.now()
    doc['updatedBy'] = who(au)
    db.set_setting(TEMP_DOC_KEY, doc)
    try:
        db.write_audit(who(au), au.get('store_id') or 'ALL', 'update', 'tempCheck', 'sheet',
                       json.loads(before), {'rev': doc['rev'], 'title': doc.get('title')})
    except Exception:
        pass
    try:
        db.emit_event('tempcheck')   # other open devices pick the change up
    except Exception:
        pass
    return jsonify(ok=True, doc=doc, result=last)


@api.route('/api/temp-log/<store_id>', methods=['GET'])
def get_temp_log(store_id):
    au = require_auth(); require_store(au, store_id)
    day = _temp_day(request.args.get('day'))
    log = db.temp_log_get(store_id, day) or {'values': {}, 'note': '', 'recv': [], 'photos': []}
    log.setdefault('recv', []); log.setdefault('photos', [])
    log.setdefault('tempPhotos', []); log.setdefault('products', {})
    return jsonify(ok=True, day=day, log=log)


@api.route('/api/temp-log/<store_id>', methods=['POST'])
def post_temp_log(store_id):
    au = require_auth(); require_write(au); require_store(au, store_id)
    d = request.get_json(force=True, silent=True) or {}
    day = _temp_day(d.get('day'))
    values = d.get('values') if isinstance(d.get('values'), dict) else {}
    clean = {}
    for k, v in list(values.items())[:2000]:
        if not isinstance(v, dict):
            continue
        reading = _temp_clean(v.get('v'), 12)
        if not reading:
            continue
        clean[_temp_clean(k, 48)] = {'v': reading,
                                     'at': _temp_clean(v.get('at'), 8),
                                     'by': _temp_clean(v.get('by'), 40)}
    rows = []
    for r in (d.get('recv') if isinstance(d.get('recv'), list) else [])[:400]:
        if not isinstance(r, dict):
            continue
        row = {'id': _temp_clean(r.get('id'), 24) or ('rr' + secrets.token_hex(4)),
               'cat': _temp_clean(r.get('cat'), 24),
               'supplier': _temp_clean(r.get('supplier'), 60),
               'product': _temp_clean(r.get('product'), 80),
               'temp': _temp_clean(r.get('temp'), 12),
               'quality': _temp_clean(r.get('quality'), 24),
               'time': _temp_time(r.get('time')) or _temp_clean(r.get('time'), 8),
               'by': _temp_clean(r.get('by'), 40)}
        if row['supplier'] or row['product'] or row['temp'] or row['quality'] or row['by']:
            rows.append(row)
    photos = [_temp_clean(x, 48) for x in (d.get('photos') if isinstance(d.get('photos'), list) else [])[:24]]
    tphotos = [_temp_clean(x, 48) for x in (d.get('tempPhotos') if isinstance(d.get('tempPhotos'), list) else [])[:24]]
    # what was actually probed on each line that day — the sheet leaves it blank on purpose
    products = {}
    src = d.get('products') if isinstance(d.get('products'), dict) else {}
    for k, v in list(src.items())[:200]:
        name = _temp_clean(v, 60)
        if name:
            products[_temp_clean(k, 32)] = name
    log = {'values': clean, 'note': _temp_clean(d.get('note'), 400),
           'products': products, 'recv': rows,
           'photos': [x for x in photos if x], 'tempPhotos': [x for x in tphotos if x]}
    db.temp_log_save(store_id, day, log, who(au))
    return jsonify(ok=True, day=day, log=db.temp_log_get(store_id, day))


@api.route('/api/temp-log/<store_id>/range', methods=['GET'])
def get_temp_log_range(store_id):
    """Every day between two dates — the month report / audit trail."""
    au = require_auth(); require_store(au, store_id)
    start = _temp_day(request.args.get('from'))
    end = _temp_day(request.args.get('to'))
    if start > end:
        start, end = end, start
    return jsonify(ok=True, days=db.temp_log_range(store_id, start, end))


def _temp_day(v):
    v = str(v or '').strip()[:10]
    return v if re.match(r'^\d{4}-\d{2}-\d{2}$', v) else db.today_str()


# ============================================================================
# MASTER APP -> MCQ DevOps
#
# Three interfaces, per docs/Master App integration (SSO + API).md:
#   1. the sign-in ticket, minted here and posted to {DEVOPS_URL}/sso
#   2. GET /api/v1/people   the directory MCQ DevOps links its accounts against
#   3. the staff-changed webhook, fired from db._revoke_person_tokens and the
#      account activate / delete paths
#
# Both secrets live only in the Render dashboard. Without them every path here
# fails closed: no ticket, 401 on the directory, no webhook.
# ============================================================================


@api.route('/api/sso/devops-ticket', methods=['POST'])
def sso_devops_ticket():
    """Mint a 60-second sign-in ticket for whoever is signed in.

    The browser cannot build this: the secret never leaves the server. /go/devops
    calls this with the person's own token, then auto-submits the ticket to MCQ
    DevOps as a form POST (a GET link would leave the ticket in history and in
    the referrer)."""
    au = require_auth()
    if not db.sso_ready():
        return jsonify(ok=False, error='Single sign-on is not configured yet'), 503
    person = db.person_for_login(au)
    if not person:
        return jsonify(ok=False,
                       error='This sign-in is not linked to a person yet — ask Head Office '
                             'to set up your account, then try again'), 409
    if not person.get('active'):
        return jsonify(ok=False, error='This account is switched off'), 403
    now_s = int(time.time())
    payload = {
        'aud': 'mcq-tasks',
        'sub': person['id'],
        'staff_id': person.get('staff_id') or '',
        'name': person.get('name') or '',
        'email': person.get('email') or '',
        'store': person.get('store') or '',
        'position': person.get('position') or '',
        'active': True,
        'iat': now_s,
        'exp': now_s + 60,
        'nonce': secrets.token_hex(16),
    }
    nxt = str((request.get_json(force=True, silent=True) or {}).get('next') or '')
    # only a path on MCQ DevOps, never an absolute URL -> nothing to redirect away with
    if not nxt.startswith('/') or nxt.startswith('//'):
        nxt = ''
    return jsonify(ok=True, url=db.DEVOPS_URL + '/sso', ticket=db.sso_sign(payload), next=nxt[:200])


@api.route('/api/v1/people', methods=['GET'])
def api_v1_people():
    """The staff directory MCQ DevOps reads to link its own accounts.

    Accounts and staff in one list, each with `kind` and an `id` in the same
    shape as the ticket's `sub`, so a person linked here matches the person who
    signs in. Returns only the agreed fields: no passwords, nothing else."""
    want = db.MASTER_API_KEY
    sent = (request.headers.get('Authorization') or '')
    sent = sent[7:].strip() if sent.startswith('Bearer ') else ''
    if not want or not sent or not hmac.compare_digest(sent, want):
        return jsonify(ok=False, error='unauthorized'), 401
    inc = request.args.get('include_inactive') in ('1', 'true', 'yes')
    since = (request.args.get('updated_since') or '').strip() or None
    return jsonify(people=db.people_directory(include_inactive=inc, updated_since=since))


# ---- global "all-stores" notification recipients (one place, applies to every store) ----
# Read by EVERY signed-in device (a store's client needs it to know who also gets its alerts);
# only Super can change it. Fixes the slow per-store save and makes "receive from all stores" reliable.
@api.route('/api/notify-config', methods=['GET'])
def get_notify_config():
    require_auth()
    return jsonify(ok=True, config=db.get_setting('notify_all', {'recipients': []}))

@api.route('/api/notify-config', methods=['POST'])
def post_notify_config():
    au = require_auth()
    if au['role'] != 'super': abort(403)   # only Super manages the all-stores list
    d = request.get_json(force=True, silent=True) or {}
    cfg = d.get('config') or {}
    if not isinstance(cfg, dict) or not isinstance(cfg.get('recipients'), list): abort(400)
    # keep only clean recipient rows
    recips = [{'key': str(r.get('key') or ''), 'name': str(r.get('name') or ''), 'email': str(r.get('email') or ''),
               'issue': bool(r.get('issue')), 'vio': bool(r.get('vio')), 'checklist': bool(r.get('checklist'))}
              for r in cfg['recipients'] if isinstance(r, dict) and str(r.get('email') or '').strip()]
    db.set_setting('notify_all', {'recipients': recips})
    db.write_audit(uid(au), 'ALL', 'update', 'notify-config', 'all-stores', None, {'recipients': len(recips)})
    return jsonify(ok=True, config={'recipients': recips})

# ---------- email relay (Brevo) — API key stays on the SERVER, never in the frontend / repo ----------
_EMAIL_RE = re.compile(r'^[^@\s<>,;]+@[^@\s<>,;]+\.[^@\s<>,;]+$')


def _clean_cc(cc, to):
    """CC list from the browser: valid addresses only, none twice, none already in To."""
    seen = {str(r.get('email') or '').strip().lower() for r in (to or [])}
    out = []
    for r in (cc or [])[:20]:
        if isinstance(r, str): r = {'email': r}
        if not isinstance(r, dict): continue
        e = str(r.get('email') or '').strip()
        if not _EMAIL_RE.match(e) or e.lower() in seen: continue
        seen.add(e.lower())
        out.append({'email': e, 'name': str(r.get('name') or '').strip()[:80] or e})
    return out


def _brevo_send(recipients, subject, html, attachment=None, from_email=None, from_name=None, cc=None):
    """Send an email via Brevo. `recipients` = [{email,name}], `cc` likewise. Returns (ok, detail)."""
    key = os.environ.get('BREVO_API_KEY', '')
    to = [r for r in (recipients or []) if r.get('email')]
    if not to: return False, 'no recipients'
    if not key: return False, 'BREVO_API_KEY not set on the server'
    sender = {'email': from_email or os.environ.get('MCQ_FROM_EMAIL', 'mcqcafe.notify@gmail.com'),
              'name':  from_name  or os.environ.get('MCQ_FROM_NAME', 'MCQ Supermarket Notification')}
    payload = {'sender': sender,
               'to': [{'email': r['email'], 'name': r.get('name') or r['email']} for r in to],
               'subject': subject or 'MCQ Supermarket', 'htmlContent': html or ''}
    cc = _clean_cc(cc, to)
    if cc: payload['cc'] = cc
    if isinstance(attachment, list) and attachment:
        payload['attachment'] = [{'content': a.get('content'), 'name': a.get('name') or 'attachment.pdf'}
                                 for a in attachment if a.get('content')]
    req = urllib.request.Request('https://api.brevo.com/v3/smtp/email',
        data=json.dumps(payload).encode('utf-8'),
        headers={'api-key': key, 'content-type': 'application/json', 'accept': 'application/json'}, method='POST')
    try:
        with urllib.request.urlopen(req, timeout=15, context=_TLS) as resp:
            return (200 <= resp.status < 300), 'sent'
    except urllib.error.HTTPError as e:
        return False, 'brevo ' + str(e.code) + ' ' + e.read().decode('utf-8', 'ignore')[:200]
    except Exception as e:
        return False, str(e)

def _brevo_bcc(recipients, subject, html):
    """One announcement email to many staff WITHOUT exposing addresses (BCC), chunked to
       Brevo's per-message recipient limit. Best-effort: failures are swallowed."""
    key = os.environ.get('BREVO_API_KEY', '')
    rcpts = [r for r in (recipients or []) if r.get('email')]
    if not rcpts or not key: return
    sender = {'email': os.environ.get('MCQ_FROM_EMAIL', 'mcqcafe.notify@gmail.com'),
              'name':  os.environ.get('MCQ_FROM_NAME', 'MCQ Supermarket Notification')}
    for i in range(0, len(rcpts), 90):
        chunk = rcpts[i:i+90]
        payload = {'sender': sender,
                   'to': [{'email': sender['email'], 'name': sender['name']}],
                   'bcc': [{'email': r['email'], 'name': r.get('name') or r['email']} for r in chunk],
                   'subject': subject or 'MCQ Supermarket', 'htmlContent': html or ''}
        req = urllib.request.Request('https://api.brevo.com/v3/smtp/email',
            data=json.dumps(payload).encode('utf-8'),
            headers={'api-key': key, 'content-type': 'application/json', 'accept': 'application/json'}, method='POST')
        try:
            with urllib.request.urlopen(req, timeout=15, context=_TLS): pass
        except Exception:
            pass

def _esc_html(s):
    return (str(s or '').replace('&', '&amp;').replace('<', '&lt;').replace('>', '&gt;'))

def _announcement_email_html(title, body_html, scope_lbl, dept_lbl, who):
    aud = ('👥 ' + _esc_html(dept_lbl) + ' team') if dept_lbl else '👥 Everyone'
    return ('<div style="font-family:-apple-system,Segoe UI,Roboto,Arial,sans-serif;max-width:600px;margin:0 auto">'
            '<div style="background:#0f5132;color:#fff;padding:16px 20px;border-radius:10px 10px 0 0">'
            '<div style="font-size:12px;letter-spacing:.4px;opacity:.85">📣 MCQ SUPERMARKET · ANNOUNCEMENT</div>'
            '<div style="font-size:20px;font-weight:700;margin-top:6px">' + (_esc_html(title) or 'New announcement') + '</div></div>'
            '<div style="border:1px solid #e5e7eb;border-top:0;border-radius:0 0 10px 10px;padding:18px 20px;color:#111">'
            '<div style="font-size:12px;color:#6b7280;margin-bottom:14px">🏪 ' + _esc_html(scope_lbl) + ' · ' + aud + ' · by ' + _esc_html(who) + '</div>'
            '<div style="font-size:15px;line-height:1.55;color:#111">' + (body_html or '') + '</div>'
            '<div style="margin-top:22px;padding-top:14px;border-top:1px solid #eee;font-size:12px;color:#9ca3af">'
            'Open the MCQ Ops app to read the full announcement. Automated notification — please don\'t reply.</div></div></div>')

def _notify_announcement(store, title, body_html, department, who):
    """Resolve the audience and Gmail them on a background thread (posting stays instant)."""
    recips = db.announcement_recipients(store, department)
    if not recips or not os.environ.get('BREVO_API_KEY', ''):
        return
    scope_lbl = store if (store in db.STORES) else 'All stores'
    dept_lbl = (str(department).strip() if department else '')
    subj = '📣 ' + (str(title).strip() if title else 'New announcement') + ' · MCQ ' + scope_lbl
    html = _announcement_email_html(title, body_html, scope_lbl, dept_lbl, who)
    import threading as _th
    _th.Thread(target=_brevo_bcc, args=(recips, subj, html), daemon=True).start()

@api.route('/api/send-email', methods=['POST'])
def send_email():
    require_write(require_auth())
    d = request.get_json(force=True, silent=True) or {}
    to = [r for r in (d.get('to') or []) if r.get('email')]
    if not to: return jsonify(ok=False, error='no recipients'), 400
    if not os.environ.get('BREVO_API_KEY', ''):
        return jsonify(ok=False, fallback=True, error='BREVO_API_KEY not set on the server'), 200
    html = d.get('html') or ('<pre style="font-family:Arial">' + (d.get('text') or '') + '</pre>')
    cc = _clean_cc(d.get('cc'), to)
    ok, detail = _brevo_send(to, d.get('subject'), html, attachment=d.get('attachment'),
                             from_email=d.get('fromEmail'), from_name=d.get('fromName'), cc=cc)
    if ok: return jsonify(ok=True, sent=len(to), cc=len(cc))
    return jsonify(ok=False, error=detail), 200


# ---------- text messages (Brevo transactional SMS) — same BREVO_API_KEY as the email ----------
# Each text costs Brevo SMS credit, so: only people who record violations may send, a text is
# at most 3 parts, and there is a daily cap per account and for the whole company.
SMS_MAX_CHARS = 459            # 3 SMS parts of 153 characters
SMS_DAILY_PER_ACCOUNT = 40
SMS_DAILY_TOTAL = 400
_SMS_SUBS = {'‘': "'", '’': "'", '“': '"', '”': '"', '–': '-', '—': '-',
             '•': '-', '·': '-', '…': '...', 'đ': 'd', 'Đ': 'D', ' ': ' '}


def sms_number(raw):
    """A phone number as Brevo wants it: digits with the country code, no '+'.
    Australian numbers written the local way (0412 345 678, 412 345 678) get 61 in front;
    '+61 (0)4..' loses the extra 0. None when it is not a phone number."""
    s = str(raw or '').strip()
    if not s or not re.fullmatch(r'[+\d\s().-]+', s): return None
    intl = s.startswith('+') or s.startswith('00')
    d = re.sub(r'\D', '', s)
    if s.startswith('00'): d = d[2:]
    if not intl:
        if len(d) == 10 and d.startswith('0'): d = '61' + d[1:]
        elif len(d) == 9 and d[0] in '23478': d = '61' + d
    if d.startswith('610'): d = '61' + d[3:]
    return d if 8 <= len(d) <= 15 else None


def sms_is_mobile(num):
    """Australian numbers must be mobiles (61 4..) to receive a text; other countries pass."""
    return bool(num) and (not num.startswith('61') or (len(num) == 11 and num[2] in '45'))


def sms_sender(raw):
    """What the staff member sees as the sender: a phone number (replies go to that phone),
    or a name of up to 11 letters/digits. None when neither."""
    s = str(raw or '').strip()
    if not s: return None
    if re.fullmatch(r'[+\d\s().-]+', s): return sms_number(s)
    s = re.sub(r'\s+', '', s)
    return s if re.fullmatch(r'[A-Za-z0-9]{1,11}', s) and re.search(r'[A-Za-z]', s) else None


def sms_text(t):
    """Plain GSM text: accents, smart quotes and emoji would switch the whole text to unicode
    (70 characters a part instead of 160), which costs two to three times as much."""
    s = ''.join(_SMS_SUBS.get(ch, ch) for ch in str(t or ''))
    s = ''.join(ch for ch in unicodedata.normalize('NFKD', s) if not unicodedata.combining(ch))
    s = s.encode('ascii', 'ignore').decode('ascii')
    s = re.sub(r'[ \t]+', ' ', s)
    s = re.sub(r'\n{3,}', '\n\n', s).strip()
    return s[:SMS_MAX_CHARS]


def _sms_quota(acct, take=False):
    """Texts sent today (Perth): (this account, everyone). take=True counts one more."""
    day = db.today_str()
    q = db.get_setting('sms:count') or {}
    if q.get('day') != day: q = {'day': day, 'n': {}}
    n = q.setdefault('n', {})
    if take:
        n[acct] = int(n.get(acct, 0)) + 1
        n['_total'] = int(n.get('_total', 0)) + 1
        db.set_setting('sms:count', q)
    return int(n.get(acct, 0)), int(n.get('_total', 0))


def _brevo_sms(sender, recipient, content, tag='mcq'):
    """Send one text via Brevo. Returns (ok, info): Brevo's answer, or {'error': plain words}."""
    key = os.environ.get('BREVO_API_KEY', '')
    if not key: return False, {'error': 'BREVO_API_KEY not set on the server'}
    payload = {'sender': sender, 'recipient': recipient, 'content': content, 'type': 'transactional', 'tag': tag}
    req = urllib.request.Request('https://api.brevo.com/v3/transactionalSMS/sms',
        data=json.dumps(payload).encode('utf-8'),
        headers={'api-key': key, 'content-type': 'application/json', 'accept': 'application/json'}, method='POST')
    try:
        with urllib.request.urlopen(req, timeout=15, context=_TLS) as resp:
            try: body = json.loads(resp.read().decode('utf-8', 'ignore') or '{}')
            except Exception: body = {}
            return (200 <= resp.status < 300), (body if isinstance(body, dict) else {})
    except urllib.error.HTTPError as e:
        raw = ''
        try: raw = e.read().decode('utf-8', 'ignore')[:400]
        except Exception: pass
        try: j = json.loads(raw) if raw else {}
        except Exception: j = {}
        code = str(j.get('code') or ''); msg = str(j.get('message') or raw or e.reason or '')
        if e.code == 402 or 'credit' in (code + ' ' + msg).lower():
            words = 'Brevo has no SMS credit left. Buy SMS credits in Brevo, then send again.'
        elif e.code in (401, 403) or code in ('unauthorized', 'permission_denied'):
            words = 'Brevo refused the text (%s). SMS may not be switched on for this Brevo account.' % msg[:120]
        elif e.code == 429:
            words = 'Brevo is busy. Try again in a minute.'
        else:
            words = 'Brevo %s: %s' % (e.code, msg[:160])
        return False, {'error': words, 'status': e.code, 'code': code}
    except Exception as e:
        return False, {'error': 'Could not reach Brevo: ' + str(e)[:120]}


@api.route('/api/send-sms', methods=['POST'])
def send_sms():
    """One text to one person (the violation form's "Text the staff member" option).
    Body: {to, from, text, store}. `from` is a phone number or a short sender name."""
    au = require_auth(); require_write(au)
    if au.get('role') not in ('admin', 'super', 'staff'): abort(403)
    d = request.get_json(force=True, silent=True) or {}
    to = sms_number(d.get('to'))
    if not to: return jsonify(ok=False, error='The staff mobile number is not a phone number'), 400
    if not sms_is_mobile(to): return jsonify(ok=False, error='The staff number is not a mobile, so it cannot get a text'), 400
    sender = sms_sender(d.get('from'))
    if not sender:
        return jsonify(ok=False, error='The sender must be a phone number, or a name of up to 11 letters'), 400
    text = sms_text(d.get('text'))
    if not text: return jsonify(ok=False, error='The text is empty'), 400
    if not os.environ.get('BREVO_API_KEY', ''):
        return jsonify(ok=False, error='BREVO_API_KEY not set on the server'), 200
    acct = str(au.get('account_id') or uid(au))
    mine, total = _sms_quota(acct)
    if mine >= SMS_DAILY_PER_ACCOUNT or total >= SMS_DAILY_TOTAL:
        return jsonify(ok=False, error='The daily text limit is reached. Try again tomorrow.'), 429
    ok, info = _brevo_sms(sender, to, text, tag=str(d.get('tag') or 'violation')[:40])
    if ok: _sms_quota(acct, take=True)
    store = d.get('store') if d.get('store') in db.STORES else (au.get('store_id') or 'ALL')
    try:
        db.write_audit(who(au), store, 'send', 'sms', info.get('reference') or to, None,
                       {'to': to, 'from': sender, 'text': text, 'ok': ok, 'parts': info.get('smsCount'),
                        'error': info.get('error')})
    except Exception: pass
    if ok:
        return jsonify(ok=True, to=to, sender=sender, parts=info.get('smsCount'),
                       remaining=info.get('remainingCredits'))
    return jsonify(ok=False, error=info.get('error') or 'not sent'), 200

# ---------- forgot password: email a one-time code, then reset ----------
def _reset_email_html(name, code):
    first = (str(name or '').split(' ') or [''])[0] or 'there'
    return ('<div style="font-family:Arial,Helvetica,sans-serif;max-width:460px;margin:auto">'
            '<div style="background:linear-gradient(135deg,#f97316,#f59e0b);color:#fff;padding:18px 22px;border-radius:14px 14px 0 0">'
            '<b style="font-size:18px">MCQ Supermarket</b><div style="opacity:.9;font-size:13px">Password reset</div></div>'
            '<div style="border:1px solid #f1e3d4;border-top:none;border-radius:0 0 14px 14px;padding:22px">'
            '<p>Hi %s,</p><p>Use this code to reset your password. It expires in <b>15 minutes</b>.</p>'
            '<div style="font-size:34px;font-weight:800;letter-spacing:.35em;text-align:center;color:#c2570f;'
            'background:#fff7ed;border:1.5px dashed #fdba74;border-radius:12px;padding:16px;margin:14px 0">%s</div>'
            '<p style="color:#777;font-size:12.5px">If you didn\'t request this, you can ignore this email.</p></div></div>'
            % (first, code))

@api.route('/api/password/request', methods=['POST'])
def password_request():
    d = request.get_json(force=True, silent=True) or {}
    info = db.create_reset_code(d.get('email'))
    emailed = False
    if info:
        ok, _ = _brevo_send([{'email': info['email'], 'name': info['name']}],
                            'Your MCQ Supermarket password reset code',
                            _reset_email_html(info['name'], info['code']))
        emailed = bool(ok)
    # Always generic (don't reveal whether an email is registered)
    return jsonify(ok=True, emailed=emailed,
                   configured=bool(os.environ.get('BREVO_API_KEY', '')))

@api.route('/api/password/reset', methods=['POST'])
def password_reset():
    d = request.get_json(force=True, silent=True) or {}
    res = db.reset_password(d.get('email'), d.get('code'), d.get('password'))
    if res.get('error'): return jsonify(ok=False, error=res['error']), 400
    return jsonify(ok=True, **res)

# ---------- AI (Claude Haiku 5.5) — key stays on the SERVER (ANTHROPIC_API_KEY) ----------
# All model calls go through server/ai.py; these two names are kept so every caller reads
# the same as before.
def _ai_vision(image_bytes, mime, prompt, effort='low'):
    return ai.vision(image_bytes, mime, prompt, effort=effort)

def _ai_chat(messages, effort='low'):
    return ai.chat(messages, effort=effort)

def _extract_json(s):
    if not s: return None
    m = re.search(r'\{.*\}', s, re.S)
    if not m: return None
    try: return json.loads(m.group(0))
    except Exception: return None

@api.route('/api/vision-temp', methods=['POST'])
def vision_temp():
    require_auth()
    f = request.files.get('image')
    if not f: return jsonify(readable=False, error='no image'), 400
    typ = request.form.get('type', 'fridge'); equip = request.form.get('equipment', '')
    prompt = ("Read the digital temperature display in this photo (a %s%s). "
              "Return ONLY compact JSON, no prose: "
              "{\"temperature\": <number>, \"displayText\": \"<exactly what is shown, incl. minus sign and decimal>\", "
              "\"confidence\": <0-100>, \"readable\": <true or false>}. "
              "Read the MAIN temperature number exactly as shown, including any minus sign and decimal point. "
              "If no temperature number is legible, set readable=false."
              % (typ, (' — ' + equip) if equip else ''))
    content, err = _ai_vision(f.read(), f.mimetype, prompt)
    if err is not None: return jsonify(readable=False, fallback=True, error=err), 200
    d = _extract_json(content) or {}
    return jsonify(temperature=d.get('temperature'), displayText=d.get('displayText'),
                   text=str(d.get('displayText') or ''), confidence=d.get('confidence'),
                   readable=bool(d.get('readable', d.get('temperature') is not None)),
                   source='Claude Vision', model=ai.MODEL)

@api.route('/api/vision-text', methods=['POST'])
def vision_text():
    require_auth()
    f = request.files.get('image')
    if not f: return jsonify(text='', error='no image'), 400
    prompt = request.form.get('prompt') or ("Read all visible text and numbers in this photo (product labels, "
             "expiry / use-by dates, prices, weights). Return them as plain text, one item per line. No commentary.")
    content, err = _ai_vision(f.read(), f.mimetype, prompt)
    if err is not None: return jsonify(text='', error=err), 200
    return jsonify(text=content or '', source='Claude Vision')

# ---------- AI Assistant — parse a manager's instruction into ONE structured action ----------
# PARSE ONLY: the browser then confirms + executes via the normal store-scoped endpoints,
# so a misread can never bypass isolation or the human confirm step.
@api.route('/api/ai-command', methods=['POST'])
def ai_command():
    au = require_auth()
    if au['role'] not in ('super', 'admin'): abort(403)   # Manager + Super only
    d = request.get_json(force=True, silent=True) or {}
    text = (d.get('text') or '').strip()
    if not text: return jsonify(ok=False, error='empty'), 200
    stores = d.get('stores') or []
    roster = (d.get('roster') or [])[:400]                # names + stores only (no PII to the model)
    rules = d.get('rules') or []                           # violation rule titles to choose from
    sys_prompt = (
        "You convert a manager's instruction into ONE JSON action for a supermarket staff app. "
        "Return ONLY compact JSON, no prose. Schema: "
        "{\"action\":\"violation|document|email|announcement|unknown\", "
        "\"staff\":\"<one OR MORE employee names, comma-separated, exactly as written; '' if none>\", "
        "\"store\":\"<one of the stores or ''>\", \"subject\":\"<short subject>\", "
        "\"body\":\"<the message/description as short, professional, office-appropriate HTML paragraphs>\", "
        "\"reason\":\"<the raw reason phrase, e.g. 'lateness'>\", "
        "\"rule\":\"<for a violation, the CLOSEST matching rule title from the list below>\", "
        "\"severity\":\"Minor|Moderate|Major|Critical\", "
        "\"step\":\"Verbal Discussion|Written Warning|Final Warning|Termination\", "
        "\"scope\":\"store|all\"}. "
        "Choose 'violation' for warnings/discipline; 'document' to send a note/letter to an "
        "employee's inbox; 'email' to email an employee; 'announcement' for store or company news. "
        "The instruction may name SEVERAL employees (possibly at different stores) — list them all in 'staff'. "
        "For a violation, set 'rule' to the closest rule title from the list, and write 'body' as a polished, "
        "professional disciplinary description — do NOT just repeat the instruction text. "
        "Write body in the SAME language as the instruction. If the request is unclear, use action='unknown'.\n"
        "Violation rules (pick the closest for 'rule'): " + '; '.join(rules) + "\n"
        "Stores: " + ', '.join(stores) + "\n"
        "Employees (name @ store): " + '; '.join(
            '%s @ %s' % (r.get('name', ''), r.get('store', '')) for r in roster if r.get('name')))
    content, err = _ai_chat([{'role': 'system', 'content': sys_prompt},
                                 {'role': 'user', 'content': text}])
    if err is not None:
        return jsonify(ok=False, fallback=True, error=err), 200   # → browser uses its local parser
    return jsonify(ok=True, intent=(_extract_json(content) or {'action': 'unknown'}))

# ---------- CORS (only needed when frontend is on a different origin, e.g. local :8765↔:8001) ----------
def add_cors(app):
    @app.after_request
    def _cors(resp):
        origin = request.headers.get('Origin')
        if origin:
            resp.headers['Access-Control-Allow-Origin'] = origin
            resp.headers['Access-Control-Allow-Headers'] = 'Authorization, Content-Type'
            resp.headers['Access-Control-Allow-Methods'] = 'GET, POST, DELETE, OPTIONS'
            resp.headers['Vary'] = 'Origin'
        return resp
    @app.route('/api/<path:_any>', methods=['OPTIONS'])
    def _preflight(_any):
        return ('', 204)

def create_app():
    app = Flask(__name__)
    db.init_db()
    app.register_blueprint(api)
    add_cors(app)
    _start_deputy_self_poll()
    return app

# ---------- Deputy SELF-polling: no external cron needed ----------
# Every worker runs this loop, but db.try_claim_poll_slot lets exactly ONE of them
# poll per ~10-minute window; per-(timesheet,event) dedupe makes any race harmless.
_dep_poll_started = False
def _deputy_self_poll_loop():
    import threading as _th, time as _time
    _time.sleep(45)   # let the app finish booting first
    while True:
        try:
            host, token = db.deputy_cfg()
            if host and token and db.try_claim_poll_slot('deputy_poll_slot', 540):
                _deputy_poll()
        except Exception:
            pass
        _time.sleep(600)

def _start_deputy_self_poll():
    global _dep_poll_started
    if _dep_poll_started or os.environ.get('MCQ_NO_BG_POLL'): return
    _dep_poll_started = True
    import threading as _th
    _th.Thread(target=_deputy_self_poll_loop, daemon=True, name='deputy-self-poll').start()
    _th.Thread(target=_auto_clean_loop, daemon=True, name='checklist-auto-clean').start()

# ---------- nightly checklist auto-clean (Khoi, 2026-07-19): keep a rolling 30 days ----------
# Deletes ONLY checklist submissions (History / Photo Review / Data read these) whose OWN date
# is older than 30 days, plus their now-unreferenced ImageKit photos. Today is never touched —
# the cutoff is 30 days back, and deletion is strictly `date < cutoff`. Records, staff, bin,
# schedule history, messages, audit logs are NOT part of this job.
CK_AUTO_KEEP_DAYS = 30

def _auto_clean_once():
    today = db.now()[:10]
    if db.get_setting('ckclean_last') == today: return None
    db.set_setting('ckclean_last', today)          # claim the day up-front (job is idempotent)
    cutoff = db._days_ago_str(CK_AUTO_KEEP_DAYS)
    total = {}
    for s in db.STORES:
        try:
            for k, n in db.cleanup_old(s, cutoff, ['checklistSubs']).items():
                total[k] = total.get(k, 0) + n
        except Exception: pass
    db.set_setting('ckclean_result', {'date': today, 'cutoff': cutoff, 'deleted': total, 'at': db.now()[:16]})
    try: db.write_audit('auto-clean', 'ALL', 'cleanup', 'checklist-auto', cutoff, None, total)
    except Exception: pass
    return total

def _auto_clean_loop():
    import time as _time
    _time.sleep(90)   # let the app finish booting first
    while True:
        try:
            now = db.now()                      # Perth wall-clock
            # quiet hours (from 03:00 Perth); if a deploy skips the window the next hourly
            # check catches up the same day. try_claim_poll_slot lets ONE worker through.
            if int(now[11:13]) >= 3 and db.get_setting('ckclean_last') != now[:10] \
               and db.try_claim_poll_slot('ckclean_slot', 3300):
                _auto_clean_once()
        except Exception:
            pass
        _time.sleep(3600)

# ============================================================================
# RESTAURANT STATEMENTS — photographed delivery notes -> a monthly statement.
#
# A month's carbon-copy delivery notes are photographed, Claude reads each one,
# every line is re-priced from the price list, and the month is added up day by
# day. The pure logic is in statements.py; this is storage, access and the AI call.
#
# Who: Super, plus managers of the stores a customer lists (none by default).
# Photos: ONE ImageKit folder per customer (/mcq/invoices/<customer>), chosen here
# from the customer's own config, never from anything the browser sends.
# ============================================================================
STMT_KEY = 'stmt_config'
_STMT_MONTH = re.compile(r'^\d{4}-(0[1-9]|1[0-2])$')


def _stmt_config():
    cfg = db.get_setting(STMT_KEY)
    if not isinstance(cfg, dict) or not cfg.get('products') or not cfg.get('customers'):
        cfg = json.loads(json.dumps(statements.DEFAULT_CONFIG))
    return cfg


def _stmt_level(au, cust):
    role = au.get('role')
    if role == 'super':
        return 'edit'
    if role == 'admin' and au.get('store_id') and au.get('store_id') in (cust.get('stores') or []):
        return 'edit'
    return None


def _stmt_customer(au, cfg, cid, need='edit'):
    cust = next((c for c in cfg.get('customers') or [] if c.get('id') == cid), None)
    if not cust: abort(404)
    if not _stmt_level(au, cust): abort(403)
    if need == 'edit': require_write(au)
    return cust


def _stmt_month(v):
    v = str(v or '').strip()
    if not _STMT_MONTH.match(v): abort(400)
    return v


def _stmt_note_out(n, cfg):
    """A note as the page needs it: what was read plus what needs checking."""
    if n.get('status') == 'read' and n.get('data'):
        n['warnings'] = statements.note_warnings(n['data'], cfg, n['month'])
    else:
        n['warnings'] = []
    return n


@api.route('/api/stmt/config', methods=['GET'])
def stmt_config_get():
    au = require_auth()
    cfg = _stmt_config()
    custs = [c for c in cfg.get('customers') or [] if _stmt_level(au, c)]
    if not custs: abort(403)
    return jsonify(ok=True, supplier=cfg.get('supplier') or '', abn=cfg.get('abn') or '',
                   customers=custs, products=cfg.get('products') or [],
                   canConfig=(au.get('role') == 'super'), ai=bool(ai.configured()), today=db.today_str(),
                   notesModel=ai.STRONG_MODEL)


@api.route('/api/stmt/config', methods=['POST'])
def stmt_config_save():
    """Super edits the price list and names. Product ids are kept (never reused), so a
    price change re-prices every statement built after it, and nothing else moves."""
    au = require_auth(); require_write(au)
    if au.get('role') != 'super': abort(403)
    d = request.get_json(force=True, silent=True) or {}
    cfg = _stmt_config()
    if 'supplier' in d: cfg['supplier'] = str(d.get('supplier') or '').strip()[:80] or cfg.get('supplier')
    if 'abn' in d: cfg['abn'] = re.sub(r'[^0-9 ]', '', str(d.get('abn') or ''))[:20].strip()
    if isinstance(d.get('customers'), list):
        known = {c['id']: c for c in cfg.get('customers') or []}
        for c in d['customers']:
            k = known.get(str((c or {}).get('id') or ''))
            if not k: continue
            nm = str(c.get('name') or '').strip()[:80]
            if nm: k['name'] = nm
            if isinstance(c.get('stores'), list):
                k['stores'] = [x for x in c['stores'] if x in db.STORES]
    if isinstance(d.get('products'), list):
        known = {p['id']: p for p in cfg.get('products') or []}
        for p in d['products']:
            k = known.get(str((p or {}).get('id') or ''))
            if not k: continue
            nm = str(p.get('name') or '').strip()[:60]
            if nm: k['name'] = nm
            price = statements.to_number(p.get('price'))
            if price is not None and 0 <= price <= 1000: k['price'] = round(price, 2)
            if isinstance(p.get('aliases'), list):
                k['aliases'] = [str(a).strip()[:30] for a in p['aliases'] if str(a).strip()][:12]
    db.set_setting(STMT_KEY, cfg)
    try: db.write_audit(who(au), 'ALL', 'update', 'stmt-config', 'prices', None, {'products': cfg.get('products')})
    except Exception: pass
    return jsonify(ok=True, products=cfg.get('products'), customers=cfg.get('customers'), supplier=cfg.get('supplier'))


@api.route('/api/stmt/notes', methods=['GET'])
def stmt_notes():
    """Everything the page shows for one customer and month: the notes, the month-wide
    checks and the statement itself, built from the notes that have been read."""
    au = require_auth()
    cfg = _stmt_config()
    cust = _stmt_customer(au, cfg, request.args.get('customer'), need='view')
    month = _stmt_month(request.args.get('month'))
    notes = [_stmt_note_out(n, cfg) for n in db.dnote_list(cust['id'], month)]
    done = [n for n in notes if n['status'] == 'read' and n.get('data')]
    return jsonify(ok=True, customer=cust['id'], month=month, notes=notes,
                   checks=statements.set_warnings(done),
                   statement=statements.build_statement(done, cfg, cust['id'], month),
                   months=db.dnote_months(cust['id']))


@api.route('/api/stmt/notes', methods=['POST'])
def stmt_note_add():
    """One photo in. Sent as a real file part (never base64 in a form field)."""
    au = require_auth()
    cfg = _stmt_config()
    cust = _stmt_customer(au, cfg, request.form.get('customer'))
    month = _stmt_month(request.form.get('month'))
    f = request.files.get('image')
    if not f: return jsonify(ok=False, error='no photo'), 400
    raw = f.read()
    if not raw or len(raw) > 15 * 1024 * 1024:
        return jsonify(ok=False, error='photo is empty or larger than 15 MB'), 400
    sha = hashlib.sha256(raw).hexdigest()
    dup = db.dnote_find_sha(cust['id'], sha)
    if dup:
        return jsonify(ok=True, duplicate=True, note=_stmt_note_out(dup, cfg))
    try:
        data, mime = ai.prepare_image(raw, f.mimetype)
    except ValueError:
        return jsonify(ok=False, error='unsupported photo format — take it as JPEG or PNG'), 400
    note_id = 'dn-' + secrets.token_hex(8)
    folder = statements.folder_for(cust)
    cloud_id, filename = '', ''
    if cloudstore.ENABLED:
        try:
            cloud_id = cloudstore.put_photo(note_id + '.jpg', data, folder=folder)
        except Exception as e:
            return jsonify(ok=False, error='could not store the photo (%s)' % str(e)[:80]), 502
    else:
        rel = os.path.join('invoices', folder.rsplit('/', 1)[-1], note_id + '.jpg')
        os.makedirs(os.path.join(db.UPLOADS, os.path.dirname(rel)), exist_ok=True)
        with open(os.path.join(db.UPLOADS, rel), 'wb') as fh:
            fh.write(data)
        filename = rel
    db.dnote_add(note_id, cust['id'], month, cloud_id, filename, sha, who(au))
    return jsonify(ok=True, note=_stmt_note_out(db.dnote_get(note_id), cfg))


def _stmt_photo_bytes(n):
    if n.get('_cloud_id'):
        return cloudstore.get_photo(n['_cloud_id'])
    path = os.path.join(db.UPLOADS, n.get('_filename') or '')
    if not n.get('_filename') or not os.path.isfile(path): raise FileNotFoundError
    with open(path, 'rb') as fh:
        return fh.read()


def _stmt_note_for(au, note_id, need='edit'):
    n = db.dnote_get(note_id, with_storage=True)
    if not n: abort(404)
    cfg = _stmt_config()
    _stmt_customer(au, cfg, n['customer'], need=need)
    return n, cfg


@api.route('/api/stmt/notes/<note_id>/read', methods=['POST'])
def stmt_note_read(note_id):
    """Claude reads one note. One call per note so the page can show progress and a single
    bad photo never holds up the other 29."""
    au = require_auth()
    n, cfg = _stmt_note_for(au, note_id)
    again = bool((request.get_json(force=True, silent=True) or {}).get('again'))
    if not (n.get('_cloud_id') or n.get('_filename')):
        return jsonify(ok=False, error='typed in by hand \u2014 there is no photo to read'), 400
    if not db.dnote_claim(note_id, who(au), again=again):
        return jsonify(ok=True, busy=True, note=_stmt_note_out(db.dnote_get(note_id), cfg))
    try:
        img = _stmt_photo_bytes(n)
    except Exception:
        db.dnote_save(note_id, 'error', {'error': 'photo could not be loaded'}, who(au))
        return jsonify(ok=False, error='photo could not be loaded', note=_stmt_note_out(db.dnote_get(note_id), cfg))
    # handwriting is money: the strong model, thinking hard
    content, err = ai.vision(img, 'image/jpeg', statements.ai_prompt(cfg, n['month']),
                             effort='high', model=ai.STRONG_MODEL)
    if err is not None:
        db.dnote_save(note_id, 'error', {'error': err}, who(au))
        return jsonify(ok=False, error=err, note=_stmt_note_out(db.dnote_get(note_id), cfg))
    parsed = _extract_json(content)
    if parsed is None:
        db.dnote_save(note_id, 'error', {'error': 'the AI answer could not be understood'}, who(au))
        return jsonify(ok=False, error='the AI answer could not be understood', note=_stmt_note_out(db.dnote_get(note_id), cfg))
    data = statements.normalise(parsed, cfg, n['month'])
    data['by'] = 'ai'; data['model'] = ai.STRONG_MODEL
    db.dnote_save(note_id, 'read', data, who(au))
    return jsonify(ok=True, note=_stmt_note_out(db.dnote_get(note_id), cfg))


def _stmt_clean(cfg, src, month, old=None, checked=True):
    """What a person typed, as a note record — checked against the price list like
    anything Claude read. Returns (data, error)."""
    old = old or {}
    src = src if isinstance(src, dict) else {}
    prod_ids = {p['id'] for p in cfg.get('products') or []}
    lines = []
    for ln in (src.get('lines') or [])[:30]:
        if not isinstance(ln, dict): continue
        qty = statements.to_number(ln.get('qty')); amount = statements.to_number(ln.get('amount'))
        pid = ln.get('product') if ln.get('product') in prod_ids else None
        item = str(ln.get('item') or '').strip()[:60]
        if qty is None and amount is None and not item and not pid: continue
        if qty is not None and not (0 <= qty <= 10000): return None, 'quantity out of range'
        if pid and qty is None and amount is None: continue
        lines.append({'qty': qty, 'item': item, 'product': pid, 'amount': amount})
    raw_date = str(src.get('date') or '').strip()[:20]
    digits = re.sub(r'\D', '', str(src.get('number') or ''))[:10]
    data = {'number': str(int(digits)) if digits else '', 'date': statements.parse_date(raw_date, month),
            'raw_date': raw_date, 'to': str(src.get('to') or old.get('to') or '').strip()[:60],
            'from': str(src.get('from') or old.get('from') or '').strip()[:60],
            'lines': lines, 'total': statements.to_number(src.get('total')), 'readable': True,
            'checked': bool(checked), 'by': 'person',
            'readBy': old.get('by') if old.get('by') != 'person' else old.get('readBy', ''),
            'model': old.get('model') or ''}
    if old.get('manual'):
        data['manual'] = True             # still a note with no photo behind it
    if raw_date and not data['date']:
        return None, 'date not understood \u2014 use DD/MM/YY'
    return data, None


@api.route('/api/stmt/notes/<note_id>', methods=['POST'])
def stmt_note_edit(note_id):
    """A person corrects what was read, or confirms it is right. Whatever they save is the
    record; it is re-checked against the price list like anything the AI read."""
    au = require_auth()
    n, cfg = _stmt_note_for(au, note_id)
    d = request.get_json(force=True, silent=True) or {}
    data, err = _stmt_clean(cfg, d.get('data'), n['month'], n.get('data'), d.get('checked', True))
    if err: return jsonify(ok=False, error=err), 400
    month = None
    if d.get('move') and data['date'] and data['date'][:7] != n['month']:
        month = data['date'][:7]          # dated in another month: file it under that month
    db.dnote_save(note_id, 'read', data, who(au), month=month)
    return jsonify(ok=True, moved=month, note=_stmt_note_out(db.dnote_get(note_id), cfg))


@api.route('/api/stmt/notes/manual', methods=['POST'])
def stmt_note_manual():
    """A note typed in by hand, with no photo — for when the AI got it wrong, the
    photo is lost, or it is quicker to type."""
    au = require_auth()
    cfg = _stmt_config()
    d = request.get_json(force=True, silent=True) or {}
    cust = _stmt_customer(au, cfg, d.get('customer'))
    month = _stmt_month(d.get('month'))
    data, err = _stmt_clean(cfg, d.get('data') or {}, month, None, d.get('checked', True))
    if err: return jsonify(ok=False, error=err), 400
    data['manual'] = True
    note_id = 'dn-' + secrets.token_hex(8)
    db.dnote_add(note_id, cust['id'], month, '', '', '', who(au))
    db.dnote_save(note_id, 'read', data, who(au))
    return jsonify(ok=True, note=_stmt_note_out(db.dnote_get(note_id), cfg))


@api.route('/api/stmt/notes/<note_id>/delete', methods=['POST'])
def stmt_note_delete(note_id):
    au = require_auth()
    n, cfg = _stmt_note_for(au, note_id)
    if n.get('_cloud_id'):
        try: cloudstore.delete_photo(n['_cloud_id'])
        except Exception: pass
    elif n.get('_filename'):
        try: os.remove(os.path.join(db.UPLOADS, n['_filename']))
        except Exception: pass
    db.dnote_delete(note_id)
    try: db.write_audit(who(au), 'ALL', 'delete', 'delivery-note', note_id, None,
                        {'customer': n['customer'], 'month': n['month'], 'number': (n.get('data') or {}).get('number')})
    except Exception: pass
    return jsonify(ok=True)


@api.route('/api/stmt/photo/<note_id>', methods=['GET'])
def stmt_photo(note_id):
    au = require_auth()
    n, _cfg = _stmt_note_for(au, note_id, need='view')
    thumb = request.args.get('thumb') == '1'      # the grid of 30 photos: small copies
    key = ('stmt:t:' if thumb else 'stmt:') + note_id
    hit = _pc_get(key)
    if hit is not None:
        data = hit[0]
    else:
        try: data = _stmt_photo_bytes(n)
        except Exception: abort(404)
        if thumb:
            try:
                from PIL import Image
                im = Image.open(io.BytesIO(data)); im.thumbnail((420, 420))
                if im.mode not in ('RGB', 'L'): im = im.convert('RGB')
                out = io.BytesIO(); im.save(out, 'JPEG', quality=72); data = out.getvalue()
            except Exception:
                pass
        _pc_put(key, data, 'image/jpeg')
    resp = Response(data, mimetype='image/jpeg')
    resp.headers['Cache-Control'] = 'private, max-age=86400'
    return resp


if __name__ == '__main__':
    create_app().run(host='0.0.0.0', port=8001, debug=True)
