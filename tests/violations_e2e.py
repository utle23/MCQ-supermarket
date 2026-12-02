"""Violation form in a real browser engine (Playwright): CC by picking and by typing,
a hidden person cannot be recorded, and Super's hidden list. No email is sent: the
/api/send-email call is captured in the browser.

Needs:  pip install playwright flask pillow && python -m playwright install chromium
Run:    python3 tests/violations_e2e.py
"""
import json, os, sys, tempfile, threading, shutil

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
TMP = tempfile.mkdtemp(prefix='mcq_vio_e2e_')
os.environ.update(DATA_DIR=TMP, UPLOADS_DIR=os.path.join(TMP, 'uploads'), BREVO_API_KEY='', OPENAI_API_KEY='',
                  ANTHROPIC_API_KEY='', DEPUTY_TOKEN='', DEPUTY_HOST='', IMAGEKIT_PRIVATE_KEY='', IMAGEKIT_URL_ENDPOINT='')
os.environ.pop('DATABASE_URL', None)
os.chdir(ROOT); sys.path.insert(0, ROOT); sys.path.insert(0, os.path.join(ROOT, 'server'))
try:
    from playwright.sync_api import sync_playwright
except ImportError:
    print('SKIP: playwright not installed'); sys.exit(0)
import flask_app, db                      # noqa: E402
from werkzeug.serving import make_server  # noqa: E402

fails = []
def check(n, c, e=None):
    print(('  ok   ' if c else '  FAIL ') + n + (('  -> ' + repr(e)[:300]) if (not c and e is not None) else ''))
    if not c: fails.append(n)

PORT = 8795; URL = 'http://127.0.0.1:%d/' % PORT
c = db.connect(); t = db.now()
c.execute('INSERT INTO accounts(id,password,role,store_id,staff_id,name,email,department,activated,created_at,updated_at) '
          'VALUES(?,?,?,?,?,?,?,?,1,?,?)', ('2901', 'pw-2901', 'admin', 'Mirrabooka', '', 'Test Manager', '', '', t, t))
c.execute('INSERT INTO accounts(id,password,role,store_id,staff_id,name,email,department,activated,acct_admin,created_at,updated_at) '
          'VALUES(?,?,?,?,?,?,?,?,1,0,?,?)', ('7901', 'pw-7901', 'super', None, '', 'Test Super', '', '', t, t))
c.commit(); c.close()
srv = make_server('127.0.0.1', PORT, flask_app.app, threaded=True)
threading.Thread(target=srv.serve_forever, daemon=True).start()

def signin(b, lid):
    ctx = b.new_context(viewport={'width': 1280, 'height': 900}); pg = ctx.new_page(); errs = []
    pg.on('pageerror', lambda e: errs.append(str(e)[:200]))
    pg.goto(URL, wait_until='networkidle')
    pg.fill('#login-id', lid); pg.fill('#login-pw', 'pw-' + lid); pg.click('.login-btn')
    pg.wait_for_function("window.State && State.account", timeout=15000); pg.wait_for_timeout(1500)
    return pg, errs

def new_case(pg, staff):
    pg.evaluate("location.hash='#/violation'"); pg.wait_for_timeout(1500)
    pg.evaluate("vioTab('new')"); pg.wait_for_timeout(500)
    pg.fill('#vio-staff', staff)
    pg.locator('.vrule').first.click()
    pg.fill('#vio-desc', 'Test description (automated test)')

