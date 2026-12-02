"""Violations: people hidden from violations, and CC on the violation email.
Throwaway sqlite DB; no email leaves the machine (Brevo is stubbed).
Run:  python3 tests/violations_server.py                                        """
import json, os, shutil, sys, tempfile

TMP = tempfile.mkdtemp(prefix='mcqvio_')
os.environ['DATA_DIR'] = TMP
os.environ['UPLOADS_DIR'] = os.path.join(TMP, 'uploads')
os.environ.pop('DATABASE_URL', None)
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, 'server')); sys.path.insert(0, ROOT)
os.chdir(ROOT)

import db, app as backend, daily_digest   # noqa: E402
from flask import Flask                    # noqa: E402

fails = []
def check(n, c, e=None):
    print(('  ok   ' if c else '  FAIL ') + n + (('  -> ' + repr(e)[:300]) if (not c and e is not None) else ''))
    if not c: fails.append(n)

def vio(rid, name, store='Mirrabooka'):
    db.add_violation_record(store, {'id': rid, 'staffName': name, 'store': store, 'category': 'Late clock-in',
                                    'severity': 'Minor', 'step': 'Verbal Discussion', 'status': 'Verbal Discussion',
                                    'created': db.now()[:16], 'description': 'test'})

def names_loaded(store='Mirrabooka'):
    st = db.load_state(store) or {}
    return sorted(r.get('staffName') for r in (st.get('modules') or {}).get('violation', []))

