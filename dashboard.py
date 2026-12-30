"""Wolf Telemetry dashboard etapa A; Python 3.10+, no third-party dependencies."""
from __future__ import annotations
import diagnostics
import preferences
import sys
import argparse, json, sqlite3, webbrowser, math, re, logging
from contextlib import closing
from collections import defaultdict
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlparse, parse_qs

ROOT = Path(__file__).resolve().parent
DEFAULT_DB = ROOT / 'data' / 'wolf_telemetry.db'
HTML = (ROOT / 'dashboard.html').read_text(encoding='utf8') if (ROOT / 'dashboard.html').exists() else ''

def connect(db):
    con=sqlite3.connect(f'file:{db.as_posix()}?mode=ro', uri=True, timeout=3)
    con.row_factory=sqlite3.Row
    return con

def ensure_db(db):
    db.parent.mkdir(parents=True,exist_ok=True)
    from wolf import SCHEMA, ensure_session_type_column
    with closing(sqlite3.connect(db,timeout=8)) as c, c:
        c.executescript(SCHEMA)
        ensure_session_type_column(c)
        c.execute("CREATE TABLE IF NOT EXISTS imported_setups(session_id INTEGER PRIMARY KEY, filename TEXT NOT NULL, settings_json TEXT NOT NULL, imported_at TEXT DEFAULT CURRENT_TIMESTAMP)")
        c.execute('CREATE TABLE IF NOT EXISTS session_flags(session_id INTEGER PRIMARY KEY, favorite INTEGER NOT NULL DEFAULT 0)')
        c.execute('''CREATE TABLE IF NOT EXISTS setup_changes (
          id INTEGER PRIMARY KEY, session_id INTEGER NOT NULL, lap INTEGER NOT NULL,
          part TEXT NOT NULL, old_value REAL, new_value REAL NOT NULL,
          unit TEXT NOT NULL DEFAULT '', note TEXT NOT NULL DEFAULT '',
          registered_at TEXT NOT NULL DEFAULT (datetime('now')),
          FOREIGN KEY(session_id) REFERENCES sessions(id))''')
        c.execute('CREATE INDEX IF NOT EXISTS ix_setup_session_lap ON setup_changes(session_id,lap)')
        if 'source' not in [r[1] for r in c.execute('PRAGMA table_info(setup_changes)')]:c.execute("ALTER TABLE setup_changes ADD COLUMN source TEXT NOT NULL DEFAULT 'manual'")
        c.execute("""CREATE TABLE IF NOT EXISTS setup_snapshots(id INTEGER PRIMARY KEY,session_id INTEGER NOT NULL,lap INTEGER NOT NULL,captured_at TEXT NOT NULL DEFAULT (datetime('now')),endpoint TEXT NOT NULL,settings_json TEXT NOT NULL)""")
        discard_empty_sessions(c)
        merge_recent_fragmented_sessions(c, 12 * 60)


def delete_session(con,sid):
    for table in ('overlay_samples','dynamics','samples','lap_times','session_flags',
                  'setup_changes','setup_snapshots','imported_setups'):
        con.execute(f'DELETE FROM {table} WHERE session_id=?',(sid,))
    con.execute('DELETE FROM coach_library WHERE id LIKE ?',(f'{sid}.%',))
    con.execute("DELETE FROM coach_pref WHERE json_extract(value,'$.id') LIKE ?",(f'{sid}.%',))
    con.execute('DELETE FROM sessions WHERE id=?',(sid,))


VALID_LAP = """EXISTS (SELECT 1 FROM lap_times t WHERE t.session_id=s.id
                AND t.valid=1 AND t.lap>0 AND t.lap_time>0 AND t.lap_time<3600)"""


def discard_empty_sessions(con):
    # Hold the write lock across selection and deletion so a recorder cannot resume midway.
    if not con.in_transaction:
        con.execute("BEGIN IMMEDIATE")
    ids=[row[0] for row in con.execute(f"""SELECT s.id FROM sessions s
        WHERE datetime(s.ended_at)<datetime('now','-12 minutes') AND NOT {VALID_LAP}""")]
    for sid in ids:
        delete_session(con,sid)
    return ids


def maintain_history(db,stop):
    while not stop.wait(60):
        try:
            with closing(sqlite3.connect(db,timeout=2)) as con, con:
                discard_empty_sessions(con)
        except sqlite3.Error:
            logging.exception("History maintenance")


def session_models(con):
    """Resolve liveries only when their recorded model is unambiguous."""
    models,known,entries={},{},{}
    for sid,car in con.execute("SELECT id,car FROM sessions"):
        name=(car or "").strip()
        entries[sid]=name
        for order in ("DESC","ASC"):
            row=con.execute(f"""SELECT CASE WHEN json_valid(game_json)
                THEN json_extract(game_json,'$.scoring.model') END
                FROM samples WHERE session_id=? ORDER BY id {order} LIMIT 1""",(sid,)).fetchone()
            model=str(row[0] or "").strip().rstrip(".") if row else ""
            if model and model.casefold()!=name.casefold():
                models[sid]=model
                if name:known.setdefault(name.casefold(),set()).add(model)
                break
    for sid,name in entries.items():
        options=known.get(name.casefold(),set())
        if sid not in models and len(options)==1:
            models[sid]=next(iter(options))
    return models


