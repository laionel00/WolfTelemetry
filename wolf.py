"""Wolf Telemetry v0.1.1 — recorder local do LMU. Python 3.10+ (Windows)."""
from __future__ import annotations
import argparse, ctypes, json, math, mmap, os, sqlite3, subprocess, sys, time
from datetime import datetime, timezone
from pathlib import Path
from lmu_rest import SetupRestReader, persist_snapshot

HERE=Path(__file__).resolve().parent
DB=HERE/'data'/'wolf_telemetry.db'
WHEELS=('FL','FR','RL','RR')

SCHEMA='''
PRAGMA journal_mode=WAL;
CREATE TABLE IF NOT EXISTS sessions (
 id INTEGER PRIMARY KEY, started_at TEXT NOT NULL, ended_at TEXT, track TEXT,
 car TEXT, source TEXT NOT NULL, reason TEXT, sample_count INTEGER NOT NULL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS samples (
 id INTEGER PRIMARY KEY, session_id INTEGER NOT NULL REFERENCES sessions(id),
 recorded_at TEXT NOT NULL, elapsed REAL, lap INTEGER, speed_kmh REAL,
 throttle REAL, brake REAL, steering REAL, gear INTEGER, fuel_l REAL,
 abs_active INTEGER, tc_active INTEGER, brake_bias_front REAL,
 wheels_json TEXT NOT NULL, game_json TEXT
);
CREATE INDEX IF NOT EXISTS ix_samples_session ON samples(session_id, id);
CREATE TABLE IF NOT EXISTS lap_times (
 id INTEGER PRIMARY KEY, session_id INTEGER NOT NULL, lap INTEGER NOT NULL,
 lap_time REAL, sector1 REAL, sector2 REAL, sector3 REAL,
 valid INTEGER NOT NULL DEFAULT 1, captured_at TEXT NOT NULL,
 UNIQUE(session_id,lap)
);
CREATE INDEX IF NOT EXISTS ix_laptimes_session ON lap_times(session_id,lap);
'''

def utc():return datetime.now(timezone.utc).isoformat(timespec='milliseconds')
def decode(value):
 if isinstance(value,bytes): return value.split(b'\0')[0].decode('utf-8','replace').strip()
 return str(value or '').strip()
def n(x):
 try:
  x=float(x)
  return x if math.isfinite(x) else None
 except (ValueError,TypeError): return None

def game_running():
 if sys.platform!='win32':return False
 p=subprocess.run(['tasklist','/FI','IMAGENAME eq Le Mans Ultimate.exe','/FO','CSV','/NH'],capture_output=True,text=True,errors='replace',timeout=4,creationflags=getattr(subprocess,'CREATE_NO_WINDOW',0))
 return 'Le Mans Ultimate.exe' in p.stdout

