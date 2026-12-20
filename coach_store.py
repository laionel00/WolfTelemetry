"""Local library. Recording data is never edited when removing a reference."""
import dynamics
import csv
import io
import json
import sqlite3
import uuid
from contextlib import closing
from pathlib import Path
from coach import Lap, LIMITS, point, options, compatible, report

SCHEMA="""
CREATE TABLE IF NOT EXISTS coach_library(
 id TEXT PRIMARY KEY, title TEXT, favorite INTEGER DEFAULT 0, hidden INTEGER DEFAULT 0,
 payload TEXT, pressure TEXT);
CREATE TABLE IF NOT EXISTS coach_pref(id INTEGER PRIMARY KEY, value TEXT);
"""
MODES=('ideal','personal','session','last','history','manual','import')


def identity(s):
    g=s['game']
    sc=g['scoring']
    return {'track':s['track'],'length':g.get('track_length_m'),'car':sc.get('model') or s['car'],
            'entry':s['car'],'class':sc.get('vehicle_class'),'driver':sc.get('driver')}


def prefs(c):
    row=c.execute('SELECT value FROM coach_pref WHERE id=1').fetchone()
    p=json.loads(row[0]) if row else dict(mode='personal',id='',cross=False)
    p['opt']=options(p.get('opt',{}))
    return p


def catalog(c):
    rows=[]
    sql="""SELECT l.session_id,l.lap,l.lap_time,s.track,s.car,l.captured_at
           FROM lap_times l JOIN sessions s ON s.id=l.session_id
           WHERE l.valid=1 AND l.lap_time>0 AND s.source='LMU' ORDER BY l.id DESC"""
    info={r['id']:dict(r) for r in c.execute('SELECT * FROM coach_library')}
    for sid,n,t,track,car,date in c.execute(sql):
        k=f'{sid}.{n}'
        item=info.get(k,{})
        if not item.get('hidden'):
            rows.append(dict(id=k,title=item.get('title') or f'S{sid} · V{n}',favorite=item.get('favorite',0),
                             track=track,car=car,duration=t,date=date,pressure=item.get('pressure')))
    for k,r in info.items():
        if r['payload'] and not r['hidden']:
            meta=json.loads(r['payload'])['meta']
            rows.append(dict(id=k,title=r['title'],favorite=r['favorite'],pressure=r['pressure'],
                             **{a:meta.get(a) for a in ('track','car','duration','date')}))
    return rows


def resolve_model(c,meta):
    """Recover old vehicle names only from unambiguous matches for the exact entry."""
    if meta['car']!=meta['entry'] or not meta['entry']:
        return
    models=c.execute("""
        SELECT DISTINCT json_extract(a.game_json,'$.scoring.model') AS model
        FROM sessions s JOIN samples a ON a.id=(
            SELECT id FROM samples WHERE session_id=s.id ORDER BY id DESC LIMIT 1
        )
        WHERE s.source='LMU' AND s.car=? AND model IS NOT NULL
        AND model<>'' AND model<>s.car LIMIT 2""",(meta['entry'],)).fetchall()
    if len(models)==1:
        meta.update(car=models[0][0],model_from_history=True)


def load(c,k):
    item=c.execute('SELECT * FROM coach_library WHERE id=?',(k,)).fetchone()
    if item and item['hidden']:
        raise ValueError('Referência excluída')
    if item and item['payload']:
        data=json.loads(item['payload'])
        return Lap(dict(data['meta'],pressure=item['pressure'] or data['meta'].get('pressure')),data['rows'])
    sid,n=map(int,k.split('.'))
    row=c.execute("""SELECT l.lap_time,s.track,s.car,l.captured_at FROM lap_times l JOIN sessions s
        ON s.id=l.session_id WHERE l.valid AND l.session_id=? AND l.lap=? AND s.source='LMU'""",(sid,n)).fetchone()
    if not row:
        raise ValueError('Volta sem tempo válido')
    duration,track,car,date=row
    # A merged session can contain several runs with the same lap number.
    runs=c.execute('''WITH stream AS (
        SELECT id,lap,lag(lap) OVER (ORDER BY id) AS prior FROM samples WHERE session_id=?
    ) SELECT id FROM stream WHERE lap=? AND prior IS NOT ? ORDER BY id DESC''',(sid,n,n)).fetchall()
    if not runs:
        raise ValueError('Sem amostras')
    error=None
    for start, in runs:
        try:
            return load_run(c,sid,n,start,track,car,duration,date,item,len(runs)>1)
        except ValueError as exc:
            error=error or exc
    raise error


