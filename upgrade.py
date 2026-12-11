from pathlib import Path
p=Path(__file__).parent
wolf=p/'wolf.py';s=wolf.read_text()
s=s.replace("'ambient_temp_c':n(scoring.mAmbientTemp),'game_phase'", "'ambient_temp_c':n(scoring.mAmbientTemp),'rain_intensity':n(scoring.mRaining),'track_wetness':n(scoring.mAvgPathWetness),'track_grip_level':int(scoring.mTrackGripLevel),'cloud_coverage':int(scoring.mCloudCoverage),'fixed_setup':bool(scoring.mIsFixedSetup),'game_phase'")
s=s.replace("'in_pits':bool(score.mInPits),'position'", "'in_pits':bool(score.mInPits),'position'")
s=s.replace("'brake_bias_front':.52,'wheels'", "'brake_bias_front':.52,'wheels'")
s=s.replace("'track_temp_c':28,'ambient_temp_c':23,'game_phase':5", "'track_temp_c':28,'ambient_temp_c':23,'rain_intensity':.05,'track_wetness':.08,'track_grip_level':3,'cloud_coverage':2,'virtual_energy':max(0,1-t*.0009),'scoring':{'lap_distance_m':(t%18)/18*4500,'sector':1 if (t%18)<6 else 2 if (t%18)<12 else 0},'game_phase':5")
# automatic capture dynamic brake bias (not wing/camber static)
s=s.replace(" self.session_id=None;self.prev=None;self.pending=0;self.last_completed=None", " self.session_id=None;self.prev=None;self.pending=0;self.last_completed=None;self.last_bias=None")
s=s.replace("   self.session_id=None;self.prev=None;self.pending=0;self.last_completed=None", "   self.session_id=None;self.prev=None;self.pending=0;self.last_completed=None;self.last_bias=None")
s=s.replace("   self.session_id=c.lastrowid;self.last_completed=None;print", "   self.session_id=c.lastrowid;self.last_completed=None;self.last_bias=None;print")
s=s.replace("  self.conn.execute('UPDATE sessions SET sample_count=sample_count+1 WHERE id=?'", "  bias=s.get('brake_bias_front')\n  if bias is not None and 0<=bias<=1:\n   if self.last_bias is None:self.last_bias=bias\n   elif abs(bias-self.last_bias)>=0.002:\n    self.conn.execute('''INSERT INTO setup_changes(session_id,lap,part,old_value,new_value,unit,note,source) VALUES(?,?,?,?,?,?,?,?)''',(self.session_id,max(0,int(s.get('lap') or 0)),'Balanço de freio',round(self.last_bias*100,2),round(bias*100,2),'% dianteiro','Leitura automática de brake bias publicada pela telemetria','telemetria'))\n    self.last_bias=bias\n  self.conn.execute('UPDATE sessions SET sample_count=sample_count+1 WHERE id=?'")
s=s.replace("  self.conn.executescript(SCHEMA)", "  self.conn.executescript(SCHEMA)\n  self.conn.execute('''CREATE TABLE IF NOT EXISTS setup_changes(id INTEGER PRIMARY KEY,session_id INTEGER NOT NULL,lap INTEGER NOT NULL,part TEXT NOT NULL,old_value REAL,new_value REAL NOT NULL,unit TEXT DEFAULT '',note TEXT DEFAULT '',registered_at TEXT DEFAULT (datetime('now')),source TEXT DEFAULT 'manual')''')\n  if 'source' not in [r[1] for r in self.conn.execute('PRAGMA table_info(setup_changes)')]:self.conn.execute(\"ALTER TABLE setup_changes ADD COLUMN source TEXT NOT NULL DEFAULT 'manual'\")")
wolf.write_text(s)
# backend track details and ideal endpoint
q=p/'dashboard.py';t=q.read_text();t=t.replace("        c.execute('CREATE INDEX IF NOT EXISTS ix_setup_session_lap ON setup_changes(session_id,lap)')", "        c.execute('CREATE INDEX IF NOT EXISTS ix_setup_session_lap ON setup_changes(session_id,lap)')\n        if 'source' not in [r[1] for r in c.execute('PRAGMA table_info(setup_changes)')]:c.execute(\"ALTER TABLE setup_changes ADD COLUMN source TEXT NOT NULL DEFAULT 'manual'\")")
a=t.index('def track_lap(');b=t.index('\nclass Handler(',a)
t=t[:a]+'''def _finite(value):
    return isinstance(value,(int,float)) and not isinstance(value,bool) and math.isfinite(value)

def track_lap(db, sid, lap):
    points=[]
    with connect(db) as con:
        cursor=con.execute('SELECT elapsed,speed_kmh,throttle,brake,fuel_l,game_json,wheels_json FROM samples WHERE session_id=? AND lap=? ORDER BY id',(sid,lap))
        for row in cursor:
            try:game=json.loads(row['game_json'] or '{}');wheels=json.loads(row['wheels_json'] or '{}')
            except (ValueError,TypeError):continue
            pos=game.get('position_m') or {};x,z=pos.get('x'),pos.get('z')
            if not (_finite(x) and _finite(z)) or abs(x)>1e7 or abs(z)>1e7:continue
            sc=game.get('scoring') or {}
            def avg(key):
                vals=[w.get(key) for w in wheels.values() if isinstance(w,dict)]
                vals=[v for v in vals if _finite(v)]
                return round(sum(vals)/len(vals),3) if vals else None
            susp=avg('suspension_deflection_m')
            points.append({'x':round(x,2),'z':round(z,2),'t':row['elapsed'],'speed':row['speed_kmh'],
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
''' + t[b:]
t=t.replace("            if path=='/api/track':", "            if path=='/api/track/ideal':\n                q=parse_qs(urlparse(self.path).query);sid=int(q.get('id',['0'])[0]);return self.respond(200,json.dumps(ideal_track(self.server.db,sid)))\n            if path=='/api/track':")
q.write_text(t)
print('backend updated')