def storage_usage(db):
    exe=Path(sys.executable) if getattr(sys,"frozen",False) else ROOT/"dist"/"WolfTelemetry.exe"
    def size(path):
        try:return path.stat().st_size
        except OSError:return 0
    app=size(exe)
    database=sum(size(Path(str(db)+suffix)) for suffix in ("","-wal","-shm"))
    return dict(app=app,database=database,total=app+database)


def history_plan(con,mode):
    if mode not in ("all","best_laps","best_sessions"):
        raise ValueError("Modo de limpeza inválido")
    con.execute("CREATE TEMP TABLE protected_laps(session_id INTEGER,lap INTEGER,PRIMARY KEY(session_id,lap))")
    if mode!="all":
        models=session_models(con)
        best={}
        for sid,track,car,lap,seconds in con.execute("""SELECT s.id,s.track,s.car,t.lap,t.lap_time
            FROM sessions s JOIN lap_times t ON t.session_id=s.id
            WHERE t.valid=1 AND t.lap_time>0 AND t.lap_time<3600 AND t.lap>0"""):
            key=((track or "").strip().casefold() or sid,(models.get(sid) or car or "").strip().casefold() or sid)
            candidate=(seconds,sid,lap)
            if key not in best or candidate<best[key]:
                best[key]=candidate
        if not best:
            raise ValueError("Nenhuma volta válida encontrada. Histórico mantido.")
        con.executemany("INSERT OR IGNORE INTO protected_laps VALUES(?,?)",
                        [(sid,lap) for _,sid,lap in best.values()])
    con.execute("CREATE TEMP TABLE whole_sessions(id INTEGER PRIMARY KEY)")
    if mode=="best_sessions":
        con.executemany("INSERT OR IGNORE INTO whole_sessions VALUES(?)",[(sid,) for _,sid,_ in best.values()])
        con.execute("""INSERT OR IGNORE INTO protected_laps SELECT session_id,lap FROM lap_times
                       WHERE session_id IN (SELECT id FROM whole_sessions)""")
    return dict(sessions=con.execute("SELECT count(*) FROM sessions").fetchone()[0],
                timed=con.execute("SELECT count(*) FROM lap_times").fetchone()[0],
                imports=con.execute("SELECT count(*) FROM coach_library WHERE payload IS NOT NULL").fetchone()[0],
                kept=con.execute("SELECT count(DISTINCT session_id) FROM protected_laps").fetchone()[0],
                laps=con.execute("SELECT count(*) FROM protected_laps").fetchone()[0],
                whole=con.execute("SELECT count(*) FROM whole_sessions").fetchone()[0])


def clear_history(con,mode,expected=None):
    con.execute('BEGIN IMMEDIATE')
    plan=history_plan(con,mode)
    if expected is not None and plan!=expected:
        raise ValueError("O histórico mudou. Confira a prévia novamente.")
    for table in ('coach_pref','coach_library','session_flags'):
        con.execute(f'DELETE FROM {table}')
    for table in ('overlay_samples','dynamics','samples','lap_times'):
        if mode=='all':
            con.execute(f'DELETE FROM {table}')
        elif mode=='best_sessions':
            con.execute(f'DELETE FROM {table} WHERE session_id NOT IN (SELECT id FROM whole_sessions)')
        else:
            con.execute(f"""DELETE FROM {table} WHERE NOT EXISTS (SELECT 1 FROM protected_laps p
                WHERE p.session_id={table}.session_id AND p.lap={table}.lap)""")
    for table in ('setup_changes','setup_snapshots','imported_setups'):
        con.execute(f'DELETE FROM {table} WHERE session_id NOT IN (SELECT id FROM whole_sessions)')
    con.execute('DELETE FROM sessions WHERE id NOT IN (SELECT session_id FROM protected_laps)')
    con.execute('UPDATE sessions SET sample_count=(SELECT count(*) FROM samples WHERE session_id=sessions.id)')
    con.execute('DROP TABLE protected_laps')
    con.execute('DROP TABLE whole_sessions')
    return plan


def clean_database(db,mode,expected):
    with closing(sqlite3.connect(db,timeout=30)) as con:
        with con:
            result=clear_history(con,mode,expected)
        # Deletion has committed. A busy reader or limited disk can defer compaction.
        try:
            con.execute('VACUUM')
            result['compacted']=con.execute('PRAGMA wal_checkpoint(TRUNCATE)').fetchone()[0]==0
        except sqlite3.Error:
            result['compacted']=False
    return result


def parse_svm(raw):
    section='HEADER'; result={}
    for line in raw.splitlines():
        line=line.strip()
        if line.startswith('[') and line.endswith(']'): section=line[1:-1]; continue
        if not line or line.startswith('//') or '=' not in line: continue
        key,value=line.split('=',1); code,sep,display=value.partition('//')
        result.setdefault(section,{})[key.strip()]={'raw':code.strip(),'display':display.strip() if sep else code.strip()}
    if 'VehicleClassSetting' not in result.get('HEADER',{}): raise ValueError('SVM inválido: classe do veículo ausente')
    return result

