"""Android photo + session-restore, end to end in a real browser engine (Playwright).

Runs a throwaway copy of the app (temp SQLite, test accounts) and drives it like the
Morley manager's Android phone: the in-app camera for checklist and bin photos, the
gallery way out, a blocked camera, an iPad (untouched), and a page Android closed in
the background coming back without the sign-in screen.

Needs:  pip install playwright flask pillow && python -m playwright install chromium webkit
Run:    python3 tests/android_photo_e2e.py
"""
import os, sys, tempfile, threading, shutil, time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
TMP = tempfile.mkdtemp(prefix='mcq_android_e2e_')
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

PORT = 8797
URL = 'http://127.0.0.1:%d/' % PORT
c = db.connect(); t = db.now()
for aid, role, name in (('9901', 'admin', 'Test Manager'), ('9902', 'staff', 'Test Lead')):
    c.execute('INSERT INTO accounts(id,password,role,store_id,staff_id,name,email,department,activated,created_at,updated_at) '
              'VALUES(?,?,?,?,?,?,?,?,1,?,?)', (aid, 'pw-' + aid, role, 'Morley', '', name, '', 'Grocery', t, t))
c.commit(); c.close()
SLOW_ME = {'on': False, 'n': 0}
@flask_app.app.before_request
def _slow_me():                           # a slow server answer, on the server's own thread
    from flask import request
    if SLOW_ME['on'] and request.path == '/api/me':
        SLOW_ME['n'] += 1; time.sleep(4)
srv = make_server('127.0.0.1', PORT, flask_app.app, threaded=True)
threading.Thread(target=srv.serve_forever, daemon=True).start()

def photos_on_server():
    c = db.connect()
    try: return c.execute('SELECT COUNT(*) AS n FROM photos').fetchone()['n']
    finally: c.close()

def signin(ctx, lid, errs):
    pg = ctx.new_page()
    pg.on('pageerror', lambda e: errs.append(str(e)[:200]))
    pg.goto(URL, wait_until='networkidle')
    pg.fill('#login-id', lid); pg.fill('#login-pw', 'pw-' + lid); pg.click('.login-btn')
    pg.wait_for_function("window.State && State.account", timeout=15000); pg.wait_for_timeout(1500)
    return pg

def shoot(pg):
    pg.wait_for_selector('#mcq-cam', timeout=5000)
    pg.wait_for_function("(()=>{const v=document.querySelector('#mcq-cam video'); return v && v.videoWidth>0;})()", timeout=10000)
    pg.click('#mcq-cam [data-a=shoot]')
    pg.wait_for_selector('#mcq-cam .mcqcam-review:not([hidden])', timeout=5000)
    pg.click('#mcq-cam [data-a=use]')
    pg.wait_for_timeout(2500)