def load_run(c,sid,n,start,track,car,duration,date,item,repeated):
    rows=[]
    for r in c.execute('SELECT * FROM samples WHERE session_id=? AND id>=? ORDER BY id',(sid,start)):
        if r['lap']!=n:
            break
        s=dict(r)
        s.update(track=track,car=car,game=json.loads(r['game_json']),wheels=json.loads(r['wheels_json']))
        g=s['game']
        sc=g['scoring']
        if sc.get('in_pits') or sc.get('in_garage'):
            raise ValueError('Passagem pelos boxes ou garagem')
        p=point(s)
        if p['d'] is None or p['d']<0:
            if rows or p['d'] is None or p['d']<-20:
                raise ValueError('Distância inválida')
            continue
        if not rows:
            setup=c.execute('SELECT settings_json FROM setup_snapshots WHERE session_id=? AND lap<=? ORDER BY id DESC LIMIT 1',(sid,n)).fetchone()
            meta=dict(identity(s),duration=duration,date=date,fuel=s['fuel_l'],track_temp=g.get('track_temp_c'),
                      rain=g.get('rain_intensity'),compound=sc.get('compounds'),abs=sc.get('abs_map'),
                      tc=sc.get('tc_map'),setup=json.loads(setup[0]) if setup else None,
                      pressure=item['pressure'] if item else None,version=sc.get('version'))
            if meta['setup'] is None and c.execute("SELECT 1 FROM sqlite_master WHERE name='imported_setups'").fetchone():
                imported=c.execute('SELECT settings_json FROM imported_setups WHERE session_id=?',(sid,)).fetchone()
                if imported:
                    meta['setup']=json.loads(imported[0])
            zero=s['elapsed']-p['t'] if p['t'] is not None else s['elapsed']-p['d']/max(p['v']/3.6,1)
        if p['t'] is None:
            p['t']=s['elapsed']-zero
        rows.append(p)
    if not rows:
        raise ValueError('Sem amostras')
    if sc.get('count_lap_flag')!=2:
        raise ValueError('Volta sem confirmação de validade na chegada')
    resolve_model(c,meta)
    basic=Lap(meta,rows,recorded=True)
    # Dense packets lack a run identifier. Never mix separate runs.
    if repeated:
        return basic
    if not c.execute('SELECT 1 FROM dynamics WHERE session_id=? AND lap=? LIMIT 1',(sid,n)).fetchone():
        return basic
    frames=dynamics.query(c,dict(id=[sid],lap=[n]))['rows']
    if len(frames)<=len(rows):
        return basic
    dense=[]
    for f in frames:
        a=dict(zip(dynamics.KEYS,f))
        if a.get('pit'):
            raise ValueError('Passagem pelos boxes')
        if a['d'] is None or a['d']<0 or a['t']<zero:
            continue
        dense.append(dict(d=a['d'],t=a['t']-zero,v=a['v'],gas=a['gas']/100,brake=a['brake']/100,
            gear=a['gear'],abs=a['abs'],tc=a.get('tc'),angle=a['steer'],long=a['gy'],lat=a['gx'],
            yaw=a['yaw'],map=a.get('abs_map',meta['abs']),lock=a.get('lock')))
    # Scoring updates in steps. Reconstruct distance only between adjacent anchors.
    start=0
    for i,b in enumerate(dense):
        a=dense[start]
        if a['d']==b['d']:
            continue
        dt=b['t']-a['t']
        if not 0<dt<=.65 or b['d']<a['d'] or b['d']-a['d']>dt*160+12:
            return basic
        for x in dense[start+1:i]:
            x['d']=a['d']+(b['d']-a['d'])*(x['t']-a['t'])/dt
        start=i
    try:
        high=Lap(dict(meta,scoring_step=basic.step,interpolated=True),dense)
        high.step=basic.step
        return high
    except ValueError:
        return basic