def merge_recent_fragmented_sessions(con, window_seconds):
    """Merges app restart fragments from the same track/car into one session."""
    import datetime
    rows=[]
    for r in con.execute('SELECT id,started_at,ended_at,track,car,session_type FROM sessions ORDER BY started_at,id'):
        rows.append({'id':r[0],'started_at':r[1],'ended_at':r[2],'track':r[3],'car':r[4],'session_type':r[5]})
    groups=[]
    protected={r[0] for r in con.execute(
        "SELECT CAST(id AS INTEGER) FROM coach_library WHERE favorite=1 AND hidden=0 AND payload IS NULL")}
    for row in rows:
        if row['id'] in protected:
            continue
        if not row['track'] or not row['car']: continue
        try:
            started=datetime.datetime.fromisoformat(str(row['started_at']).replace('Z','+00:00'))
        except (TypeError,ValueError): continue
        match=None
        for group in groups:
            keep=group[0]
            if keep['track']==row['track'] and keep['car']==row['car'] and keep['session_type']==row['session_type']:
                keep_time=datetime.datetime.fromisoformat(str(keep['started_at']).replace('Z','+00:00'))
                if abs((started-keep_time).total_seconds())<=window_seconds:
                    last=con.execute('SELECT elapsed,lap FROM samples WHERE session_id=? ORDER BY id DESC LIMIT 1',(group[-1]['id'],)).fetchone()
                    first=con.execute('SELECT elapsed,lap FROM samples WHERE session_id=? ORDER BY id LIMIT 1',(row['id'],)).fetchone()
                    if last and first and ((first[0] or 0)+1<(last[0] or 0) or (first[1] or 0)<(last[1] or 0)):
                        continue
                    match=group
                    break
        if match is None:
            groups.append([row])
        else:
            match.append(row)
    for group in groups:
        if len(group)<2: continue
        keep_id=int(group[0]['id'])
        source_ids=[int(r['id']) for r in group[1:]]
        for source_id in source_ids:
            if con.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='lap_times'").fetchone():
                for lt in con.execute('SELECT lap,lap_time,sector1,sector2,sector3,valid,captured_at FROM lap_times WHERE session_id=?',(source_id,)):
                    existing=con.execute('SELECT lap_time,sector1,sector2,sector3,valid FROM lap_times WHERE session_id=? AND lap=?',(keep_id,lt[0])).fetchone()
                    if existing is None:
                        con.execute('INSERT INTO lap_times(session_id,lap,lap_time,sector1,sector2,sector3,valid,captured_at) VALUES(?,?,?,?,?,?,?,?)',(keep_id,*lt))
                    elif existing[0] is None and lt[1] is not None:
                        con.execute('UPDATE lap_times SET lap_time=?,sector1=?,sector2=?,sector3=?,valid=?,captured_at=? WHERE session_id=? AND lap=?',(lt[1],lt[2],lt[3],lt[4],lt[5],lt[6],keep_id,lt[0]))
                con.execute('DELETE FROM lap_times WHERE session_id=?',(source_id,))
            for table in ('overlay_samples','dynamics','samples','setup_changes','setup_snapshots'):
                if con.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name=?",(table,)).fetchone():
                    con.execute(f'UPDATE {table} SET session_id=? WHERE session_id=?',(keep_id,source_id))
            if con.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='session_flags'").fetchone():
                favorite=con.execute('SELECT favorite FROM session_flags WHERE session_id=?',(source_id,)).fetchone()
                if favorite:
                    con.execute('INSERT OR REPLACE INTO session_flags(session_id,favorite) VALUES(?,?)',(keep_id,int(favorite[0])))
                con.execute('DELETE FROM session_flags WHERE session_id=?',(source_id,))
            if con.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='imported_setups'").fetchone():
                con.execute('DELETE FROM imported_setups WHERE session_id=?',(source_id,))
            con.execute('DELETE FROM sessions WHERE id=?',(source_id,))
        con.execute("UPDATE sessions SET ended_at=NULL,reason=NULL,sample_count=(SELECT COUNT(*) FROM samples WHERE session_id=? ) WHERE id=?",(keep_id,keep_id))
    for sid in [r[0] for r in con.execute('SELECT id FROM sessions')]:
        con.execute('UPDATE sessions SET sample_count=(SELECT COUNT(*) FROM samples WHERE session_id=? ) WHERE id=?',(sid,sid))
    con.commit()

def sql_sessions(db):
    if not db.exists(): return []
    with closing(connect(db)) as con:
        models=session_models(con)
        return [dict(r,model=models.get(r['id'])) for r in con.execute(f'''SELECT s.*,
               (SELECT MIN(lap_time) FROM lap_times t WHERE t.session_id=s.id AND valid=1 AND lap>0 AND lap_time>0 AND lap_time<3600) AS best_time,
               (SELECT COUNT(*) FROM lap_times t WHERE t.session_id=s.id AND valid=1 AND lap>0 AND lap_time>0 AND lap_time<3600) AS valid_count, COALESCE((SELECT favorite FROM session_flags f WHERE f.session_id=s.id),0) AS favorite, (SELECT COUNT(*) FROM samples x WHERE x.session_id=s.id) AS real_count,
               (SELECT MIN(lap) FROM samples x WHERE x.session_id=s.id) AS first_lap,
               (SELECT MAX(lap) FROM samples x WHERE x.session_id=s.id) AS last_lap,
               (SELECT MAX(speed_kmh) FROM samples x WHERE x.session_id=s.id) AS max_speed
               FROM sessions s WHERE s.ended_at IS NULL OR {VALID_LAP} ORDER BY s.started_at DESC, s.id DESC LIMIT 300''')]