try:
    with sync_playwright() as p:
        b = p.chromium.launch()
        print('\n1. a manager records a violation with CC')
        pg, errs = signin(b, '2901')
        sent = []
        def cap(route):
            sent.append(json.loads(route.request.post_data or '{}'))
            route.fulfill(status=200, content_type='application/json', body=json.dumps({'ok': True, 'sent': 1, 'cc': len(sent[-1].get('cc') or [])}))
        pg.route('**/api/send-email', cap)
        pg.evaluate("""()=>{ DB.staff.push({id:'T1',name:'Test Person One',store:'Mirrabooka',email:'person1@mcq-test.invalid',phone:'0412 345 678'});
                            DB.staff.push({id:'T2',name:'Area Manager Test',store:'Mirrabooka',email:'area@mcq-test.invalid'}); }""")
        new_case(pg, 'Test Person One')
        check('the CC box is on the form', pg.locator('#vio-cc-in').count() == 1)
        pg.fill('#vio-cc-in', 'area@mcq-test.invalid')            # same as picking the suggestion
        pg.dispatch_event('#vio-cc-in', 'input')
        pg.fill('#vio-cc-in', 'Owner.Test@mcq-test.invalid'); pg.press('#vio-cc-in', 'Enter')
        pg.fill('#vio-cc-in', 'second@mcq-test.invalid, third@mcq-test.invalid'); pg.press('#vio-cc-in', 'Enter')
        pg.fill('#vio-cc-in', 'area@mcq-test.invalid'); pg.press('#vio-cc-in', 'Enter')   # already there
        chips = pg.locator('.vio-cc-chip').count()
        check('four people on CC (picked, typed, pasted two, no duplicate)', chips == 4, chips)
        check('a picked person shows by name', 'Area Manager Test' in pg.inner_text('#vio-cc-chips'))
        if os.environ.get('SHOT_DIR'):            # optional: a picture of the CC box for a visual check
            pg.locator('.vio-cc').locator('xpath=..').screenshot(path=os.path.join(os.environ['SHOT_DIR'], 'vio_cc.png'))
        pg.fill('#vio-cc-in', 'not-an-email'); pg.press('#vio-cc-in', 'Enter')
        check('a bad address is refused and left to fix', pg.input_value('#vio-cc-in') == 'not-an-email' and pg.locator('.vio-cc-chip').count() == 4)
        pg.click("button:has-text('Submit Violation')"); pg.wait_for_timeout(800)
        check('submit waits while a bad address is typed', not sent)
        pg.fill('#vio-cc-in', ''); pg.locator('.vio-cc-chip button').nth(3).click()
        check('a chip can be removed', pg.locator('.vio-cc-chip').count() == 3)
        pg.click("button:has-text('Submit Violation')"); pg.wait_for_timeout(1500)
        emp = [m for m in sent if any(t.get('email') == 'person1@mcq-test.invalid' for t in m.get('to', []))]
        check('the staff member is emailed', len(emp) == 1, sent)
        cc = [x['email'] for x in (emp[0].get('cc') if emp else [])]
        check('with the CC list', cc == ['area@mcq-test.invalid', 'Owner.Test@mcq-test.invalid', 'second@mcq-test.invalid'], cc)
        check('record saved', pg.evaluate("DB.modules.violation.records.some(r=>r.staffName==='Test Person One')"))
        check('recent CC remembered for next time', 'Owner.Test@mcq-test.invalid' in pg.evaluate("localStorage.getItem('mcq_vio_cc_recent')||''"))

        print('\n2. a hidden person cannot be recorded')
        sent.clear()
        new_case(pg, 'TAN KHOI NGUYEN LE')
        pg.click("button:has-text('Submit Violation')"); pg.wait_for_timeout(1200)
        check('nothing recorded, nothing emailed', not sent and not pg.evaluate("DB.modules.violation.records.some(r=>/khoi/i.test(r.staffName))"))
        check('a manager has no Hidden button', pg.locator("button:has-text('Hidden (')").count() == 0)
        check('no page errors', not errs, errs)

        print('\n2b. text the staff member (SMS)')
        sent.clear(); sms = []
        def cap_sms(route):
            sms.append(json.loads(route.request.post_data or '{}'))
            route.fulfill(status=200, content_type='application/json', body=json.dumps({'ok': True, 'to': '61412345678', 'parts': 1}))
        pg.route('**/api/send-sms', cap_sms)
        new_case(pg, 'Test Person One')
        check('the text option is there, off by default',
              pg.locator('#vio-sms-on').count() == 1 and not pg.is_checked('#vio-sms-on') and not pg.is_visible('#vio-sms-to'))
        pg.click("button:has-text('Submit Violation')"); pg.wait_for_timeout(1200)
        check('left off: no text is sent', not sms and len(sent) >= 1, (sms, len(sent)))
        sent.clear()
        new_case(pg, 'Test Person One')
        pg.check('#vio-sms-on')
        check('ticked: From and To boxes show', pg.is_visible('#vio-sms-from') and pg.is_visible('#vio-sms-to'))
        check('the staff mobile is filled from the profile', pg.input_value('#vio-sms-to') == '0412 345 678', pg.input_value('#vio-sms-to'))
        if os.environ.get('SHOT_DIR'):
            pg.locator('.vio-sms-on').locator('xpath=..').screenshot(path=os.path.join(os.environ['SHOT_DIR'], 'vio_sms.png'))
        pg.click("button:has-text('Submit Violation')"); pg.wait_for_timeout(800)
        check('no sender number: nothing recorded yet', not sms and not sent)
        pg.fill('#vio-sms-from', '0400 111 222')
        pg.fill('#vio-cc-in', 'boss@mcq-test.invalid')            # typed, not yet a chip

        print('\n2c. preview before sending')
        pg.click("button:has-text('Preview email')"); pg.wait_for_selector('#mcq-modal .vio-prev-frame', timeout=5000)
        pg.wait_for_timeout(600)
        meta = pg.inner_text('#mcq-modal .vio-prev-meta')
        check('preview shows To, CC and the subject', 'person1@mcq-test.invalid' in meta and 'boss@mcq-test.invalid' in meta
              and 'Violation notice' in meta, meta)
        frame = pg.frame_locator('#mcq-modal .vio-prev-frame').locator('body').inner_text()
        check('the email itself, as sent', 'Dear Test Person One' in frame and 'Test description (automated test)' in frame
              and 'MCQ' in frame, frame[:200])
        check('and the text message', 'MCQ Mirrabooka: Test Person One' in pg.inner_text('#mcq-modal .vio-prev-sms')
              and '1 SMS' in pg.inner_text('#mcq-modal'))
        check('nothing sent or saved by previewing', not sms and not sent and pg.evaluate(
            "DB.modules.violation.records.filter(r=>r.staffName==='Test Person One').length") == 2)
        if os.environ.get('SHOT_DIR'):
            pg.locator('#mcq-modal .lb-panel').screenshot(path=os.path.join(os.environ['SHOT_DIR'], 'vio_preview.png'))
            pg.set_viewport_size({'width': 390, 'height': 844}); pg.wait_for_timeout(400)
            pg.screenshot(path=os.path.join(os.environ['SHOT_DIR'], 'vio_preview_phone.png'))
            pg.set_viewport_size({'width': 1280, 'height': 900})
        pg.click("#mcq-modal button:has-text('Back to the form')")
        check('back to the form, nothing lost', pg.locator('#mcq-modal').count() == 0 and pg.input_value('#vio-sms-from') == '0400 111 222'
              and pg.input_value('#vio-desc') == 'Test description (automated test)')
        pg.click("button:has-text('Preview email')"); pg.wait_for_selector('#mcq-modal')
        pg.click("#mcq-modal button:has-text('Submit Violation')"); pg.wait_for_timeout(2000)
        check('submitted from the preview', pg.locator('#mcq-modal').count() == 0)
        check('one text sent', len(sms) == 1, sms)
        m = sms[0] if sms else {}
        check('from and to as typed', m.get('to') == '0412 345 678' and m.get('from') == '0400 111 222', m)
        txt = m.get('text') or ''
        check('the text names the store, the person, the rule and the step, in one SMS',
              txt.startswith('MCQ Mirrabooka: Test Person One, a violation was recorded on ') and '(Verbal Discussion). Please see your manager.' in txt and len(txt) <= 160, txt)
        check('the email still went too', len(sent) == 1)
        check('the record says it was texted', pg.evaluate(
            "(DB.modules.violation.records.find(r=>r.staffName==='Test Person One'&&r.sms)||{sms:{}}).sms.status") == 'sent')
        check('the card shows it', 'Texted to 0412 345 678' in pg.inner_text('#content'))
        check('the sender is remembered on this device', pg.evaluate("localStorage.getItem('mcq_vio_sms_from')") == '0400 111 222')

        pg.unroute('**/api/send-sms')
        pg.route('**/api/send-sms', lambda route: route.fulfill(status=200, content_type='application/json',
                 body=json.dumps({'ok': False, 'error': 'Brevo has no SMS credit left. Buy SMS credits in Brevo, then send again.'})))
        new_case(pg, 'Area Manager Test')          # no mobile on the profile
        pg.check('#vio-sms-on')
        check('no mobile on the profile: it says so; the sender is filled in',
              pg.input_value('#vio-sms-to') == '' and 'No mobile' in pg.inner_text('#vio-sms-tohint')
              and pg.input_value('#vio-sms-from') == '0400 111 222', (pg.input_value('#vio-sms-to'), pg.inner_text('#vio-sms-tohint')))
        pg.fill('#vio-sms-to', '08 9345'); pg.click("button:has-text('Submit Violation')"); pg.wait_for_timeout(600)
        check('a number too short is refused', not pg.evaluate("DB.modules.violation.records.some(r=>r.staffName==='Area Manager Test')"))
        pg.fill('#vio-sms-to', '0499 888 777')
        pg.click("button:has-text('Submit Violation')"); pg.wait_for_timeout(2000)
        check('a failed text is shown on screen', 'Text NOT sent' in pg.inner_text('#toast'), pg.inner_text('#toast') if pg.locator('#toast').count() else None)
        check('and kept on the record', pg.evaluate(
            "(DB.modules.violation.records.find(r=>r.staffName==='Area Manager Test')||{sms:{}}).sms.status") == 'failed')
        check('the card shows why', 'not sent: Brevo has no SMS credit' in pg.inner_text('#content'))
        check('no page errors', not errs, errs)
        pg.context.close()

        print('\n3. Super\'s hidden list')
        pg, errs = signin(b, '7901')
        pg.evaluate("location.hash='#/violation'"); pg.wait_for_timeout(2000)
        btn = pg.locator("button:has-text('Hidden (')")
        check('Super sees "Hidden (1)"', btn.count() == 1 and '(1)' in btn.inner_text(), btn.inner_text() if btn.count() else None)
        btn.click(); pg.wait_for_timeout(400)
        check('the list names the default person', 'Le Tan Khoi Nguyen' in pg.inner_text('#mcq-modal'))
        pg.fill('#vio-hid-in', 'Test Person One'); pg.click("#mcq-modal button:has-text('Hide')"); pg.wait_for_timeout(1500)
        check('a second person hidden', db.vio_hidden_names() == ['Le Tan Khoi Nguyen', 'Test Person One'], db.vio_hidden_names())
        pg.locator("#mcq-modal .vio-hid-row", has_text='Test Person One').locator('button').click(); pg.wait_for_timeout(1500)
        check('and shown again', db.vio_hidden_names() == ['Le Tan Khoi Nguyen'], db.vio_hidden_names())
        check('no page errors', not errs, errs)
        b.close()
finally:
    srv.shutdown(); shutil.rmtree(TMP, ignore_errors=True)

print('\n%s' % ('ALL PASS' if not fails else ('%d FAILED: %s' % (len(fails), fails))))
sys.exit(1 if fails else 0)
