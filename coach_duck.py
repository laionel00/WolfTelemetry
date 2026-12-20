"""One completed lap per transfer. Native channel clocks are independent."""
import json
import tempfile
from pathlib import Path
from coach import Lap

CHANNELS={'Lap Dist':('d','m'),'Ground Speed':('v','m/s'),
          'Brake Pos Unfiltered':('brake','%'),'Throttle Pos Unfiltered':('gas','%'),
          'G Force Lat':('lat','g'),'G Force Long':('long','g')}


def export_lap(lap):
    import duckdb
    with tempfile.TemporaryDirectory() as folder:
        path=Path(folder)/'lap.duckdb'
        with duckdb.connect(str(path)) as c:
            c.execute('CREATE TABLE wolf_lap(meta VARCHAR, samples VARCHAR)')
            c.execute('INSERT INTO wolf_lap VALUES (?,?)',[json.dumps(lap.meta),json.dumps(lap.rows)])
            c.execute('CREATE TABLE "channelsList"(channelName VARCHAR,frequency INTEGER,unit VARCHAR)')
            c.execute('CREATE TABLE "Lap Time"(ts DOUBLE,value DOUBLE)')
            c.execute('INSERT INTO "Lap Time" VALUES (?,?)',[lap.duration]*2)
            c.execute('CREATE TABLE "Lap"(ts DOUBLE,value INTEGER)')
            c.execute('INSERT INTO "Lap" VALUES (0,1),(?,2)',[lap.duration])
            c.execute('CREATE TABLE "Gear"(ts DOUBLE,value INTEGER)')
            samples=[]
            j=1
            for i in range(int(lap.duration*50)):
                t=i/50
                while j<len(lap.rows)-1 and lap.rows[j]['t']<=t:
                    j+=1
                a,b=lap.rows[j-1:j+1]
                dist=a['d']+(b['d']-a['d'])*(t-a['t'])/(b['t']-a['t'])
                samples.append(dict(lap.at(dist),t=t))
            gear=[(p['t'],p['gear']) for i,p in enumerate(samples) if not i or samples[i-1]['gear']!=p['gear']]
            if gear and gear[0][1] is not None:
                c.executemany('INSERT INTO "Gear" VALUES (?,?)',gear)
            for name,(key,unit) in {**CHANNELS,'GPS Time':('t','s')}.items():
                if key in lap.missing:
                    continue
                scale=100 if unit=='%' else 1/3.6 if key=='v' else 1
                values=[None if p[key] is None else p[key]*scale for p in samples]
                c.execute('INSERT INTO "channelsList" VALUES (?,50,?)',[name,unit])
                c.execute(f'CREATE TABLE "{name}" AS SELECT unnest(?::DOUBLE[]) AS value',[values])
        return path.read_bytes()


def read(raw,meta):
    import duckdb
    with tempfile.TemporaryDirectory() as folder:
        path=Path(folder)/'input.duckdb'
        path.write_bytes(raw)
        cfg={'enable_external_access':'false','allow_unsigned_extensions':'false',
             'autoinstall_known_extensions':'false','autoload_known_extensions':'false',
             'threads':'1','memory_limit':'256MB'}
        with duckdb.connect(str(path),read_only=True,config=cfg) as c:
            tables={r[0] for r in c.execute("SELECT table_name FROM information_schema.tables WHERE table_type='BASE TABLE' AND table_schema='main'").fetchall()}
            if 'wolf_lap' in tables:
                m,r=c.execute('SELECT meta,samples FROM wolf_lap LIMIT 1').fetchone()
                return Lap(json.loads(m),json.loads(r))
            if not {'Lap Dist','GPS Time','Ground Speed','Lap Time','channelsList'}<=tables:
                raise ValueError('Estrutura DuckDB do LMU não reconhecida')
            if not meta.get('car') or not meta.get('track') or not meta.get('length'):
                raise ValueError('Preencha carro, pista com layout e comprimento publicados pelo LMU')
            laps=c.execute('SELECT ts,value FROM "Lap Time" WHERE value BETWEEN 5 AND 3600 ORDER BY ts LIMIT 1000').fetchall()
            index=int(meta.pop('index',1))-1
            if not 0<=index<len(laps):
                raise ValueError(f'Escolha uma das {len(laps)} voltas completas')
            end,duration=laps[index]
            start=end-duration
            t0=c.execute('SELECT value FROM "GPS Time" ORDER BY rowid LIMIT 1').fetchone()[0]
            cfg={name:(float(hz),str(unit).lower().strip()) for name,hz,unit in c.execute(
                'SELECT channelName,frequency,unit FROM "channelsList" LIMIT 1000').fetchall() if hz}
            samples=[]
            for name,(key,_) in CHANNELS.items():
                if name not in tables and ' Unfiltered' in name:
                    name=name.replace(' Unfiltered','')
                if name not in tables or name not in cfg:
                    continue
                hz,unit=cfg[name]
                if not 0<hz<=1000:
                    raise ValueError('Frequência inválida')
                factor={'v':{'km/h':1,'kph':1,'m/s':3.6},'d':{'m':1,'km':1000},
                        'brake':{'%':.01,'ratio':1},'gas':{'%':.01,'ratio':1}}.get(key,{'g':1}).get(unit)
                if factor is None:
                    raise ValueError('Unidade desconhecida · '+name+' '+unit)
                data=c.execute(f'SELECT rowid,value FROM "{name}" WHERE rowid BETWEEN ? AND ? ORDER BY rowid LIMIT 500000',
                    [int((start-t0)*hz)-1,int((end-t0)*hz)+1]).fetchall()
                if key=='d':
                    samples=[dict(t=t0+i/hz-start,d=x*factor) for i,x in data if x is not None and start<=t0+i/hz<end and x>=0]
                else:
                    values=dict(data)
                    for p in samples:
                        x=values.get(round((start+p['t']-t0)*hz))
                        if x is not None:
                            p[key]=x*factor
            if 'Gear' in tables:
                gears=iter(c.execute('SELECT ts,value FROM "Gear" WHERE ts<=? ORDER BY ts LIMIT 100000',[end]).fetchall())
                gear=None
                change=next(gears,None)
                for p in samples:
                    while change and change[0]<=start+p['t']:
                        gear=change[1]
                        change=next(gears,None)
                    p['gear']=gear
            return Lap(dict(meta,duration=duration),samples)