class LiveReader:
 def __init__(self):
  from pyLMUSharedMemory import lmu_data
  self.d=lmu_data
  self.map=mmap.mmap(-1,ctypes.sizeof(lmu_data.LMULayout),tagname=lmu_data.LMUConstants.LMU_SHARED_MEMORY_FILE,access=mmap.ACCESS_READ)
 def read(self):
  # Snapshot separado do buffer compartilhado, evita referências mutáveis.
  data=self.d.LMULayout.from_buffer_copy(self.map[:]).data
  scoring=data.scoring.scoringInfo
  cars=data.telemetry.telemInfo
  count=max(0,min(int(data.telemetry.activeVehicles),len(cars)))
  # Identificação do carro do jogador via scoring.mIsPlayer e ID da telemetria.
  player_scores=[x for x in data.scoring.vehScoringInfo[:max(0,min(int(scoring.mNumVehicles),len(data.scoring.vehScoringInfo)))] if x.mIsPlayer]
  player_ids={int(x.mID) for x in player_scores}
  car=next((x for x in cars[:count] if int(x.mID) in player_ids),None)
  if car is None: return None
  score=next((x for x in player_scores if int(x.mID)==int(car.mID)),None)
  # Scoring sector 2 is cumulative (S1+S2); only completed-lap fields are final.
  scoring_fields = ({'completed_laps':int(score.mTotalLaps),'count_lap_flag':int(score.mCountLapFlag),
     'last_lap_time':n(score.mLastLapTime),'last_sector1_cum':n(score.mLastSector1),
     'last_sector2_cum':n(score.mLastSector2),
     'sector':int(score.mSector),'lap_distance_m':n(score.mLapDist),
     'in_pits':bool(score.mInPits),'position':int(score.mPlace)} if score is not None else {})
  wheels={}
  for name,w in zip(WHEELS,car.mWheels):
   wheels[name]={
    'surface_c':[n(v-273.15) for v in w.mTemperature],
    'carcass_c':n(w.mTireCarcassTemperature-273.15),
    'inner_layer_c':[n(v-273.15) for v in w.mTireInnerLayerTemperature],
    'optimal_c':n(w.mOptimalTemp),
    'pressure_kpa':n(w.mPressure),'wear_fraction':n(w.mWear),
    'brake_c':n(w.mBrakeTemp),'ride_height_m':n(w.mRideHeight),
    'suspension_deflection_m':n(w.mSuspensionDeflection),
    'camber_live_deg':n(math.degrees(w.mCamber)), 'toe_live_deg':n(math.degrees(w.mToe)),
   }
  v=car.mLocalVel
  speed=(float(v.x)**2+float(v.y)**2+float(v.z)**2)**0.5*3.6
  return {'at':utc(),'track':decode(scoring.mTrackName),'car':decode(car.mVehicleName),
   'elapsed':n(car.mElapsedTime),'lap':int(score.mTotalLaps)+1 if score is not None else int(car.mLapNumber),'speed_kmh':n(speed),
   'throttle':n(car.mUnfilteredThrottle),'brake':n(car.mUnfilteredBrake),
   'steering':n(car.mUnfilteredSteering),'gear':int(car.mGear),
   'fuel_l':n(car.mFuel),'abs_active':int(bool(car.mABSActive)),
   'tc_active':int(bool(car.mTCActive)),'brake_bias_front':n(1-car.mRearBrakeBias),
   'wheels':wheels,'game':{'position_m':{'x':n(car.mPos.x),'y':n(car.mPos.y),'z':n(car.mPos.z)},'front_ride_height_m':n(car.mFrontRideHeight),'rear_ride_height_m':n(car.mRearRideHeight),'front_wing_height_m':n(car.mFrontWingHeight),'water_temp_c':n(car.mEngineWaterTemp),'oil_temp_c':n(car.mEngineOilTemp),'g_lateral':n(car.mLocalAccel.x/9.80665),'g_longitudinal':n(-car.mLocalAccel.z/9.80665),'g_vertical':n(car.mLocalAccel.y/9.80665),'front_downforce_n':n(car.mFrontDownforce),'rear_downforce_n':n(car.mRearDownforce),'tyre_load_n':n(sum(w.mTireLoad for w in car.mWheels)),'downforce_n':n(car.mFrontDownforce+car.mRearDownforce),'g_total':n(((car.mLocalAccel.x**2+car.mLocalAccel.y**2+car.mLocalAccel.z**2)**0.5)/9.80665),'virtual_energy':n(car.mVirtualEnergy),'session':int(scoring.mSession),'track_temp_c':n(scoring.mTrackTemp),
   'ambient_temp_c':n(scoring.mAmbientTemp),'rain_intensity':n(scoring.mRaining),'track_wetness':n(scoring.mAvgPathWetness),'track_grip_level':int(scoring.mTrackGripLevel),'cloud_coverage':int(scoring.mCloudCoverage),'fixed_setup':bool(scoring.mIsFixedSetup),'game_phase':int(scoring.mGamePhase), 'track_length_m':n(scoring.mLapDist),'scoring':scoring_fields}}
 def close(self):self.map.close()

