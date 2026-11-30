"""Moving a manager to another store (Account Management -> Store) — end to end against a
throwaway sqlite DB. The old session must stop, the next sign-in lands on the new store.
Run:  python3 tests/account_move_server.py                                      """
import os, shutil, sys, tempfile

TMP = tempfile.mkdtemp(prefix='mcqmove_')
os.environ['DATA_DIR'] = TMP
os.environ['UPLOADS_DIR'] = os.path.join(TMP, 'uploads')
os.environ.pop('DATABASE_URL', None)
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, 'server')); sys.path.insert(0, ROOT)
os.chdir(ROOT)

import db, app as backend                  # noqa: E402
from flask import Flask                    # noqa: E402

fails = []
def check(n, c, e=None):
    print(('  ok   ' if c else '  FAIL ') + n + (('  -> ' + repr(e)) if (not c and e is not None) else ''))
    if not c: fails.append(n)

try:
    db.init_db()
    fl = Flask(__name__); fl.register_blueprint(backend.api); cl = fl.test_client()
    t = db.now(); c = db.connect()
    c.execute('INSERT INTO accounts(id,password,role,store_id,staff_id,name,email,activated,acct_admin,created_at,updated_at) '
              'VALUES(?,?,?,?,?,?,?,1,1,?,?)', ('7999', 'admin-pw', 'super', None, '', 'Test Admin', 'admin@mcq-test.invalid', t, t))
    c.execute('INSERT INTO accounts(id,password,role,store_id,staff_id,name,email,activated,created_at,updated_at) '
              'VALUES(?,?,?,?,?,?,?,1,?,?)', ('1999', 'mgr-pw-1', 'admin', 'Morley', '', 'Test Manager', 'mgr@mcq-test.invalid', t, t))
    c.commit(); c.close()
    db.update_account('1999', {'name': 'Test Manager'})    # links a Morley staff profile, as real accounts have
    H = lambda tok: {'Authorization': 'Bearer ' + tok}
    login = lambda i, p: cl.post('/api/login', json={'mode': 'auto', 'id': i, 'password': p}).get_json()

    print('\n1. before the move')
    adm = login('7999', 'admin-pw')['token']
    r = login('1999', 'mgr-pw-1'); old_tok = r['token']
    check('manager signs in to Morley', r['ok'] and r['store'] == 'Morley' and r['role'] == 'admin', r)
    second = login('1999', 'mgr-pw-1')['token']           # a second device
    check('session works', cl.get('/api/me', headers=H(old_tok)).get_json().get('store') == 'Morley')
    check('Morley data open to them', cl.get('/api/state/Morley', headers=H(old_tok)).status_code == 200)
    check('Malaga closed to them', cl.get('/api/state/Malaga', headers=H(old_tok)).status_code == 403)

    print('\n2. Account Management: Store -> Malaga')
    r = cl.post('/api/account/update', headers=H(adm), json={'id': '1999', 'patch': {'store_id': 'Malaga'}}).get_json()
    check('saved', r.get('ok'), r)
    check('old session ended on this device', cl.get('/api/me', headers=H(old_tok)).status_code == 401)
    check('and on the other device', cl.get('/api/me', headers=H(second)).status_code == 401)
    check('Morley no longer reachable with it', cl.get('/api/state/Morley', headers=H(old_tok)).status_code == 401)
    check('the admin doing the move is not signed out', cl.get('/api/me', headers=H(adm)).status_code == 200)

    print('\n3. signing in again')
    r = login('1999', 'mgr-pw-1'); new_tok = r['token']
    check('same ID + password, now Malaga', r['ok'] and r['store'] == 'Malaga' and r['role'] == 'admin', r)
    check('Malaga open', cl.get('/api/state/Malaga', headers=H(new_tok)).status_code == 200)
    check('Morley closed', cl.get('/api/state/Morley', headers=H(new_tok)).status_code == 403)
    c = db.connect()
    rows = {(x['store_id'], bool(__import__('json').loads(x['data_json']).get('archived'))) for x in
            c.execute('SELECT store_id,data_json FROM staff').fetchall()
            if 'mgr@mcq-test.invalid' in (x['data_json'] or '')}
    c.close()
    check('staff profile: archived in Morley, active in Malaga', rows == {('Morley', True), ('Malaga', False)}, rows)

    print('\n4. other edits do not sign anyone out')
    r = cl.post('/api/account/update', headers=H(adm), json={'id': '1999', 'patch': {'name': 'Test Manager Two'}}).get_json()
    check('a name change keeps the session', r.get('ok') and cl.get('/api/me', headers=H(new_tok)).status_code == 200)
    cl.post('/api/account/update', headers=H(adm), json={'id': '1999', 'patch': {'role': 'staff', 'department': 'Grocery'}})
    check('a change of access (Manager -> Dept Lead) ends it', cl.get('/api/me', headers=H(new_tok)).status_code == 401)
    r = login('1999', 'mgr-pw-1')
    check('and the next sign-in has the new access', r['ok'] and r['role'] == 'staff' and r['store'] == 'Malaga', r)
finally:
    shutil.rmtree(TMP, ignore_errors=True)

print('\n%s' % ('ALL PASS' if not fails else ('%d FAILED: %s' % (len(fails), fails))))
sys.exit(1 if fails else 0)