def ideal(c,key,target=None,cross=False):
    """Build a theoretical lap from measured sectors of a single local session."""
    if not key or key.startswith('I'):
        raise ValueError('Escolha uma volta local da sessão desejada.')
    sid=int(key.split('.')[0])
    times=c.execute("""SELECT lap,sector1,sector2,sector3 FROM lap_times
        WHERE session_id=? AND valid=1 AND sector1>0 AND sector2>0 AND sector3>0
        AND abs(lap_time-sector1-sector2-sector3)<0.05
        AND NOT EXISTS (SELECT 1 FROM coach_library WHERE id=?||'.'||lap AND hidden=1)
        ORDER BY lap""",(sid,sid)).fetchall()
    sources={}
    parts=[]
    for i in range(3):
        for row in sorted(times,key=lambda r:r[i+1]):
            n=row[0]
            if n not in sources:
                try:
                    sources[n]=load(c,f'{sid}.{n}')
                except (ValueError,TypeError,KeyError,IndexError):
                    sources[n]=None
            lap=sources[n]
            if lap and 'brake' not in lap.missing and (not parts or compatible(parts[0][0].meta,lap.meta)):
                parts.append((lap,n,sum(row[1:i+1]),row[i+1]))
                break
        else:
            raise ValueError('Sem três setores válidos com telemetria')
    first=parts[0][0]
    if target and not compatible(target,first.meta,cross):
        raise ValueError('Carro ou traçado incompatível')
    # Locate both splits by their official times. Use a common distance at each seam.
    def distance(lap,t):
        for a,b in zip(lap.rows,lap.rows[1:]):
            if a['t']<=t<b['t']:
                return a['d']+(b['d']-a['d'])*(t-a['t'])/(b['t']-a['t'])
        raise ValueError('Parcial fora da telemetria')
    edges=[0]
    for left,right in zip(parts,parts[1:]):
        a=distance(left[0],left[2]+left[3])
        b=distance(right[0],right[2])
        if abs(a-b)>35:
            raise ValueError('Setores desalinhados na pista')
        edges.append((a+b)/2)
    edges.append(first.length)
    rows=[]
    total=0
    for i,(lap,n,_,duration) in enumerate(parts):
        lo,hi=edges[i:i+2]
        begin=lap.at(lo)['t']
        span=lap.at(hi)['t']-begin
        if span<=0:
            raise ValueError('Setores inconsistentes')
        rows.append(dict(lap.at(lo),t=total))
        for p in lap.rows:
            if lo<p['d']<hi:
                rows.append(dict(p,t=total+(p['t']-begin)*duration/span))
        total+=duration
    rows.append(dict(parts[-1][0].at(first.length),t=total))
    meta=dict(first.meta,duration=total,ideal=True,session=sid,
              sectors=[n for _,n,_,_ in parts],setup=None,pressure=None,abs=None,tc=None)
    result=Lap(meta,rows)
    result.step=max(p[0].step for p in parts)
    return result


def select(c,p,target=None,exclude=None):
    if p['mode']=='ideal':
        lap=ideal(c,p['id'],target,p['cross'])
        return 'ideal.'+str(lap.meta['session'])+'.'+'.'.join(map(str,lap.meta['sectors'])),lap
    if p['mode'] in ('manual','import'):
        lap=load(c,p['id'])
        if target and not compatible(target,lap.meta,p['cross']):
            if target['track']!=lap.meta['track'] or abs(target['length']-lap.length)>.5 or target.get('layout',target['track'])!=lap.meta.get('layout',lap.meta['track']):
                raise ValueError('Pista ou traçado diferente')
            if p['cross'] and not (target.get('class') and lap.meta.get('class')):
                raise ValueError('Modelo diferente e classe ausente')
            raise ValueError('Carro ou classe incompatível')
        return p['id'],lap
    entries=[r for r in catalog(c) if r['id']!=exclude and not r['id'].startswith('I')]
    if p['mode']=='session':
        active=c.execute("SELECT id FROM sessions WHERE source='LMU' ORDER BY id DESC LIMIT 1").fetchone()
        entries=[r for r in entries if active and r['id'].startswith(str(active[0])+'.')]
    if p['mode']!='last':
        entries.sort(key=lambda r:r['duration'])
    for row in entries:
        if target and row['track']!=target['track']:
            continue
        try:
            lap=load(c,row['id'])
        except (ValueError,TypeError,KeyError,IndexError):
            continue
        if target:
            if not compatible(target,lap.meta):
                continue
            if p['mode']=='personal' and target.get('driver') and target['driver']!=lap.meta.get('driver'):
                continue
        return row['id'],lap
    raise ValueError('Sem volta válida compatível')