try:
    db.init_db()
    fl = Flask(__name__); fl.register_blueprint(backend.api); cl = fl.test_client()
    sup = db.issue_token('super', None, staff_name='Super (test)')
    mgr = db.issue_token('admin', 'Mirrabooka', staff_name='Mgr (test)')
    emp = db.issue_token('employee', 'Mirrabooka', staff_name='Emp (test)')
    H = lambda t: {'Authorization': 'Bearer ' + t}

    db.save_state('Mirrabooka', {'schemaVersion': 2, 'store': 'Mirrabooka'}, 'test')   # the store has a workspace
    print('\n1. hidden by default, however the name is written')
    vio('VIO-T1', 'TAN KHOI NGUYEN LE')            # the staff row the attendance monitor uses
    vio('VIO-T2', 'Lê Tấn Khôi Nguyễn')
    vio('VIO-T3', 'Test Person One')
    vio('VIO-T4', 'Khoi Nguyen')                    # only part of the name: NOT hidden
    check('only the other people are loaded', names_loaded() == ['Khoi Nguyen', 'Test Person One'], names_loaded())
    c = db.connect(); n = c.execute("SELECT COUNT(*) AS n FROM records WHERE module='violation'").fetchone()['n']; c.close()
    check('nothing deleted: all four still stored', n == 4, n)
    r = cl.get('/api/state/Mirrabooka', headers=H(mgr)).get_json()
    check('what a manager\'s app loads leaves them out',
          sorted(x['staffName'] for x in r['state']['modules']['violation']) == ['Khoi Nguyen', 'Test Person One'])
    sums = daily_digest.gather_store(db.connect(), 'Mirrabooka', db.today_str())
    check('the nightly report leaves them out', sorted(i['id'] for i in sums['issues'] if i['module'] == 'violation') == ['VIO-T3', 'VIO-T4'],
          [i['id'] for i in sums['issues']])

    print('\n2. the attendance monitor records nothing against a hidden person')
    m = {'store': 'Mirrabooka', 'id': 'E9999', 'name': 'TAN KHOI NGUYEN LE', 'email': 'nobody@mcq-test.invalid'}
    sent = []
    real_send = backend._brevo_send
    backend._brevo_send = lambda *a, **k: (sent.append((a, k)) or (True, 'stub'))
    c = db.connect(); before_msgs = c.execute('SELECT COUNT(*) AS n FROM messages').fetchone()['n']; c.close()
    out = backend._deputy_late_effects(m, {'actual_start': None, 'scheduled_start': None}, {'late_min': 25, 'warning': 'Verbal Discussion', 'warning_number': 1})
    out2 = backend._deputy_late_clockout(m, {'over_min': 30})
    c = db.connect()
    n_vio = c.execute("SELECT COUNT(*) AS n FROM records WHERE module='violation'").fetchone()['n']
    n_msg = c.execute('SELECT COUNT(*) AS n FROM messages').fetchone()['n']; c.close()
    check('no violation, no late clock-out entry', out is None and out2 is None and n_vio == 4, (out, out2, n_vio))
    check('no inbox notice and no email', n_msg == before_msgs and not sent, (n_msg, before_msgs, sent))
    m2 = dict(m, id='E9998', name='Test Person Two')
    backend._deputy_late_effects(m2, {'actual_start': None, 'scheduled_start': None}, {'late_min': 25, 'warning': 'Verbal Discussion', 'warning_number': 1})
    check('everyone else still gets the full late pipeline', 'Test Person Two' in names_loaded() and len(sent) == 1)
    backend._brevo_send = real_send

    print('\n3. Super manages the list')
    r = cl.get('/api/violations/hidden', headers=H(mgr)).get_json()
    check('managers can read it (to warn before recording)', r['ok'] and r['names'] == ['Le Tan Khoi Nguyen'] and not r['canEdit'], r)
    check('employees cannot', cl.get('/api/violations/hidden', headers=H(emp)).status_code == 403)
    check('managers cannot change it', cl.post('/api/violations/hidden', headers=H(mgr), json={'names': []}).status_code == 403)
    r = cl.post('/api/violations/hidden', headers=H(sup), json={'names': ['Le Tan Khoi Nguyen', 'TAN KHOI NGUYEN LE', 'Test Person One', '  ']}).get_json()
    check('saved, same person once', r['names'] == ['Le Tan Khoi Nguyen', 'Test Person One'], r)
    check('Test Person One now hidden too', names_loaded() == ['Khoi Nguyen', 'Test Person Two'], names_loaded())
    cl.post('/api/violations/hidden', headers=H(sup), json={'names': []})
    check('emptying the list shows everyone again (old records come back)',
          names_loaded() == ['Khoi Nguyen', 'Lê Tấn Khôi Nguyễn', 'TAN KHOI NGUYEN LE', 'Test Person One', 'Test Person Two'], names_loaded())
    check('bad input refused', cl.post('/api/violations/hidden', headers=H(sup), json={'names': 'x'}).status_code == 400)

    print('\n3b. deleted for good, as asked')
    vio('VIO-T5', 'Le Tan Khoi Nguyen', store='Morley')
    c = db.connect()
    mine = lambda: [r['id'] for r in c.execute("SELECT id,data_json FROM records WHERE module='violation'").fetchall()
                    if db._name_key(json.loads(r['data_json']).get('staffName')) == db._name_key('Le Tan Khoi Nguyen')]
    others_before = c.execute("SELECT COUNT(*) AS n FROM records WHERE module='violation'").fetchone()['n'] - len(mine())
    n = db.purge_violations_for('Le Tan Khoi Nguyen', 'test')
    check('his rows removed in every store (3)', n == 3 and mine() == [], (n, mine()))
    others_after = c.execute("SELECT COUNT(*) AS n FROM records WHERE module='violation'").fetchone()['n']
    check('nobody else touched', others_after == others_before, (others_before, others_after))
    tomb = {(r['store_id'], r['id']) for r in c.execute('SELECT store_id,id FROM deleted_records').fetchall()}
    check('each one tombstoned', {('Mirrabooka', 'VIO-T1'), ('Mirrabooka', 'VIO-T2'), ('Morley', 'VIO-T5')} <= tomb, tomb)
    audit = [r for r in c.execute("SELECT * FROM audit_logs WHERE entity_type='violation' AND entity_id LIKE 'purge:%'").fetchall()]
    kept = sum(len(json.loads(a['before_json'] if 'before_json' in a.keys() else a['before'])['records']) for a in audit) if audit else 0
    check('a full copy kept in the audit log', kept == 3, kept)
    c.close()
    db.save_state('Mirrabooka', {'schemaVersion': 2, 'store': 'Mirrabooka', 'modules': {'violation': [
        {'id': 'VIO-T1', 'staffName': 'TAN KHOI NGUYEN LE', 'store': 'Mirrabooka', 'category': 'Late clock-in'}]}}, 'stale iPad')
    c = db.connect(); check('a stale device cannot put one back', mine() == [], mine()); c.close()
    c = db.connect(); c.execute("DELETE FROM settings WHERE key LIKE 'once:vio_purge_khoi%'"); c.commit(); c.close()
    vio('VIO-T6', 'TAN KHOI NGUYEN LE')
    db._run_once_purges()
    vio('VIO-T7', 'TAN KHOI NGUYEN LE')
    db._run_once_purges(); db.init_db()          # later boots, more workers
    c = db.connect()
    check('on deploy it runs once: T6 gone, T7 (after) untouched', mine() == ['VIO-T7'], mine())
    c.close()
    check('the result is recorded', (db.get_setting('once:vio_purge_khoi:result') or {}).get('removed') == 1)

    print('\n4. CC on the violation email')
    import urllib.request
    captured = []
    class _Resp:
        status = 201
        def __enter__(s): return s
        def __exit__(s, *a): return False
        def read(s): return b'{}'
    real_open = urllib.request.urlopen
    urllib.request.urlopen = lambda req, **k: (captured.append(json.loads(req.data.decode())) or _Resp())
    os.environ['BREVO_API_KEY'] = 'test-not-a-key'
    r = cl.post('/api/send-email', headers=H(mgr), json={
        'to': [{'email': 'staff@mcq-test.invalid', 'name': 'Staff'}], 'subject': 'Violation notice', 'html': '<p>x</p>',
        'cc': [{'email': 'manager@mcq-test.invalid', 'name': 'Manager'}, 'office@mcq-test.invalid',
               {'email': 'not-an-email'}, {'email': 'MANAGER@mcq-test.invalid'}, {'email': 'staff@mcq-test.invalid'}]}).get_json()
    pay = captured[-1] if captured else {}
    check('sent, with the CC count', r.get('ok') and r.get('cc') == 2, r)
    check('CC holds the two good addresses once each',
          [c_['email'] for c_ in pay.get('cc', [])] == ['manager@mcq-test.invalid', 'office@mcq-test.invalid'], pay.get('cc'))
    check('To is unchanged', [t['email'] for t in pay.get('to', [])] == ['staff@mcq-test.invalid'])
    cl.post('/api/send-email', headers=H(mgr), json={'to': [{'email': 'staff@mcq-test.invalid'}], 'subject': 's', 'html': 'h'})
    check('no CC field at all when none is given', 'cc' not in captured[-1])
    many = [{'email': 'p%d@mcq-test.invalid' % i} for i in range(40)]
    cl.post('/api/send-email', headers=H(mgr), json={'to': [{'email': 'staff@mcq-test.invalid'}], 'subject': 's', 'html': 'h', 'cc': many})
    check('CC is capped at 20', len(captured[-1].get('cc', [])) == 20)
    check('signed out cannot send', cl.post('/api/send-email', json={'to': [{'email': 'a@mcq-test.invalid'}]}).status_code == 401)
    urllib.request.urlopen = real_open
    os.environ.pop('BREVO_API_KEY', None)

    print('\n5. a text (SMS) to the staff member')
    import io, urllib.error
    N = backend.sms_number
    check('local mobile gets 61', N('0412 345 678') == '61412345678', N('0412 345 678'))
    check('+61, +61 (0) and no-0 forms', N('+61 412 345 678') == N('+61 (0)412-345-678') == N('412345678') == '61412345678',
          (N('+61 412 345 678'), N('+61 (0)412-345-678'), N('412345678')))
    check('overseas number kept', N('+44 7700 900123') == '447700900123', N('+44 7700 900123'))
    check('not a number', N('call me') is None and N('123') is None and N('') is None)
    check('a landline is not a mobile', not backend.sms_is_mobile(N('(08) 9345 6789')) and backend.sms_is_mobile('61412345678'))
    S = backend.sms_sender
    check('sender: a phone number', S('0400 111 222') == '61400111222', S('0400 111 222'))
    check('sender: a short name', S('MCQ Morley') == 'MCQMorley', S('MCQ Morley'))
    check('sender: too long or empty is refused', S('MCQ Supermarket') is None and S('') is None and S('12') is None)
    t = backend.sms_text('MCQ Morley: Hi Lê Tấn Đạt — “late” 😀 ' + 'x' * 600)
    check('text is plain (no accents/emoji) and at most 3 parts', t.startswith('MCQ Morley: Hi Le Tan Dat - "late"') and len(t) == 459, t[:60])

    sms_sent = []
    class _SmsResp:
        status = 201
        def __enter__(s): return s
        def __exit__(s, *a): return False
        def read(s): return json.dumps({'reference': 'ref-1', 'messageId': 1, 'smsCount': 1, 'remainingCredits': 9.3}).encode()
    def fake_open(req, **k):
        sms_sent.append((req.full_url, json.loads(req.data.decode()), dict(req.header_items())))
        return _SmsResp()
    urllib.request.urlopen = fake_open
    os.environ['BREVO_API_KEY'] = 'test-not-a-key'
    body = {'to': '0412 345 678', 'from': '0400 111 222', 'text': 'MCQ Mirrabooka: Hi Test, a violation was recorded.', 'store': 'Mirrabooka'}
    r = cl.post('/api/send-sms', headers=H(mgr), json=body)
    j = r.get_json() or {}
    url, pay, hdr = sms_sent[-1] if sms_sent else ('', {}, {})
    check('a manager sends a text', r.status_code == 200 and j.get('ok') and j.get('parts') == 1, (r.status_code, j))
    check('to Brevo\'s SMS address with the key in a header', url == 'https://api.brevo.com/v3/transactionalSMS/sms'
          and hdr.get('Api-key') == 'test-not-a-key', (url, list(hdr)))
    check('numbers in international form, transactional',
          pay.get('recipient') == '61412345678' and pay.get('sender') == '61400111222' and pay.get('type') == 'transactional', pay)
    c = db.connect(); a = c.execute("SELECT * FROM audit_logs WHERE entity_type='sms' ORDER BY rowid DESC LIMIT 1").fetchone(); c.close()
    check('logged in the audit', a is not None and json.loads(a['after_json'])['to'] == '61412345678')
    check('a lead (staff) can send too', cl.post('/api/send-sms', headers=H(db.issue_token('staff', 'Mirrabooka', staff_name='Lead (test)')), json=body).get_json().get('ok'))
    check('employees cannot', cl.post('/api/send-sms', headers=H(emp), json=body).status_code == 403)
    check('signed out cannot', cl.post('/api/send-sms', json=body).status_code == 401)
    n_before = len(sms_sent)
    check('a landline is refused before Brevo', cl.post('/api/send-sms', headers=H(mgr), json=dict(body, to='08 9345 6789')).status_code == 400)
    check('a bad sender is refused before Brevo', cl.post('/api/send-sms', headers=H(mgr), json=dict(body, **{'from': 'MCQ Supermarket'})).status_code == 400)
    check('an empty text is refused', cl.post('/api/send-sms', headers=H(mgr), json=dict(body, text='  ')).status_code == 400)
    check('none of those reached Brevo', len(sms_sent) == n_before)

    def no_credit(req, **k):
        raise urllib.error.HTTPError(req.full_url, 402, 'Payment Required', {}, io.BytesIO(b'{"code":"not_enough_credits","message":"Not enough credits"}'))
    urllib.request.urlopen = no_credit
    q0 = (db.get_setting('sms:count') or {}).get('n', {}).get('_total')
    j = cl.post('/api/send-sms', headers=H(mgr), json=body).get_json()
    check('no Brevo credit: said in plain words', j.get('ok') is False and 'SMS credit' in j.get('error', ''), j)
    check('a failed text is not counted', (db.get_setting('sms:count') or {}).get('n', {}).get('_total') == q0)
    urllib.request.urlopen = fake_open
    q = db.get_setting('sms:count'); q['n']['admin:Mirrabooka'] = backend.SMS_DAILY_PER_ACCOUNT; db.set_setting('sms:count', q)
    r = cl.post('/api/send-sms', headers=H(mgr), json=body)
    check('daily limit per account', r.status_code == 429, (r.status_code, r.get_json(), db.get_setting('sms:count')))
    os.environ.pop('BREVO_API_KEY', None)
    j = cl.post('/api/send-sms', headers=H(db.issue_token('super', None, staff_name='S2')), json=body).get_json()
    check('no Brevo key: a clear answer', j.get('ok') is False and 'BREVO_API_KEY' in j.get('error', ''), j)
    urllib.request.urlopen = real_open
finally:
    shutil.rmtree(TMP, ignore_errors=True)

print('\n%s' % ('ALL PASS' if not fails else ('%d FAILED: %s' % (len(fails), fails))))
sys.exit(1 if fails else 0)