def lap_times(db,sid):
    with closing(connect(db)) as con:
        try:
            rows=[dict(r) for r in con.execute('SELECT lap,lap_time,sector1,sector2,sector3,valid FROM lap_times WHERE session_id=? ORDER BY lap',(sid,))]
        except sqlite3.OperationalError: rows=[]
    # Recover historical counted crossings directly from the saved scoring data.
    # Never invent times for invalid laps or for skipped samples.
    known={r['lap']:r for r in rows}
    with closing(connect(db)) as con:
        prev=None
        for raw in con.execute('SELECT game_json FROM samples WHERE session_id=? ORDER BY id',(sid,)):
            try:sc=json.loads(raw[0] or '{}').get('scoring',{})
            except (ValueError,TypeError):continue
            count=sc.get('completed_laps')
            if not isinstance(count,int):continue
            if prev is not None and count>prev:
                for lap in range(prev+1,count+1):
                    if lap in known:continue
                    t=sc.get('last_lap_time') if lap==count else None
                    t=t if _finite(t) and 0<t<3600 else None
                    c1,c2=sc.get('last_sector1_cum'),sc.get('last_sector2_cum')
                    ok=t is not None and _finite(c1) and _finite(c2) and 0<c1<c2<t
                    known[lap]={'lap':lap,'lap_time':t,'sector1':c1 if ok else None,'sector2':c2-c1 if ok else None,'sector3':t-c2 if ok else None,'valid':int(t is not None),'recovered':True}
            prev=count
    rows=sorted(known.values(),key=lambda r:r['lap'])
    valid=[r for r in rows if r['valid'] and all(isinstance(r[k],(int,float)) and r[k]>0 for k in ('lap_time','sector1','sector2','sector3'))]
    ideal={k:min((r[k] for r in valid),default=None) for k in ('sector1','sector2','sector3')}
    ideal_time=sum(ideal.values()) if all(v is not None for v in ideal.values()) else None
    best=min((r['lap_time'] for r in rows if r['valid'] and _finite(r['lap_time']) and r['lap_time']>0),default=None)
    return {'rows':rows,'ideal':ideal,'ideal_time':ideal_time,'best_lap':best,'potential_gain':(best-ideal_time) if best is not None and ideal_time is not None else None}