try:
    with sync_playwright() as p:
        chrome = p.chromium.launch(args=['--use-fake-device-for-media-stream', '--use-fake-ui-for-media-stream'])
        android = dict(p.devices['Pixel 5'])

        print('\n1. Dept Lead, Android: Store Checklist photo with the in-app camera')
        errs = []
        ctx = chrome.new_context(**android, permissions=['camera'])
        pg = signin(ctx, '9902', errs)
        pg.evaluate("location.hash='#/checklist'"); pg.wait_for_timeout(2500)
        pg.evaluate("window.__alive='same page'")
        before = photos_on_server()
        slot = pg.locator('label.ck-slot').first
        check('a photo slot is on the checklist', slot.count() == 1)
        slot.click()
        check('the camera opens inside the page (no camera app)', pg.locator('#mcq-cam').count() == 1)
        shoot(pg)
        check('camera closed after Use photo', pg.locator('#mcq-cam').count() == 0)
        n_ph = pg.evaluate("Object.values(State.chk.state||{}).reduce((t,s)=>t+((s&&s.photos)||[]).length,0)")
        check('the FIRST photo is on the task', n_ph == 1, n_ph)
        check('stored as a photo, not a temporary preview',
              pg.evaluate("Object.values(State.chk.state).some(s=>(s.photos||[]).some(u=>u && !/^blob:/.test(u)))"))
        check('the page was never reloaded', pg.evaluate("window.__alive") == 'same page')
        pg.wait_for_timeout(3000)
        check('the photo reached the server', photos_on_server() == before + 1, (before, photos_on_server()))
        check('the camera was released', pg.evaluate("!document.querySelector('#mcq-cam')"))
        check('no page errors', not errs, errs)
        ctx.close()

        print('\n2. Manager, Android: bin photo')
        errs = []
        ctx = chrome.new_context(**android, permissions=['camera'])
        pg = signin(ctx, '9901', errs)
        pg.evaluate("location.hash='#/binadmin'"); pg.wait_for_timeout(2000)
        day = pg.evaluate("(binCfg().activeDays||[])[0]")
        pg.evaluate("binSelect(%r)" % day); pg.wait_for_timeout(500)
        pg.evaluate("window.__alive='same page'")
        pg.locator('label.bin-photo').first.click()
        check('the camera opens inside the page', pg.locator('#mcq-cam').count() == 1)
        shoot(pg)
        check('bin photo attached first time', bool(pg.evaluate("binState().photo")), pg.evaluate("binState().photo"))
        check('still signed in, same page', pg.evaluate("!!State.account && window.__alive==='same page'"))
        check('no page errors', not errs, errs)

        print('\n3. ways out')
        pg.locator('label.bin-photo').first.click(); pg.wait_for_selector('#mcq-cam')
        with pg.expect_file_chooser(timeout=5000) as fc:
            pg.click('#mcq-cam [data-a=gallery]')
        check('Gallery opens the phone\'s own picker', fc.value is not None and pg.locator('#mcq-cam').count() == 0)
        import io
        from PIL import Image
        buf = io.BytesIO(); Image.new('RGB', (640, 480), (90, 160, 90)).save(buf, 'JPEG')
        old = pg.evaluate("binState().photo")
        fc.value.set_files(files=[{'name': 'g.jpg', 'mimeType': 'image/jpeg', 'buffer': buf.getvalue()}])
        pg.wait_for_timeout(2000)
        check('a gallery photo still lands', pg.evaluate("binState().photo") not in (None, old))
        pg.locator('label.bin-photo').first.click(); pg.wait_for_selector('#mcq-cam')
        pg.click('#mcq-cam [data-a=close]')
        check('closing the camera changes nothing', pg.locator('#mcq-cam').count() == 0 and bool(pg.evaluate("binState().photo")))
        ctx.close()

        print('\n4. camera blocked for the site')
        ctx = chrome.new_context(**android)                      # no camera permission
        pg = signin(ctx, '9901', [])
        pg.evaluate("location.hash='#/binadmin'"); pg.wait_for_timeout(1500)
        pg.evaluate("()=>{ navigator.mediaDevices.getUserMedia=()=>Promise.reject(Object.assign(new Error('blocked'),{name:'NotAllowedError'})); }")
        pg.locator('label.bin-photo').first.click(); pg.wait_for_selector('#mcq-cam .mcqcam-msg:not([hidden])', timeout=5000)
        check('it says so, and the button is off', 'blocked' in pg.inner_text('#mcq-cam .mcqcam-msg')
              and pg.is_disabled('#mcq-cam [data-a=shoot]'))
        with pg.expect_file_chooser(timeout=5000) as fc:
            pg.click('#mcq-cam [data-a=native]')
        check('Phone camera still works', fc.value is not None)
        ctx.close()

        print('\n5. a page Android closed comes straight back')
        ctx = chrome.new_context(**android, permissions=['camera'])
        pg = signin(ctx, '9902', [])
        pg.evaluate("location.hash='#/checklist'"); pg.wait_for_timeout(1500)
        check('the account is remembered beside the token', pg.evaluate("!!localStorage.getItem('mcq_acct_snap')"))
        SLOW_ME['on'] = True
        pg.evaluate("sessionStorage.clear()")                     # what Android's kill does
        t0 = time.time(); pg.reload(wait_until='domcontentloaded')
        pg.wait_for_function("window.State && State.account && document.querySelector('#content') && document.querySelector('#content').innerText.length>20", timeout=10000)
        took = time.time() - t0
        check('back in under 2.5 s without waiting for the server (%.1fs)' % took, took < 2.5, took)
        check('on the same page (checklist)', pg.evaluate("location.hash") == '#/checklist')
        pg.wait_for_timeout(5000)
        check('and the server was still asked in the background', SLOW_ME['n'] >= 1)
        check('still signed in after the server said yes', pg.evaluate("!!State.account"))
        SLOW_ME['on'] = False

        c = db.connect(); c.execute('DELETE FROM tokens WHERE account_id=?', ('9902',)); c.commit(); c.close()
        pg.evaluate("sessionStorage.clear()"); pg.reload(wait_until='domcontentloaded'); pg.wait_for_timeout(4000)
        check('a session the server no longer accepts still signs out',
              pg.evaluate("!State.account") and pg.locator('#login-pw').count() == 1)
        check('and the remembered copy is gone', pg.evaluate("!localStorage.getItem('mcq_acct_snap')"))
        ctx.close()

        print('\n6. signing out forgets it')
        ctx = chrome.new_context(**android)
        pg = signin(ctx, '9901', [])
        pg.evaluate("logout()"); pg.wait_for_timeout(2500)
        check('no remembered account after Sign out', pg.evaluate("!localStorage.getItem('mcq_acct_snap')"))
        pg.evaluate("sessionStorage.clear()"); pg.reload(wait_until='networkidle'); pg.wait_for_timeout(1500)
        check('reload after Sign out shows the sign-in page', pg.locator('#login-pw').count() == 1)
        ctx.close()
        chrome.close()

        print('\n7. iPad: unchanged, the native picker as before')
        wk = p.webkit.launch()
        ctx = wk.new_context(**p.devices['iPad (gen 7)'])
        pg = signin(ctx, '9902', [])
        pg.evaluate("location.hash='#/checklist'"); pg.wait_for_timeout(2000)
        with pg.expect_file_chooser(timeout=5000) as fc:
            pg.locator('label.ck-slot').first.click()
        check('iPad opens its own picker, no in-app camera', fc.value is not None and pg.locator('#mcq-cam').count() == 0)
        ctx.close(); wk.close()
finally:
    srv.shutdown(); shutil.rmtree(TMP, ignore_errors=True)

print('\n%s' % ('ALL PASS' if not fails else ('%d FAILED: %s' % (len(fails), fails))))
sys.exit(1 if fails else 0)