class Recorder:
 def __init__(self,path):
  path.parent.mkdir(parents=True,exist_ok=True)
  self.conn=sqlite3.connect(path,timeout=30)
  self.conn.executescript(SCHEMA)
  self.conn.execute('''CREATE TABLE IF NOT EXISTS setup_changes(id INTEGER PRIMARY KEY,session_id INTEGER NOT NULL,lap INTEGER NOT NULL,part TEXT NOT NULL,old_value REAL,new_value REAL NOT NULL,unit TEXT DEFAULT '',note TEXT DEFAULT '',registered_at TEXT DEFAULT (datetime('now')),source TEXT DEFAULT 'manual')''')
  if 'source' not in [r[1] for r in self.conn.execute('PRAGMA table_info(setup_changes)')]:self.conn.execute("ALTER TABLE setup_changes ADD COLUMN source TEXT NOT NULL DEFAULT 'manual'")
  self.session_id=None;self.prev=None;self.pending=0;self.last_completed=None;self.last_bias=None;self.invalid_laps=set()
 def end(self,reason='finished'):
  if self.session_id is not None:
   self.conn.execute('UPDATE sessions SET ended_at=?,reason=? WHERE id=?',(utc(),reason,self.session_id))
   self.conn.commit();print('Sessão encerrada:',self.session_id,reason)
   self.session_id=None;self.prev=None;self.pending=0;self.last_completed=None;self.last_bias=None;self.last_bias=None
 def write(self,s,source):
  if not self.conn.in_transaction:
   self.conn.execute('BEGIN IMMEDIATE')
   if self.session_id is not None and not self.conn.execute('SELECT 1 FROM sessions WHERE id=?',(self.session_id,)).fetchone():
    self.session_id=None;self.prev=None;self.last_completed=None;self.last_bias=None
  if self.prev and (s['track']!=self.prev['track'] or s['car']!=self.prev['car'] or s['game']['session']!=self.prev['game']['session'] or
    (s['elapsed'] is not None and self.prev['elapsed'] is not None and s['elapsed']+3<self.prev['elapsed'])):
   self.end('session_changed')
  if self.session_id is None:
   c=self.conn.execute('INSERT INTO sessions(started_at,track,car,source) VALUES(?,?,?,?)',(s['at'],s['track'],s['car'],source))
   self.invalid_laps.clear();self.session_id=c.lastrowid;self.last_completed=None;self.last_bias=None;print('Nova sessão:',self.session_id,s['car'],'—',s['track'])
  self.conn.execute('''INSERT INTO samples(session_id,recorded_at,elapsed,lap,speed_kmh,throttle,brake,steering,gear,fuel_l,abs_active,tc_active,brake_bias_front,wheels_json,game_json)
 VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)''',
   (self.session_id,s['at'],s['elapsed'],s['lap'],s['speed_kmh'],s['throttle'],s['brake'],s['steering'],s['gear'],s['fuel_l'],s['abs_active'],s['tc_active'],s['brake_bias_front'],json.dumps(s['wheels']),json.dumps(s['game'])))
  bias=s.get('brake_bias_front')
  if bias is not None and 0<=bias<=1:
   if self.last_bias is None:self.last_bias=bias
   elif abs(bias-self.last_bias)>=0.002:
    self.conn.execute('''INSERT INTO setup_changes(session_id,lap,part,old_value,new_value,unit,note,source) VALUES(?,?,?,?,?,?,?,?)''',(self.session_id,max(0,int(s.get('lap') or 0)),'Balanço de freio',round(self.last_bias*100,2),round(bias*100,2),'% dianteiro','Leitura automática de brake bias publicada pela telemetria','telemetria'))
    self.last_bias=bias
  self.conn.execute('UPDATE sessions SET sample_count=sample_count+1 WHERE id=?',(self.session_id,))
  sc=s.get('game',{}).get('scoring',{})
  completed=sc.get('completed_laps')
  if completed is not None:
   if self.last_completed is None:self.last_completed=completed
   elif completed>self.last_completed:
    # Record every counted crossing even if the timing or sectors are missing.
    for lap_no in range(self.last_completed+1,completed+1):
     self.conn.execute('INSERT OR IGNORE INTO lap_times(session_id,lap,valid,captured_at) VALUES(?,?,0,?)',(self.session_id,lap_no,s['at']))
    if self.prev and self.prev.get('game',{}).get('scoring',{}).get('count_lap_flag') in (0,1):self.invalid_laps.add(completed)
    self.last_completed=completed
   elif completed<self.last_completed:self.last_completed=completed
   # Scoring may publish the time after the lap counter; retry subsequent samples.
   if completed>0 and completed not in self.invalid_laps:
    lap_time=sc.get('last_lap_time'); c1=sc.get('last_sector1_cum'); c2=sc.get('last_sector2_cum')
    if lap_time is not None and 0<lap_time<3600:
     sectors=c1 is not None and c2 is not None and 0<c1<c2<lap_time
     # Do not reuse the previous lap's stale time on a newly counted crossing.
     previous=self.conn.execute('SELECT lap_time FROM lap_times WHERE session_id=? AND lap=?',(self.session_id,completed-1)).fetchone()
     if not previous or previous[0] is None or abs(previous[0]-lap_time)>0.000001:
      self.conn.execute('UPDATE lap_times SET lap_time=?,sector1=?,sector2=?,sector3=?,valid=1 WHERE session_id=? AND lap=? AND (lap_time IS NULL OR (sector1 IS NULL AND ?=1))',(lap_time,c1 if sectors else None,c2-c1 if sectors else None,lap_time-c2 if sectors else None,self.session_id,completed,int(sectors)))
  self.pending+=1;self.prev=s
  if self.pending>=10:self.conn.commit();self.pending=0
 def close(self):self.end('stopped');self.conn.close()