def aggregate(db, sid):
    if not db.exists(): return None
    with closing(connect(db)) as con:
        s=con.execute('SELECT * FROM sessions WHERE id=?',(sid,)).fetchone()
        if s is None:return None
        laps=defaultdict(lambda: {'n':0,'speed_max':None,'speed_sum':0,'fuel_start':None,'fuel_end':None,'elapsed_start':None,'elapsed_end':None,'track_temp_sum':0,'track_temp_n':0,'track_temp_max':None,'ambient_temp_sum':0,'ambient_temp_n':0,'track_length_m':None,'energy_start':None,'energy_end':None,'downforce_sum':0,'downforce_n':0,'downforce_max':None,'g_min':None,'g_max':None,'wheels':{},'abs':0,'tc':0,'brake_input_sum':0,'throttle_sum':0})
        columns=('FL','FR','RL','RR')
        # Streaming cursor: no unbounded sample list in RAM.
        total=0
        for row in con.execute('SELECT lap,elapsed,speed_kmh,fuel_l,wheels_json,abs_active,tc_active,brake,throttle,game_json FROM samples WHERE session_id=? ORDER BY id',(sid,)):
            try: game=json.loads(row['game_json'] or '{}')
            except (ValueError, TypeError):game={}
            completed=(game.get('scoring') or {}).get('completed_laps')
            lap=completed+1 if isinstance(completed,int) and completed>=0 else int(row['lap'] or 0)
            if lap<0: continue
            a=laps[lap]; a['n']+=1; total+=1
            speed=row['speed_kmh']
            if speed is not None:
                a['speed_max']=max(a['speed_max'] or speed,speed);a['speed_sum']+=speed
            f=row['fuel_l']
            if f is not None:
                if a['fuel_start'] is None:a['fuel_start']=f
                a['fuel_end']=f
            et=row['elapsed']
            if et is not None:
                if a['elapsed_start'] is None:a['elapsed_start']=et
                a['elapsed_end']=et
            for key in ('water_temp_c','oil_temp_c','g_lateral','g_longitudinal','g_vertical','front_downforce_n','rear_downforce_n','tyre_load_n','front_ride_height_m','rear_ride_height_m'):
                v=game.get(key)
                if not _finite(v):continue
                if key.endswith('temp_c') and not 0<v<250:continue
                if key.startswith('g_') and abs(v)>20:continue
                if key.endswith('height_m'):v*=1000
                slot=a.setdefault('extra',{}).setdefault(key,{'sum':0,'n':0,'min':v,'max':v,'last':v})
                slot['sum']+=v;slot['n']+=1;slot['min']=min(slot['min'],v);slot['max']=max(slot['max'],v);slot['last']=v
            energy=game.get('virtual_energy')
            if isinstance(energy,(int,float)) and 0<=energy<=1:
                if a['energy_start'] is None:a['energy_start']=energy*100
                a['energy_end']=energy*100
            aero=game.get('downforce_n')
            if isinstance(aero,(int,float)) and 0<=aero<1000000:
                a['downforce_sum']+=aero;a['downforce_n']+=1
                a['downforce_max']=max(a['downforce_max'] or aero,aero)
            g=game.get('g_total')
            if isinstance(g,(int,float)) and 0<=g<20:
                a['g_min']=min(a['g_min'] if a['g_min'] is not None else g,g)
                a['g_max']=max(a['g_max'] if a['g_max'] is not None else g,g)
            amb=game.get('ambient_temp_c')
            if isinstance(amb,(int,float)) and -60<amb<100:
                a['ambient_temp_sum']+=amb;a['ambient_temp_n']+=1
            temp=game.get('track_temp_c')
            if isinstance(temp,(int,float)) and -50<temp<100:
                a['track_temp_sum']+=temp;a['track_temp_n']+=1
                a['track_temp_max']=max(a['track_temp_max'] if a['track_temp_max'] is not None else temp,temp)
            if isinstance(game.get('track_length_m'),(int,float)) and game['track_length_m']>0:a['track_length_m']=game['track_length_m']
            a['abs']+=row['abs_active'] or 0
            a['tc']+=row['tc_active'] or 0
            a['brake_input_sum']+=row['brake'] or 0
            a['throttle_sum']+=row['throttle'] or 0
            try: w=json.loads(row['wheels_json'] or '{}')
            except (ValueError, TypeError):w={}
            for wheel in columns:
                d=w.get(wheel) or {}
                stat=a['wheels'].setdefault(wheel,{})
                for key in ('carcass_c','brake_c','pressure_kpa','wear_fraction','optimal_c'):
                    val=d.get(key)
                    if isinstance(val,(float,int)) and math.isfinite(val) and ((-20 <= val <= 180) if key=='carcass_c' else (0 <= val <= 1500) if key=='brake_c' else (50 <= val <= 450) if key=='pressure_kpa' else (0 <= val <= 1) if key=='wear_fraction' else (0 <= val <= 180)):
                        slot=stat.setdefault(key,{'sum':0.0,'n':0,'max':None,'last':None})
                        slot['sum']+=val;slot['n']+=1;slot['max']=max(slot['max'] if slot['max'] is not None else val,val);slot['last']=val
        result=[]
        for lap,a in sorted(laps.items()):
            n=a['n'] or 1
            ww={wheel:{key:{'avg':round(st['sum']/st['n'],2),'max':round(st['max'],2),'last':round(st['last'],2)} for key,st in stats.items() if st['n']} for wheel,stats in a['wheels'].items()}
            result.append({'lap':lap,'samples':n,'max_speed':round(a['speed_max'],1) if a['speed_max'] is not None else None,
                'avg_speed':round(a['speed_sum']/n,1),'fuel_start':a['fuel_start'],'fuel_end':a['fuel_end'],'fuel_used':round(max(0,a['fuel_start']-a['fuel_end']),3) if a['fuel_start'] is not None and a['fuel_end'] is not None else None,'energy_start':a['energy_start'],'energy_end':a['energy_end'],'energy_used_pct':round(max(0,a['energy_start']-a['energy_end']),2) if a['energy_start'] is not None and a['energy_end'] is not None else None,'downforce_avg_n':round(a['downforce_sum']/a['downforce_n'],1) if a['downforce_n'] else None,'downforce_max_n':a['downforce_max'],'g_min':a['g_min'],'g_max':a['g_max'],
                'elapsed_start':a['elapsed_start'],'elapsed_end':a['elapsed_end'], 'track_temp_avg':round(a['track_temp_sum']/a['track_temp_n'],1) if a['track_temp_n'] else None, 'track_temp_max':a['track_temp_max'],'ambient_temp_avg':round(a['ambient_temp_sum']/a['ambient_temp_n'],1) if a['ambient_temp_n'] else None, 'track_length_m':a['track_length_m'],
                'abs_pct':round(100*a['abs']/n,1),'tc_pct':round(100*a['tc']/n,1),
                'brake_pct':round(100*a['brake_input_sum']/n,1),'throttle_pct':round(100*a['throttle_sum']/n,1), 'wheels':ww,'extra':{k:{'avg':round(v['sum']/v['n'],3),'min':round(v['min'],3),'max':round(v['max'],3),'last':round(v['last'],3)} for k,v in a.get('extra',{}).items()}})
        return {'session':dict(s),'total_samples':total,'laps':result,'lap_times':lap_times(db,sid),
                'note':'Setores oficiais disponíveis nas novas sessões gravadas com v0.3.'}

def setup_rows(db, sid):
    with closing(connect(db)) as con:
        return [dict(x) for x in con.execute('SELECT * FROM setup_changes WHERE session_id=? ORDER BY lap,id',(sid,))]

def _finite(value):
    return isinstance(value,(int,float)) and not isinstance(value,bool) and math.isfinite(value)

