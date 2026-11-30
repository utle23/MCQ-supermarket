"""Bin Checklist days must stay as the manager set them — the Morley "every day" setting
kept coming back as Tue/Thu/Fri because an older device autosaved its cached days.
Run:  python3 tests/bin_config_server.py                                        """
import json, os, shutil, sys, tempfile

TMP = tempfile.mkdtemp(prefix='mcqbin_')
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

EVERY = ['Mon', 'Tue', 'Wed', 'Thu', 'Fri', 'Sat', 'Sun']
OLD = ['Tue', 'Thu', 'Fri']
TASKS = [{'id': 'bin-1', 'task': 'Bins out to the kerb'}, {'id': 'bin-2', 'task': 'Photo of the bin area'}]

def blob(days, tasks=TASKS, records=None):
    return {'state': {'schemaVersion': 2, 'store': 'Morley',
                      'binAdmin': json.dumps({'activeDays': days, 'checklist': tasks, 'records': records or []})}}

try:
    db.init_db()
    fl = Flask(__name__); fl.register_blueprint(backend.api); cl = fl.test_client()
    mgr = db.issue_token('admin', 'Morley', staff_name='Quin (test)')
    lead_ipad = db.issue_token('staff', 'Morley', staff_name='Lead iPad (test)')
    mal = db.issue_token('admin', 'Malaga', staff_name='Malaga Mgr (test)')
    sup = db.issue_token('super', None, staff_name='Super (test)')
    H = lambda t: {'Authorization': 'Bearer ' + t}
    days = lambda store='Morley', tok=None: json.loads(cl.get('/api/state/' + store, headers=H(tok or mgr)).get_json()['state']['binAdmin'])['activeDays']

    print('\n1. the store starts on Tue/Thu/Fri')
    cl.post('/api/state/Morley', headers=H(lead_ipad), json=blob(OLD))
    check('seeded', days() == OLD, days())

    print('\n2. Quin sets every day (Bin Checklist -> Edit)')
    r = cl.post('/api/bin-config/Morley', headers=H(mgr), json={'activeDays': EVERY, 'checklist': TASKS}).get_json()
    check('saved', r.get('ok') and r['activeDays'] == EVERY, r)
    check('stored', days() == EVERY, days())

    print('\n3. the lead\'s iPad, open since last week, autosaves its old copy')
    rec = {'id': 'binrec-1', 'store': 'Morley', 'date': '2026-11-30', 'by': 'Lead'}
    cl.post('/api/state/Morley', headers=H(lead_ipad), json=blob(OLD, records=[rec]))
    check('every day is kept (no revert)', days() == EVERY, days())
    st = cl.get('/api/state/Morley', headers=H(mgr)).get_json()['state']
    recs = json.loads(st['binAdmin'])['records']
    check('the bin record it carried is still saved', [x['id'] for x in recs] == ['binrec-1'], recs)
    check('an old copy without the task list cannot blank it either',
          (cl.post('/api/state/Morley', headers=H(lead_ipad), json=blob(OLD, tasks=[])) and
           json.loads(cl.get('/api/state/Morley', headers=H(mgr)).get_json()['state']['binAdmin'])['checklist'] == TASKS))
    cl.post('/api/state/Morley', headers=H(lead_ipad), json={'state': {'schemaVersion': 2, 'store': 'Morley', 'binAdmin': json.dumps({'records': []})}})
    check('nor a save that sends no days at all', days() == EVERY, days())

    print('\n4. changing it on purpose still works, and stays per store')
    r = cl.post('/api/bin-config/Morley', headers=H(mgr), json={'activeDays': ['Sun', 'Mon', 'Bogus'], 'checklist': TASKS + [{'id': 'bin-1', 'task': 'dup'}]}).get_json()
    check('days cleaned and put in week order', r['activeDays'] == ['Mon', 'Sun'], r)
    check('duplicate task ids dropped', [t['id'] for t in r['checklist']] == ['bin-1', 'bin-2'], r['checklist'])
    cl.post('/api/bin-config/Morley', headers=H(mgr), json={'activeDays': EVERY, 'checklist': TASKS})
    ms = cl.get('/api/state/Malaga', headers=H(sup)).get_json()['state']
    check('Malaga untouched', ms is None or json.loads(ms.get('binAdmin') or '{}').get('activeDays') != EVERY, ms)
    check('a Super can set Morley too', cl.post('/api/bin-config/Morley', headers=H(sup), json={'activeDays': EVERY, 'checklist': TASKS}).get_json().get('ok'))

    print('\n5. who may change it')
    check('a dept lead cannot', cl.post('/api/bin-config/Morley', headers=H(lead_ipad), json={'activeDays': OLD, 'checklist': TASKS}).status_code == 403)
    check('another store\'s manager cannot', cl.post('/api/bin-config/Morley', headers=H(mal), json={'activeDays': OLD, 'checklist': TASKS}).status_code == 403)
    check('signed out cannot', cl.post('/api/bin-config/Morley', json={'activeDays': OLD, 'checklist': TASKS}).status_code == 401)
    check('nonsense is refused', cl.post('/api/bin-config/Morley', headers=H(mgr), json={'activeDays': 'everyday'}).status_code == 400)
    check('still every day after all that', days() == EVERY, days())
finally:
    shutil.rmtree(TMP, ignore_errors=True)

print('\n%s' % ('ALL PASS' if not fails else ('%d FAILED: %s' % (len(fails), fails))))
sys.exit(1 if fails else 0)