def mock(i):
 t=i/2;lap=int(t//18)+1
 return {'at':utc(),'track':'Fuji Speedway [DEMO]','car':'Mustang GT3 [DEMO]',
  'elapsed':t,'lap':lap,'speed_kmh':130+60*math.sin(t/8),
  'throttle':max(0,math.sin(t/4)),'brake':max(0,-math.sin(t/4)),
  'steering':math.sin(t/5)*.4,'gear':4,'fuel_l':80-t*.015,'abs_active':0,'tc_active':0,
  'brake_bias_front':.52,'wheels':{w:{'surface_c':[70+t*.03]*3,'carcass_c':70+t*.025,'inner_layer_c':[69+t*.02]*3,'optimal_c':80,
  'camber_live_deg':-2.7,'toe_live_deg':0.1,'suspension_deflection_m':0.012,'pressure_kpa':175,'wear_fraction':t/10000,'brake_c':400+t*.2,'ride_height_m':.07,'suspension_deflection_m':.01}for w in WHEELS},
  'game':{'position_m':{'x':120*math.cos(t/18*2*math.pi),'y':0,'z':80*math.sin(t/18*2*math.pi)},'session':10,'track_temp_c':28,'ambient_temp_c':23,'rain_intensity':.05,'track_wetness':.08,'track_grip_level':3,'cloud_coverage':2,'virtual_energy':max(0,1-t*.0009),'scoring':{'lap_distance_m':(t%18)/18*4500,'sector':1 if (t%18)<6 else 2 if (t%18)<12 else 0},'game_phase':5}}

def main():
 ap=argparse.ArgumentParser(description='Wolf Telemetry — LMU session recorder')
 ap.add_argument('--demo',action='store_true',help='Cria dados simulados para testar SQLite sem LMU')
 ap.add_argument('--seconds',type=int,default=15,help='Duração demo')
 ap.add_argument('--hz',type=float,default=5,help='Gravações por segundo (padrão: 5)')
 ap.add_argument('--db',type=Path,default=DB)
 ap.add_argument('--stop-file',type=Path,help='Arquivo de controle para encerramento limpo do gravador')
 args=ap.parse_args()
 if args.hz<=0 or args.hz>20:ap.error('Use --hz entre 0.1 e 20')
 rec=Recorder(args.db);reader=None;idx=0;miss=0;rest=SetupRestReader() if not args.demo else None
 print('Wolf Telemetry 0.1.1 | DB:',args.db,'| Modo:', 'DEMO' if args.demo else 'LMU')
 try:
  until=time.monotonic()+args.seconds
  while True:
   if args.stop_file and args.stop_file.exists():
    args.stop_file.unlink(missing_ok=True)
    break
   start=time.monotonic()
   if args.demo:
    if start>=until:break
    sample=mock(idx);idx+=1
   else:
    if not game_running():
     if reader:reader.close();reader=None
     if rec.session_id:rec.end('game_closed')
     print('Aguardando LMU abrir...');time.sleep(2);continue
    if not reader:
     try:reader=LiveReader();print('Memória do LMU conectada.')
     except (OSError,ImportError,AttributeError) as e:
      print('Ainda sem acesso à API:',e);time.sleep(2);continue
    try:sample=reader.read()
    except (ValueError,OSError,AttributeError,TypeError,IndexError) as e:
     print('Falha de leitura:',e);reader.close();reader=None;time.sleep(2);continue
   if sample:
    idx+=1 if not args.demo else 0
    if sample['car'] and sample['track']:
     rec.write(sample,'demo' if args.demo else 'LMU')
     if rest and rec.session_id:
      snapshot=rest.poll()
      if snapshot:
       try:
        changes=persist_snapshot(rec.conn,rec.session_id,max(0,int(sample.get('lap') or 0)),snapshot)
        if changes:print('Mudanças de setup detectadas via REST:',changes)
        rec.conn.commit()
       except (sqlite3.Error,ValueError,TypeError) as e:print('Falha ao registrar setup REST:',e)
     miss=0
     if idx%10==0 or args.demo:print('Volta:',sample['lap'],'Vel:',round(sample['speed_kmh'] or 0,1),'km/h','Amostras:',rec.pending)
    else:miss+=1
   else:miss+=1
   if miss>=10 and rec.session_id:rec.end('telemetry_inactive')
   time.sleep(max(0,1/args.hz-(time.monotonic()-start)))
 except KeyboardInterrupt:print('\nGravação interrompida pelo usuário.')
 finally:
  if reader:reader.close()
  rec.close()
 print('Arquivo:',args.db)
if __name__=='__main__':main()