def track_lap(db, sid, lap):
    points=[]
    with closing(connect(db)) as con:
        cursor=con.execute('SELECT lap,elapsed,speed_kmh,throttle,brake,fuel_l,game_json,wheels_json FROM samples WHERE session_id=? AND lap IN (?,?) ORDER BY id',(sid,lap,lap-1))
        for row in cursor:
            try:game=json.loads(row['game_json'] or '{}');wheels=json.loads(row['wheels_json'] or '{}')
            except (ValueError,TypeError):continue
            pos=game.get('position_m') or {};x,z=pos.get('x'),pos.get('z')
            if not (_finite(x) and _finite(z)) or abs(x)>1e7 or abs(z)>1e7:continue
            sc=game.get('scoring') or {}
            completed=sc.get('completed_laps')
            if (completed+1 if isinstance(completed,int) and completed>=0 else row['lap'])!=lap:continue
            def avg(key):
                vals=[w.get(key) for w in wheels.values() if isinstance(w,dict)]
                vals=[v for v in vals if _finite(v)]
                return round(sum(vals)/len(vals),3) if vals else None
            susp=avg('suspension_deflection_m')
            points.append({'edge':sc.get('edge'),'lateral':sc.get('lateral'),'x':round(x,2),'z':round(z,2),'t':row['elapsed'],'speed':row['speed_kmh'],
                'brake':row['brake'],'throttle':row['throttle'],'lap_distance_m':sc.get('lap_distance_m'),
                'sector_live':sc.get('sector'),'camber_deg':avg('camber_live_deg'),
                'suspension_mm':round(susp*1000,2) if susp is not None else None,
                'fuel_l':row['fuel_l'],'virtual_energy':game.get('virtual_energy'),
                'track_temp_c':game.get('track_temp_c'),'ambient_temp_c':game.get('ambient_temp_c'),
                'rain_intensity':game.get('rain_intensity'),'track_wetness':game.get('track_wetness'),
                'track_grip_level':game.get('track_grip_level'),'cloud_coverage':game.get('cloud_coverage')})
    if len(points)>2400:
        step=math.ceil(len(points)/2400)
        points=points[::step]+([points[-1]] if (len(points)-1)%step else [])
    # Sector assignment follows the scoring sector if available (1, 2, 0->3).
    # If not available, segments are approximate thirds of sampled lap distance.
    valid_sectors=sum(1 for a in points if a.get('sector_live') in (0,1,2))
    source='scoring' if points and valid_sectors>=len(points)*.8 else 'aproximado'
    for i,point in enumerate(points):
        if source=='scoring':point['sector']=3 if point['sector_live']==0 else point['sector_live']
        else:point['sector']=min(3,1+int(i*3/max(1,len(points))))
    return {'lap':lap,'points':points,'sector_source':source,
       'samples_with_coordinates':len(points),'note':'Posição X/Z publicada pelo LMU; setores conforme scoring ou aproximação por trecho. Volta ideal teórica é união de setores de voltas reais.'}

def ideal_track(db,sid):
    lt=lap_times(db,sid)
    chosen={}
    valid=[r for r in lt['rows'] if r['valid'] and all(_finite(r.get(k)) and r[k]>0 for k in ('sector1','sector2','sector3'))]
    for sector in (1,2,3):
        key='sector'+str(sector)
        if valid:chosen[sector]=min(valid,key=lambda x:x[key])['lap']
    chunks=[];sector_laps={}
    for sector,lap in chosen.items():
        trace=track_lap(db,sid,lap)
        part=[dict(p) for p in trace['points'] if p['sector']==sector]
        if part:chunks.extend(part);sector_laps[sector]=lap
    return {'points':chunks,'sector_laps':sector_laps,'ideal_time':lt['ideal_time'],
        'note':'Volta ideal TEÓRICA: combina trechos gravados de voltas diferentes; não constitui uma volta física contínua.'}

HTML = HTML.replace('<!--HUD-->', (ROOT/'overlays.html').read_text(encoding='utf8'))

