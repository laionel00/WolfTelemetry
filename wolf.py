"""Wolf Telemetry v0.1.1 — recorder local do LMU. Python 3.10+ (Windows)."""
from __future__ import annotations
import diagnostics
import argparse, ctypes, json, math, os, sqlite3, subprocess, sys, time
from datetime import datetime, timezone
from pathlib import Path
import dynamics
import preferences
import radar
from concurrent.futures import ThreadPoolExecutor
from lmu_rest import SetupRestReader, persist_snapshot

HERE=Path(__file__).resolve().parent
DB=HERE/'data'/'wolf_telemetry.db'
WHEELS=('FL','FR','RL','RR')

SCHEMA='''
PRAGMA journal_mode=WAL;
CREATE TABLE IF NOT EXISTS sessions (
 id INTEGER PRIMARY KEY, started_at TEXT NOT NULL, ended_at TEXT, track TEXT,
 car TEXT, source TEXT NOT NULL, reason TEXT, sample_count INTEGER NOT NULL DEFAULT 0,
 session_type INTEGER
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

import coach, coach_store
SCHEMA+="""
CREATE TABLE IF NOT EXISTS overlay_samples(
 session_id INTEGER NOT NULL, lap INTEGER, elapsed REAL, payload TEXT NOT NULL);
CREATE INDEX IF NOT EXISTS overlay_laps ON overlay_samples(session_id,lap);
"""
SCHEMA+=dynamics.SCHEMA+coach_store.SCHEMA

def utc():return datetime.now(timezone.utc).isoformat(timespec='milliseconds')
def ensure_session_type_column(con):
 if 'session_type' not in [r[1] for r in con.execute('PRAGMA table_info(sessions)')]:
  con.execute('ALTER TABLE sessions ADD COLUMN session_type INTEGER')
def session_type(sample):
 try:return int(sample.get('game',{}).get('session'))
 except (TypeError,ValueError):return None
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

class ReadOnlyMapping:
 # mmap(-1, ..., tagname=...) can create LMU_Data during game startup.
 def __init__(self, name, size):
  from ctypes import c_void_p, c_uint32, c_int, c_wchar_p, c_size_t
  kernel=ctypes.WinDLL('kernel32',use_last_error=True)
  kernel.OpenFileMappingW.argtypes=[c_uint32,c_int,c_wchar_p]
  kernel.OpenFileMappingW.restype=c_void_p
  kernel.MapViewOfFile.argtypes=[c_void_p,c_uint32,c_uint32,c_uint32,c_size_t]
  kernel.MapViewOfFile.restype=c_void_p
  kernel.CloseHandle.argtypes=[c_void_p]
  kernel.UnmapViewOfFile.argtypes=[c_void_p]
  self._unmap=kernel.UnmapViewOfFile
  FILE_MAP_READ=4
  handle=kernel.OpenFileMappingW(FILE_MAP_READ,False,name)
  if not handle:raise ctypes.WinError(ctypes.get_last_error())
  try:
   self.address=kernel.MapViewOfFile(handle,FILE_MAP_READ,0,0,size)
   if not self.address:raise ctypes.WinError(ctypes.get_last_error())
  finally:
   kernel.CloseHandle(handle)

 def close(self):
  if self.address:
   self._unmap(self.address)
   self.address=None

 def __del__(self):
  if getattr(self,'address',None):self.close()

class LiveReader:
 def __init__(self):
  from pyLMUSharedMemory import lmu_data
  self.d=lmu_data
  self.map=ReadOnlyMapping(lmu_data.LMUConstants.LMU_SHARED_MEMORY_FILE,ctypes.sizeof(lmu_data.LMULayout))
 def read(self, dynamic=False, setup_span=None, hud=False, radar_range=0):
  # Snapshot separado do buffer compartilhado, evita referências mutáveis.
  if not self.map.address:raise ValueError("LMU mapping closed")
  layout=self.d.LMULayout()
  ctypes.memmove(ctypes.addressof(layout),self.map.address,ctypes.sizeof(layout))
  data=layout.data
  scoring=data.scoring.scoringInfo
  cars=data.telemetry.telemInfo
  count=max(0,min(int(data.telemetry.activeVehicles),len(cars)))
  # Identificação do carro do jogador via scoring.mIsPlayer e ID da telemetria.
  scores=data.scoring.vehScoringInfo[:max(0,min(int(scoring.mNumVehicles),len(data.scoring.vehScoringInfo)))]
  player_scores=[x for x in scores if x.mIsPlayer]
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
  panels=() if isinstance(hud,bool) else hud
  coach_inputs=dynamic or hud is True or not {'live','corner','analyzer'}.isdisjoint(panels)
  wheel_inputs=coach_inputs or 'trace' in panels
  if wheel_inputs:
   load_available = not hud or any(w.mTireLoad > 0 for w in car.mWheels)
   speed_plane=math.hypot(car.mLocalVel.x,car.mLocalVel.z)*3.6
  for name,w in zip(WHEELS,car.mWheels):
   wheels[name]={
    'surface_c':[n(v-273.15) for v in w.mTemperature],
    'carcass_c':n(w.mTireCarcassTemperature-273.15),
    'inner_layer_c':[n(v-273.15) for v in w.mTireInnerLayerTemperature],
    'optimal_c':n(w.mOptimalTemp),
    'pressure_kpa':n(w.mPressure),'wear_fraction':n(w.mWear),
    'flat':bool(w.mFlat),'detached':bool(w.mDetached),
    'brake_c':n(w.mBrakeTemp),
   }
   if wheel_inputs:
    wheels[name].update(coach.wheels(w,speed_plane,load_available))
   if dynamic:
    wheels[name].update(ride_height_m=n(w.mRideHeight),
     suspension_deflection_m=n(w.mSuspensionDeflection),
     camber_live_deg=n(math.degrees(w.mCamber)),toe_live_deg=n(math.degrees(w.mToe)))
  scoring_fields.update(edge=n(getattr(score,'mTrackEdge',0)), lateral=n(getattr(score,'mPathLateral',0)),model=decode(car.mVehicleModel) or decode(car.mVehicleName),
    lap_seconds=n(scoring.mCurrentET-score.mLapStartET))
  scoring_fields.update(driver=decode(score.mDriverName),vehicle_class=decode(score.mVehicleClass),
   in_garage=bool(score.mInGarageStall),abs_map=int(car.mABS),tc_map=int(car.mTC),
   compounds=[decode(car.mFrontTireCompoundName),decode(car.mRearTireCompoundName)],
   angle=n(car.mUnfilteredSteering*(car.mPhysicalSteeringWheelRange or setup_span or car.mVisualSteeringWheelRange)/2)
    if (car.mPhysicalSteeringWheelRange or setup_span or car.mVisualSteeringWheelRange)>0 else None)
  # A coach HUD can request live inputs without enabling dynamic recording.
  advanced={}
  if coach_inputs:
   scoring_fields['yaw']=n(math.degrees(car.mLocalRot.y))
   advanced.update(g_lateral=n(car.mLocalAccel.x/9.80665),g_longitudinal=n(-car.mLocalAccel.z/9.80665))
  if dynamic:
   advanced.update(front_wing_height_m=n(car.mFrontWingHeight),g_vertical=n(car.mLocalAccel.y/9.80665),
    front_downforce_n=n(car.mFrontDownforce),rear_downforce_n=n(car.mRearDownforce),
    tyre_load_n=n(sum(w.mTireLoad for w in car.mWheels)),downforce_n=n(car.mFrontDownforce+car.mRearDownforce),
    g_total=n(math.hypot(car.mLocalAccel.x,car.mLocalAccel.y,car.mLocalAccel.z)/9.80665))
  if hud:
   from hud_metrics import wheel_signals
   v=car.mLocalVel
   if hud is True or 'wheel' in panels or 'trace' in panels:
    spin,lock,balance,slide=wheel_signals(car,math.hypot(v.x,v.z)*3.6)
    scoring_fields.update(slip=spin,lock=lock,balance=balance,slide=slide)
   leader=next((v for v in scores if v.mPlace==1),None)
   if leader is not None:
    leader_pace=next((float(v) for v in (leader.mEstimatedLapTime,leader.mLastLapTime,leader.mBestLapTime) if 0<v<=3600),None)
    scoring_fields.update(leader_pace=leader_pace,leader_distance=n(leader.mLapDist),
     leader_completed=int(leader.mTotalLaps),leader_finished=leader.mFinishStatus==1)
   scoring_fields.update(vehicle_class=decode(score.mVehicleClass),in_garage=bool(score.mInGarageStall),realtime=bool(scoring.mInRealtime),
    estimated_lap=n(score.mEstimatedLapTime),best_lap=n(score.mBestLapTime),
    under_yellow=bool(getattr(score,"mUnderYellow",False)),pit_distance=n(getattr(score,"mPitLapDist",0)),finished=int(score.mFinishStatus) in (1,2,3),max_laps=int(scoring.mMaxLaps),capacity=n(car.mFuelCapacity),
    session_elapsed=n(scoring.mCurrentET),session_end=n(scoring.mEndET),
    off_track=all(w.mSurfaceType in (2,3,4) for w in car.mWheels),
    compounds=[decode(car.mFrontTireCompoundName), decode(car.mRearTireCompoundName)],
    compound_types=[int(w.mCompoundType) for w in car.mWheels],
    ffb=n(data.generic.FFBTorque) or 0,clutch=n(car.mUnfilteredClutch) or 0,max_gears=int(car.mMaxGears), rpm=n(car.mEngineRPM), limit=n(car.mEngineMaxRPM),
    speed_limiter=bool(car.mSpeedLimiterActive),
    angle=n(car.mUnfilteredSteering*car.mPhysicalSteeringWheelRange/2) if car.mPhysicalSteeringWheelRange>0 else None,
    visual_span=n(car.mVisualSteeringWheelRange),
    impact=[n(-car.mLastImpactPos.x),n(car.mLastImpactPos.z)] if car.mLastImpactMagnitude>0 else None,
    body=1-sum(car.mDentSeverity)/16, flat=any(w.mFlat for w in car.mWheels))
  v=car.mLocalVel
  speed=(float(v.x)**2+float(v.y)**2+float(v.z)**2)**0.5*3.6
  server=(int(scoring.mServerPublicIP),int(scoring.mServerPort)) if hud and scoring.mGameMode==2 and scoring.mServerPublicIP else None
  nearby=radar.contacts(score,scores,radar_range,cars[:count]) if radar_range and score else []
  return {'_server':server,'nearby':nearby,'frame':dynamics.frame(car,score,scoring,speed,setup_span) if dynamic else None,'at':utc(),'track':decode(scoring.mTrackName),'car':decode(car.mVehicleName),
   'elapsed':n(car.mElapsedTime),'lap':int(score.mTotalLaps)+1 if score is not None else int(car.mLapNumber),'speed_kmh':n(speed),
   'throttle':n(car.mUnfilteredThrottle),'brake':n(car.mUnfilteredBrake),
   'steering':n(car.mUnfilteredSteering),'gear':int(car.mGear),
   'fuel_l':n(car.mFuel),'abs_active':int(bool(car.mABSActive)),
   'tc_active':int(bool(car.mTCActive)),'brake_bias_front':n(1-car.mRearBrakeBias),
   'wheels':wheels,'game':{'position_m':{'x':n(car.mPos.x),'y':n(car.mPos.y),'z':n(car.mPos.z)},'front_ride_height_m':n(car.mFrontRideHeight),'rear_ride_height_m':n(car.mRearRideHeight),'water_temp_c':n(car.mEngineWaterTemp),'oil_temp_c':n(car.mEngineOilTemp),**advanced,'virtual_energy':n(car.mVirtualEnergy),'session':int(scoring.mSession),'track_temp_c':n(scoring.mTrackTemp),
   'ambient_temp_c':n(scoring.mAmbientTemp),'rain_intensity':n(scoring.mRaining),'track_wetness':n(scoring.mAvgPathWetness),'track_grip_level':int(scoring.mTrackGripLevel),'cloud_coverage':int(scoring.mCloudCoverage),'fixed_setup':bool(scoring.mIsFixedSetup),'game_phase':int(scoring.mGamePhase), 'track_length_m':n(scoring.mLapDist),'scoring':scoring_fields}}
 def close(self):self.map.close()

class Recorder:
 def __init__(self,path):
  path.parent.mkdir(parents=True,exist_ok=True)
  self.conn=sqlite3.connect(path,timeout=30)
  self.conn.executescript(SCHEMA)
  ensure_session_type_column(self.conn)
  self.conn.execute('''CREATE TABLE IF NOT EXISTS setup_changes(id INTEGER PRIMARY KEY,session_id INTEGER NOT NULL,lap INTEGER NOT NULL,part TEXT NOT NULL,old_value REAL,new_value REAL NOT NULL,unit TEXT DEFAULT '',note TEXT DEFAULT '',registered_at TEXT DEFAULT (datetime('now')),source TEXT DEFAULT 'manual')''')
  if 'source' not in [r[1] for r in self.conn.execute('PRAGMA table_info(setup_changes)')]:self.conn.execute("ALTER TABLE setup_changes ADD COLUMN source TEXT NOT NULL DEFAULT 'manual'")
  self.db=path;self.readouts=None;self.overlay_batch=[];self.panels=[];self.connection=preferences.Connection()
  self.interval=.2;self.batch=[];self.batch_lap=None
  self.session_id=None;self.prev=None;self.pending=0;self.last_completed=None;self.last_bias=None;self.invalid_laps=set()
 def configure_panels(self,panels):
  import overlays
  self.panels=panels
  if not panels and self.readouts:
   self.readouts.close();self.readouts=None
  if panels and not self.readouts:
   self.readouts=overlays.OverlayCapture(self.db)
  if self.readouts:self.readouts.configure(panels)
 def flush_overlays(self):
  if self.overlay_batch:
   self.conn.executemany('INSERT INTO overlay_samples VALUES(?,?,?,?)',self.overlay_batch)
   self.conn.commit()
   self.overlay_batch.clear()
 def capture(self,s):
  key=(s['car'],s['track'],session_type(s),s['lap'])
  stamp=s['elapsed']
  if stamp is None:return
  if not self.session_id or key!=getattr(self,'key',None) or stamp<self.stamp:
   dynamics.flush(self.conn,self.session_id,self.batch_lap,self.batch)
   self.key=key;self.stamp=-math.inf;self.next_sample=-math.inf
  if stamp-self.stamp<.009999:return
  self.stamp=stamp
  if (not self.panels and s.get('frame') is None) or stamp>=self.next_sample:
   # Keep live HUD-only channels out of normal history.
   base=s
   if self.panels and s.get('frame') is None:
    game=dict(s['game'])
    for k in ('g_lateral','g_longitudinal'):game.pop(k,None)
    game['scoring']=dict(game.get('scoring',{}))
    for k in ('yaw','slip','lock','slide','balance','ffb','clutch'):game['scoring'].pop(k,None)
    base=dict(s,game=game,wheels={name:{k:v for k,v in w.items() if k not in ('slip','applied','omega')}
                                 for name,w in s['wheels'].items()})
   self.write(base,'LMU')
   self.conn.commit();self.pending=0
   self.next_sample=stamp+self.interval-1e-6
  if self.panels and self.session_id:
   labels=None
   if self.readouts:
    try:labels=self.readouts.read(s,self.connection)
    except (ValueError,TypeError,KeyError,AttributeError,OverflowError,IndexError):
     labels={"unavailable":True}
   self.overlay_batch.append((self.session_id,s['lap'],stamp,preferences.snapshot(s,self.panels,self.connection,labels)))
   if len(self.overlay_batch)>=10:self.flush_overlays()
  if s.get('frame') is None:
   return
  self.batch_lap=s['lap']
  s['frame'][-1]=coach.point(s)['lock']
  self.batch.append(s['frame'])
  if stamp-self.batch[0][0]>=.089999:
   dynamics.flush(self.conn,self.session_id,self.batch_lap,self.batch)
 def end(self,reason='finished'):
  self.flush_overlays()
  if self.session_id is not None:
   dynamics.flush(self.conn,self.session_id,self.batch_lap,self.batch)
   self.conn.execute('UPDATE sessions SET ended_at=?,reason=? WHERE id=?',(utc(),reason,self.session_id))
   self.conn.commit();print('Sessão encerrada:',self.session_id,reason)
   self.session_id=None;self.prev=None;self.pending=0;self.last_completed=None;self.last_bias=None;self.last_bias=None
 def write(self,s,source):
  if not self.conn.in_transaction:
   self.conn.execute('BEGIN IMMEDIATE')
   if self.session_id is not None and not self.conn.execute('SELECT 1 FROM sessions WHERE id=?',(self.session_id,)).fetchone():
    self.session_id=None;self.prev=None;self.last_completed=None;self.last_bias=None
  current_type=session_type(s)
  if self.prev and (s['elapsed']+1<self.prev['elapsed'] or s['lap']<self.prev['lap']):
   self.end('session_reset')
  if self.prev and (s['track']!=self.prev['track'] or s['car']!=self.prev['car'] or current_type!=session_type(self.prev)):
   self.end('session_changed')
  if self.session_id is None:
   resumed=None
   if source!='demo':
    resumed=self.conn.execute("SELECT id FROM sessions WHERE track=? AND car=? AND session_type IS ? AND ended_at IS NOT NULL AND datetime(ended_at) >= datetime('now','-12 minutes') ORDER BY id DESC LIMIT 1",(s['track'],s['car'],current_type)).fetchone()
   if resumed:
    last=self.conn.execute('SELECT elapsed,lap FROM samples WHERE session_id=? ORDER BY id DESC LIMIT 1',resumed).fetchone()
    if last and ((last[0] or 0)>s['elapsed']+1 or (last[1] or 0)>s['lap']):
     resumed=None
   if resumed:
    self.session_id=int(resumed[0])
    self.conn.execute("UPDATE sessions SET ended_at=NULL,reason=NULL WHERE id=?",(self.session_id,))
    print('Sessão retomada:',self.session_id,s['car'],'—',s['track'])
   else:
    c=self.conn.execute('INSERT INTO sessions(started_at,track,car,source,session_type) VALUES(?,?,?,?,?)',(s['at'],s['track'],s['car'],'demo' if source=='demo' else 'LMU',current_type))
    self.session_id=c.lastrowid
    print('Nova sessão:',self.session_id,s['car'],'—',s['track'])
   self.invalid_laps.clear();self.last_completed=None;self.last_bias=None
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
 def close(self):
  if self.readouts:self.readouts.close()
  self.end('stopped');self.conn.close()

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
 diagnostics.start(args.db, "recorder")
 rec=Recorder(args.db);reader=None;idx=0;miss=0;rest=SetupRestReader() if not args.demo else None
 print('Wolf Telemetry 0.1.1 | DB:',args.db,'| Modo:', 'DEMO' if args.demo else 'LMU')
 try:
  rec.interval=1/args.hz
  dynamic=False;next_mode=next_dynamic_check=0;setup_span=None;span_car=None
  pool=ThreadPoolExecutor(max_workers=2);probe=poll=None;check=0;running=False
  until=time.monotonic()+args.seconds
  while True:
   diagnostics.beat()
   if args.stop_file and args.stop_file.exists():
    args.stop_file.unlink(missing_ok=True)
    break
   start=time.monotonic()
   previous=diagnostics.stalls.previous
   diagnostics.stalls.previous=None
   if args.demo:
    if start>=until:break
    sample=mock(idx);idx+=1
   else:
    if start>=check and not probe:
     probe=pool.submit(game_running);check=start+2
    if probe and probe.done():
     running=False if probe.exception() else probe.result()
     probe=None
    if not running:
     if probe:time.sleep(.05);continue
     if reader:reader.close();reader=None;setup_span=None;span_car=None
     if rec.session_id:rec.end('game_closed')
     print('Aguardando LMU abrir...');time.sleep(2);continue
    if not reader:
     try:reader=LiveReader();print('Memória do LMU conectada.')
     except (OSError,ImportError,AttributeError) as e:
      print('Ainda sem acesso à API:',e);time.sleep(2);continue
    if start>=next_mode:
     next_mode=start+.5
     rec.flush_overlays()
     panels=preferences.settings(args.db.parent).get("capture",[])
     if panels or rec.panels:rec.configure_panels(panels)
    # While active, stop on the next read after the switch is turned off.
    if dynamic or start>=next_dynamic_check:
     next_dynamic_check=start+.5
     active=dynamics.enabled(args.db)
     if dynamic and not active:
      dynamics.flush(rec.conn,rec.session_id,rec.batch_lap,rec.batch)
     dynamic=active
    try:sample=reader.read(dynamic,setup_span,hud=rec.panels,
     radar_range=rec.readouts.config['radar']['radius'] if 'radar' in rec.panels else 0)
    except (ValueError,OSError,AttributeError,TypeError,IndexError) as e:
     print('Falha de leitura:',e);reader.close();reader=None;time.sleep(2);continue
   if sample:
    idx+=1 if not args.demo else 0
    if sample['car'] and sample['track']:
     if span_car!=sample['car']:
      if span_car is not None and dynamic and not args.demo:sample['frame'][dynamics.KEYS.index('steer')]=None
      span_car=sample['car'];setup_span=None
     budget=1/args.hz if args.demo or not (dynamic or rec.panels) else .008
     diagnostics.stalls.previous=previous
     diagnostics.stalls.tick(start,budget)
     before_capture=time.monotonic()
     diagnostics.stalls.check("read_and_config",before_capture-start)
     if args.demo:rec.write(sample,'demo')
     else:rec.capture(sample)
     diagnostics.stalls.check("capture",time.monotonic()-before_capture)
     if rest and rec.session_id:
      snapshot=None
      if poll and poll.done():
       if not poll.exception() and poll.sid==rec.session_id:snapshot=poll.result()
       poll=None
      if not poll and start>=rest.next_poll:
       poll=pool.submit(rest.poll);poll.sid=rec.session_id
      if snapshot:
       try:
        setup_span=dynamics.steering_range(snapshot['settings'])
        changes=persist_snapshot(rec.conn,rec.session_id,max(0,int(sample.get('lap') or 0)),snapshot)
        if changes:print('Mudanças de setup detectadas via REST:',changes)
        rec.conn.commit()
       except (sqlite3.Error,ValueError,TypeError) as e:print('Falha ao registrar setup REST:',e)
     miss=0
     if idx%200==0 or args.demo:print('Volta:',sample['lap'],'Vel:',round(sample['speed_kmh'] or 0,1),'km/h','Amostras:',rec.pending)
    else:miss+=1
   else:miss+=1
   if miss>=(10 if args.demo or not (dynamic or rec.panels) else 200) and rec.session_id:rec.end('telemetry_inactive')
   time.sleep(max(0,(1/args.hz if args.demo or not (dynamic or rec.panels) else .008)-(time.monotonic()-start)))
 except KeyboardInterrupt:print('\nGravação interrompida pelo usuário.')
 finally:
  if reader:reader.close()
  pool.shutdown(wait=False)
  rec.close()
 print('Arquivo:',args.db)
if __name__=='__main__':main()
