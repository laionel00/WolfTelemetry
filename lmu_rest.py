"""Read-only LMU garage setup snapshots, inspired by TinyPedal's REST API use.
No requests to external services, GET only on loopback. No game writes.
"""
import json, os, re, time
from urllib.request import urlopen
from urllib.error import URLError, HTTPError

SETUP_ENDPOINTS = ('/rest/garage/UIScreen/CarSetupOverview', '/rest/garage/getPlayerGarageData')
# Actual setup fields are named VM_*. Exclude changing strategies/consumables.
EXCLUDE = ('fuel', 'energy', 'virtual', 'tirecompound', 'tyrecompound', 'tireset', 'tyreset', 'wear', 'damage', 'weather', 'pitstop', 'repair', 'refuel')

def is_setup_field(path):
    low=path.lower().replace('_','')
    if any(x in low for x in EXCLUDE): return False
    return ('vm_' in path.lower() or 'carsetup' in path.lower() or 'setup' in path.lower())

def collect_settings(obj, parent='', depth=0):
    """Recognize LMU value/stringValue setting objects; retain exact formatted labels."""
    if depth>12:return {}
    result={}
    if isinstance(obj, dict):
        if 'value' in obj and ('stringValue' in obj or 'lastSavedStringValue' in obj) and is_setup_field(parent):
            val=obj.get('value'); label=obj.get('stringValue')
            if isinstance(val,(int,float,str,bool)) and not isinstance(val,(dict,list)):
                key=parent[-220:]
                result[key]={'value':val,'display':str(label)[:160] if label is not None else str(val),
                             'min':obj.get('min') if isinstance(obj.get('min'),(int,float)) else None,
                             'max':obj.get('max') if isinstance(obj.get('max'),(int,float)) else None}
                return result
        for k,v in obj.items():
            if not isinstance(k,str):continue
            result.update(collect_settings(v, parent+'.'+k if parent else k,depth+1))
    elif isinstance(obj,list):
        for i,item in enumerate(obj[:300]):
            result.update(collect_settings(item,f'{parent}[{i}]',depth+1))
    return result

class SetupRestReader:
    def __init__(self, port=None, interval=5):
        self.port=int(port or os.environ.get('WOLF_LMU_REST_PORT','6397'))
        if not 1<=self.port<=65535:raise ValueError('Invalid local REST port')
        self.interval=max(2,float(interval));self.next_poll=0;self.last=None;self.last_error=None
    def poll(self):
        if time.monotonic()<self.next_poll:return None
        self.next_poll=time.monotonic()+self.interval
        for path in SETUP_ENDPOINTS:
            try:
                with urlopen(f'http://127.0.0.1:{self.port}{path}',timeout=0.7) as res:
                    if res.status!=200:continue
                    raw=res.read(2_000_001)
                if len(raw)>2_000_000:continue
                obj=json.loads(raw)
                settings=collect_settings(obj)
                if settings:
                    self.last_error=None
                    return {'source':path,'settings':settings}
            except (OSError,ValueError,HTTPError,URLError,TimeoutError,json.JSONDecodeError) as e:
                self.last_error=str(e)[:180]
        return None

def persist_snapshot(conn, session_id, lap, payload):
    """Store first state as baseline; subsequent changed values as immutable history."""
    conn.execute('''CREATE TABLE IF NOT EXISTS setup_snapshots (
      id INTEGER PRIMARY KEY, session_id INTEGER NOT NULL, lap INTEGER NOT NULL,
      captured_at TEXT NOT NULL DEFAULT (datetime('now')),
      endpoint TEXT NOT NULL, settings_json TEXT NOT NULL)''')
    conn.execute('CREATE INDEX IF NOT EXISTS idx_setup_snap_session ON setup_snapshots(session_id,id)')
    current=payload['settings']
    prev_row=conn.execute('SELECT settings_json FROM setup_snapshots WHERE session_id=? ORDER BY id DESC LIMIT 1',(session_id,)).fetchone()
    prev=json.loads(prev_row[0]) if prev_row else {}
    if prev_row is not None and current==prev:return 0
    conn.execute('INSERT INTO setup_snapshots(session_id,lap,endpoint,settings_json) VALUES(?,?,?,?)',
                (session_id,lap,payload['source'],json.dumps(current,ensure_ascii=False)))
    changes=0
    # Don't mark the initial setup as a user modification. It is the baseline.
    if prev_row:
        for key, new in current.items():
            old=prev.get(key)
            if old is None or (new['value']==old.get('value') and new['display']==old.get('display')):continue
            numeric_new=new.get('value');numeric_old=old.get('value')
            if isinstance(numeric_new,bool) or not isinstance(numeric_new,(int,float)) or isinstance(numeric_old,bool) or not isinstance(numeric_old,(int,float)):
                # Strings still accessible in full snapshot history.
                continue
            note=f"REST LMU: {old.get('display','')} → {new.get('display','')}"[:300]
            conn.execute('''INSERT INTO setup_changes(session_id,lap,part,old_value,new_value,unit,note,source)
                VALUES(?,?,?,?,?,?,?,?)''',(session_id,lap,key[:90],numeric_old,numeric_new,'cliques/índice',note,'LMU REST'))
            changes+=1
    return changes