def encode(lap,fmt):
    if fmt=='json':
        return json.dumps(dict(meta=lap.meta,rows=lap.rows),allow_nan=False).encode()
    if fmt=='csv':
        f=io.StringIO()
        w=csv.DictWriter(f,fieldnames=['meta',*LIMITS])
        w.writeheader()
        for i,r in enumerate(lap.rows):
            w.writerow(dict(r,meta=json.dumps(lap.meta) if not i else ''))
        return f.getvalue().encode()
    if fmt=='duckdb':
        import coach_duck
        return coach_duck.export_lap(lap)
    raise ValueError('Formato não suportado')


def decode(raw,fmt,meta):
    if fmt=='duckdb':
        import coach_duck
        return coach_duck.read(raw,meta)
    text=raw.decode('utf-8-sig')
    if fmt=='json':
        obj=json.loads(text,parse_constant=lambda _:None)
        return Lap(obj['meta'],obj['rows'])
    if fmt=='csv':
        csv.field_size_limit(1024*1024)
        rows=list(csv.DictReader(io.StringIO(text)))
        if not rows or not set(rows[0])<=set(LIMITS)|{'meta'}:
            raise ValueError('Use o cabeçalho CSV exportado pelo Wolf')
        return Lap(json.loads(rows[0]['meta']),[{k:float(r[k]) if r.get(k) else None for k in LIMITS} for r in rows])
    raise ValueError('Use CSV, JSON ou DuckDB. MoTeC .ld indisponível.')


def api(db,data,raw=None):
    with closing(sqlite3.connect(db,timeout=4)) as c,c:
        c.row_factory=sqlite3.Row
        action=data['action']
        k=data.get('id','')
        p=prefs(c)
        if action=='list':
            return dict(rows=catalog(c),pref=p)
        if action=='import':
            lap=decode(raw,data['format'],data.get('meta',{}))
            if not all(isinstance(lap.meta.get(k),(str,type(None))) for k in ('driver','class','date','layout','entry')):
                raise ValueError('Metadados inválidos')
            k='I'+uuid.uuid4().hex
            c.execute('INSERT INTO coach_library(id,title,payload) VALUES(?,?,?)',
                      (k,str(data['name'])[:100],encode(lap,'json').decode()))
            return dict(id=k,missing=lap.missing)
        if action=='edit':
            if not any(r['id']==k for r in catalog(c)):
                raise ValueError('Volta não encontrada')
            if data.get('remove') and k.startswith('I'):
                c.execute('DELETE FROM coach_library WHERE id=?',(k,))
            else:
                c.execute('INSERT OR IGNORE INTO coach_library(id) VALUES(?)',(k,))
                c.execute('UPDATE coach_library SET title=?,favorite=?,hidden=?,pressure=? WHERE id=?',
                          (str(data.get('title',''))[:80],int(bool(data.get('favorite'))),int(bool(data.get('remove'))),
                           str(data.get('pressure') or '')[:40],k))
            if data.get('remove') and p['id']==k:
                p.update(mode='personal',id='',cross=False)
                c.execute('INSERT OR REPLACE INTO coach_pref VALUES(1,?)',(json.dumps(p),))
            return {}
        if action=='save':
            if data['mode'] not in MODES:
                raise ValueError('Modo inválido')
            if data['mode']=='ideal':
                ideal(c,k)
            if data['mode'] in ('manual','import'):
                load(c,k)
                if data['mode']=='import' and not k.startswith('I'):
                    raise ValueError('Escolha uma volta importada')
            p=dict(mode=data['mode'],id=k,cross=bool(data.get('cross')),opt=options(data['opt']))
            c.execute('INSERT OR REPLACE INTO coach_pref VALUES(1,?)',(json.dumps(p),))
            return p
        lap=load(c,k)
        if action=='export':
            return encode(lap,data['format'])
        if action=='detail':
            return dict(meta=lap.meta,missing=lap.missing,step=lap.step)
        if action=='report':
            key,ref=select(c,p,lap.meta)
            if key==k and p['mode'] not in ('manual','import'):
                try:
                    key,ref=select(c,p,lap.meta,exclude=k)
                except ValueError:
                    pass
            result=report(lap,ref,p['opt'],p['cross'])
            def traces(l):
                return [[r['d'],r['brake'],r['v'],r['abs']] for r in l.rows]
            return dict(result,reference=key,meta=lap.meta,other=ref.meta,actual=traces(lap),baseline=traces(ref))
        raise ValueError('Operação inválida')