class Handler(BaseHTTPRequestHandler):
    def log_message(self, fmt,*args):pass
    def respond(self, code, content, content_type='application/json; charset=utf-8'):
        """The browser may disconnect while a large session is being processed.

        A disconnected client is NOT a database failure. Never attempt to send
        an HTTP 500 on a socket already closed by the browser or antivirus.
        """
        out=content.encode('utf-8') if isinstance(content,str) else content
        try:
            self.send_response(code)
            self.send_header('Content-Type',content_type)
            self.send_header('Cache-Control','no-store')
            self.send_header('Content-Length',str(len(out)))
            self.end_headers()
            self.wfile.write(out)
            return True
        except (BrokenPipeError, ConnectionAbortedError, ConnectionResetError, TimeoutError):
            # WinError 10053/10054 and broken pipes are routine when tabs reload
            # or a browser cancels an older session request.
            return False
    @diagnostics.timed
    def do_POST(self):
        path=urlparse(self.path).path
        try:
            if path=='/api/preferences':
                size=int(self.headers.get('Content-Length',0))
                if self.headers.get('X-Wolf')!='preferences' or not 0<size<=4096:
                    return self.respond(403,'{}')
                return self.respond(200,json.dumps(preferences.settings(self.server.db.parent,json.loads(self.rfile.read(size)))))
            if path=='/api/coach':
                import coach_store
                if (self.headers.get('X-Wolf')!='coach' or
                    self.headers.get('Host')!=f'127.0.0.1:{self.server.server_port}'):
                    return self.respond(403,'{}')
                try:
                    size=int(self.headers['Content-Length'])
                    if not 0<size<=128*1024*1024:
                        raise ValueError('Máximo de 128 MB')
                    body=self.rfile.read(size)
                    if self.headers.get('X-Import'):
                        from urllib.parse import unquote
                        data=json.loads(unquote(self.headers['X-Import']))
                        data['action']='import'
                        result=coach_store.api(self.server.db,data,body)
                    else:
                        result=coach_store.api(self.server.db,json.loads(body))
                    if isinstance(result,bytes):
                        return self.respond(200,result,'application/octet-stream')
                    return self.respond(200,json.dumps(result,allow_nan=False))
                except Exception as exc:
                    return self.respond(400,json.dumps(dict(error=str(exc)[:180] or 'Arquivo inválido')))
            size=int(self.headers.get('Content-Length','0'))
            if size>262144:return self.respond(413,'{"error":"Dados muito grandes"}')
            data=json.loads(self.rfile.read(size) or b'{}')
            if path=='/api/cg':
                if self.headers.get('X-Wolf')!='cg' or size>4096:
                    return self.respond(403,'{}')
                try:
                    profiles=preferences.cg_profiles(self.server.db.parent,data)
                except (KeyError,TypeError,ValueError):
                    return self.respond(400,'{}')
                return self.respond(200,json.dumps(profiles))
            if path=='/api/dynamics/mode':
                import dynamics
                if type(data.get('enabled')) is not bool or self.headers.get('Content-Type')!='application/json':
                    return self.respond(400,'{}')
                return self.respond(200,json.dumps({'enabled':dynamics.configure(self.server.db,data['enabled'])}))
            if path in ('/api/clear','/api/clear/preview'):
                if self.headers.get('X-Wolf')!='history':
                    return self.respond(403,'{}')
                mode=data.get('mode')
                if path.endswith('/preview'):
                    with closing(connect(self.server.db)) as con:
                        return self.respond(200,json.dumps(history_plan(con,mode)))
                if data.get('confirm')!='LIMPAR':return self.respond(400,'{"error":"Confirmação necessária"}')
                busy=getattr(self.server,'recording_active',None)
                if busy and busy():
                    return self.respond(409,json.dumps({'error':'Pare o gravador antes de limpar o banco.'}))
                if not isinstance(data.get('preview'),dict):
                    raise ValueError('Revise a limpeza antes de confirmar.')
                plan=clean_database(self.server.db,mode,data['preview'])
                return self.respond(200,json.dumps(plan))
            sid=int(data.get('id',0))
            if sid<=0:return self.respond(400,'{"error":"ID inválido"}')
            with sqlite3.connect(self.server.db,timeout=10) as con:
                if not con.execute('SELECT 1 FROM sessions WHERE id=?',(sid,)).fetchone():
                    return self.respond(404,'{"error":"Sessão não encontrada"}')
                if path=='/api/setup/import':
                    settings=parse_svm(str(data.get('raw','')))
                    ids=data.get('ids',[sid])
                    for target in ids:
                        target=int(target)
                        if not con.execute('SELECT 1 FROM sessions WHERE id=?',(target,)).fetchone(): raise ValueError('Sessão inexistente')
                        con.execute('INSERT INTO imported_setups(session_id,filename,settings_json) VALUES(?,?,?) ON CONFLICT(session_id) DO UPDATE SET filename=excluded.filename,settings_json=excluded.settings_json,imported_at=CURRENT_TIMESTAMP',(target,str(data.get('filename','setup.svm'))[:200],json.dumps(settings,ensure_ascii=False)))
                elif path=='/api/setup':
                    lap=int(data.get('lap',0)); part=str(data.get('part','')).strip()[:90]
                    unit=str(data.get('unit','')).strip()[:20]; note=str(data.get('note','')).strip()[:300]
                    new=float(data.get('new_value')); old=data.get('old_value')
                    old=float(old) if old not in ('',None) else None
                    if not part or not math.isfinite(new) or (old is not None and not math.isfinite(old)) or lap<0 or lap>99999:raise ValueError('Dados de regulagem inválidos')
                    # Infer the previous value only when registered for the same component.
                    if old is None:
                        prev=con.execute('SELECT new_value FROM setup_changes WHERE session_id=? AND part=? ORDER BY lap DESC,id DESC LIMIT 1',(sid,part)).fetchone()
                        old=prev[0] if prev else None
                    con.execute('INSERT INTO setup_changes(session_id,lap,part,old_value,new_value,unit,note) VALUES(?,?,?,?,?,?,?)',(sid,lap,part,old,new,unit,note))
                elif path=='/api/setup/delete':
                    change_id=int(data.get('change_id',0))
                    con.execute('DELETE FROM setup_changes WHERE id=? AND session_id=?',(change_id,sid))
                elif path=='/api/favorite':
                    favorite=1 if data.get('favorite') else 0
                    con.execute('INSERT INTO session_flags(session_id,favorite) VALUES(?,?) ON CONFLICT(session_id) DO UPDATE SET favorite=excluded.favorite',(sid,favorite))
                elif path=='/api/delete':
                    delete_session(con,sid)
                else:return self.respond(404,'{"error":"Rota não encontrada"}')
            return self.respond(200,'{"ok":true}')
        except (ValueError,TypeError,sqlite3.Error,json.JSONDecodeError) as e:
            return self.respond(400,json.dumps({'error':str(e)}))
    @diagnostics.timed
    def do_GET(self):
        path=urlparse(self.path).path
        try:
            if path=='/api/storage':
                return self.respond(200,json.dumps(storage_usage(self.server.db)))
            if path=='/api/cg':
                return self.respond(200,json.dumps(preferences.cg_profiles(self.server.db.parent)))
            if path=='/preferences.js':
                import overlays
                state=dict(prefs=preferences.settings(self.server.db.parent), icons=preferences.ICONS,
                           titles=overlays.TITLES, english=preferences.EN)
                return self.respond(200,'window.Wolf='+json.dumps(state)+';'+(ROOT/'preferences.js').read_text(encoding='utf8'),'application/javascript; charset=utf-8')
            if path=='/api/overlay-samples':
                q=parse_qs(urlparse(self.path).query)
                sid=int(q['id'][0])
                offset=max(0,int(q.get('offset',[0])[0]))
                with closing(connect(self.server.db)) as con:
                    rows=con.execute('SELECT rowid,lap,elapsed,payload FROM overlay_samples WHERE session_id=? AND rowid>? ORDER BY rowid LIMIT 500',(sid,offset))
                    return self.respond(200,json.dumps([dict(offset=i,lap=l,elapsed=t,**json.loads(p)) for i,l,t,p in rows]))
            if path in ('/','/index.html'):
                return self.respond(200,HTML,'text/html; charset=utf-8')
            if path=='/coach':
                return self.respond(200,(ROOT/'coach.html').read_bytes(),'text/html; charset=utf-8')
            if path=='/dynamics':
                return self.respond(200,(ROOT/'dynamics.html').read_bytes(),'text/html; charset=utf-8')
            if path=='/api/dynamics/mode':
                import dynamics
                return self.respond(200,json.dumps({'enabled':dynamics.enabled(self.server.db)}))
            if path=='/api/dynamics':
                import dynamics
                with closing(connect(self.server.db)) as con:
                    query=parse_qs(urlparse(self.path).query)
                    data={'rows':[],'disabled':True} if 'live' in query and not dynamics.enabled(self.server.db) else dynamics.query(con,query)
                return self.respond(200,json.dumps(data,separators=(',',':')))
            if path=='/api/sessions':
                return self.respond(200,json.dumps({'sessions':sql_sessions(self.server.db),'db_exists':self.server.db.exists()},ensure_ascii=False))
            if path=='/api/setup':
                q=parse_qs(urlparse(self.path).query)
                sid=int(q.get('id',['0'])[0]);return self.respond(200,json.dumps({'changes':setup_rows(self.server.db,sid)}))
            if path=='/api/setup/import':
                sid=int(parse_qs(urlparse(self.path).query).get('id',['0'])[0])
                with closing(connect(self.server.db)) as con:
                    row=con.execute('SELECT * FROM imported_setups WHERE session_id=?',(sid,)).fetchone()
                return self.respond(200,json.dumps(dict(row) if row else {},ensure_ascii=False))
            if path=='/api/setup/snapshots':
                q=parse_qs(urlparse(self.path).query);sid=int(q.get('id',['0'])[0]);
                with closing(connect(self.server.db)) as con:
                    rows=[dict(x) for x in con.execute('SELECT lap,captured_at,endpoint,settings_json FROM setup_snapshots WHERE session_id=? ORDER BY id DESC LIMIT 40',(sid,))]
                return self.respond(200,json.dumps({'snapshots':[dict(r,settings=json.loads(r.pop('settings_json'))) for r in rows]},ensure_ascii=False))
            if path=='/api/track/ideal':
                q=parse_qs(urlparse(self.path).query);sid=int(q.get('id',['0'])[0]);return self.respond(200,json.dumps(ideal_track(self.server.db,sid)))
            if path=='/api/track':
                q=parse_qs(urlparse(self.path).query)
                sid=int(q.get('id',['0'])[0]);lap=int(q.get('lap',['0'])[0]);
                if sid<=0 or lap<0:return self.respond(400,'{"error":"Parâmetros inválidos"}')
                return self.respond(200,json.dumps(track_lap(self.server.db,sid,lap)))
            if path=='/api/detail':
                raw=parse_qs(urlparse(self.path).query).get('id',[''])[0]
                try: sid=int(raw)
                except ValueError:return self.respond(400,json.dumps({'error':'ID inválido'}))
                data=aggregate(self.server.db,sid)
                return self.respond(200 if data else 404,json.dumps(data or {'error':'Sessão não encontrada'},ensure_ascii=False))
            return self.respond(404,json.dumps({'error':'Rota não encontrada'}))
        except sqlite3.Error as e:
            logging.exception('Falha real ao consultar SQLite em %s',path)
            return self.respond(500,json.dumps({'error':'Falha ao ler SQLite: '+str(e)},ensure_ascii=False))
        except Exception as e:
            logging.exception('Falha inesperada ao atender %s',path)
            return self.respond(500,json.dumps({'error':'Falha interna no dashboard; confira o terminal.'},ensure_ascii=False))

def main():
    ap=argparse.ArgumentParser();ap.add_argument('--db',type=Path,default=DEFAULT_DB);ap.add_argument('--port',type=int,default=8765);ap.add_argument('--no-browser',action='store_true',help='Não abre navegador automaticamente')
    args=ap.parse_args();diagnostics.start(args.db, "dashboard");ensure_db(args.db);server=ThreadingHTTPServer(('127.0.0.1',args.port),Handler);server.db=args.db.resolve()
    url=f'http://127.0.0.1:{args.port}'
    print(f'Wolf Telemetry Dashboard Etapa A | Banco: {server.db}\nAbra: {url}\nCtrl+C encerra o painel')
    try:
        if not args.no_browser:webbrowser.open(url)
        server.serve_forever()
    except KeyboardInterrupt:pass
    finally:server.server_close()
if __name__=='__main__':main()
