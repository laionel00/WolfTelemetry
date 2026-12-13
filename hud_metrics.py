"""Distance-aligned LMU laps and normalized overlay channels."""
import bisect
import math
import sqlite3
import threading
import time
from contextlib import closing

CHANNELS = ('abs','tc','brake','throttle','slip','lock','clutch','ffb','steer','speed','balance')


def wheel_signals(car, speed):
    """Approximate longitudinal slip and lateral slip angles from wheel velocities."""
    if speed < 15:
        return 0.,0.,0.,0.
    spin = lock = 0.
    angles = []
    has_load = any(w.mTireLoad > 0 for w in car.mWheels)
    for w in car.mWheels:
        ground = abs(w.mLongitudinalGroundVel)
        angles.append(math.degrees(math.atan2(abs(w.mLateralGroundVel),max(ground,1))))
        if ground < 3 or (has_load and w.mTireLoad < 100):
            continue
        surface = abs(w.mRotation)*w.mStaticUndeflectedRadius*.01
        if not w.mStaticUndeflectedRadius:
            continue
        ratio = surface/ground-1
        spin = max(spin,ratio)
        lock = max(lock,-ratio)
    return spin,lock,(sum(angles[:2])-sum(angles[2:]))/2,max(angles)


def channels(s):
    sc = s['game']['scoring']
    return (s['abs_active'],s['tc_active'],s['brake'],s['throttle'],
            sc.get('slip',0),sc.get('lock',0),sc.get('clutch',0),
            .5+.5*sc.get('ffb',0),.5+.5*s['steering'],s['speed_kmh']/400,
            .5+sc.get('balance',0)/30)


class Lap:
    def __init__(self, duration, rows):
        self.duration = duration
        self.points = sorted({d:(t,v) for d,t,v in rows if d>=0}.items())
        self.distances = [d for d,_ in self.points]

    def compare(self, d, elapsed, speed):
        i = bisect.bisect_left(self.distances,d)
        if i<len(self.points) and self.distances[i]==d:
            t,v = self.points[i][1]
        elif 0<i<len(self.points):
            x,(t,v) = self.points[i-1]
            y,(u,w) = self.points[i]
            if y-x>120 or u<t:
                return None
            f = (d-x)/(y-x)
            t,v = t+f*(u-t),v+f*(w-v)
        else:
            return None
        return elapsed-t,speed-v


def recorded_best(path,identity,scope):
    track,car,session,model = identity
    sql = """SELECT s.id,l.lap,l.lap_time FROM lap_times l JOIN sessions s ON s.id=l.session_id
             WHERE s.source='LMU' AND s.track=? AND l.valid=1 AND l.lap_time>0
             AND (s.car=? OR (SELECT json_extract(game_json,'$.scoring.model')
                  FROM samples WHERE session_id=s.id ORDER BY id DESC LIMIT 1)=?)"""
    args = [track,car,model or None]
    if scope=='session':
        sql += ' AND s.ended_at IS NULL AND s.session_type=? AND s.car=?'
        args.extend((session,car))
    with closing(sqlite3.connect(path.as_uri()+'?mode=ro',uri=True,timeout=.4)) as db:
        for sid,lap,duration in db.execute(sql+' ORDER BY l.lap_time',args):
            points = db.execute("""SELECT json_extract(game_json,'$.scoring.lap_distance_m'),
                       elapsed,speed_kmh,json_extract(game_json,'$.scoring.lap_seconds'),
                       json_extract(game_json,'$.track_length_m')
                       FROM samples WHERE session_id=? AND lap=? AND speed_kmh IS NOT NULL
                       AND elapsed IS NOT NULL ORDER BY id""",(sid,lap))
            valid = [row for row in points if row[0] is not None and row[0]>=0]
            if len(valid)<5 or valid[0][0]>100:
                continue
            d,t,v,_,length = valid[0]
            if length and valid[-1][0]<.95*length:
                continue
            start = t-d/max(1,v/3.6)
            if abs(valid[-1][1]-start-duration)>2:
                continue
            return Lap(duration,[(x,sec if sec is not None else stamp-start,speed)
                                 for x,stamp,speed,sec,_ in valid])


class Reference:
    def __init__(self, path):
        self.path = path
        self.identity = self.lap = self.best = self.disk = None
        self.current = []
        self.valid = True
        self.next_read = 0
        self.loading = False
        self.last_time = -1

    def refresh(self, key):
        try:
            lap = recorded_best(self.path,*key)
            if key == self.identity:
                self.disk = lap
        except sqlite3.Error:
            pass
        finally:
            self.loading = False

    def update(self,s,scope):
        g = s['game']
        sc = g['scoring']
        key = ((s['track'],s['car'],g['session'],sc.get('model')),scope)
        lap = s['lap']
        elapsed = s['elapsed']
        if key!=self.identity or elapsed < self.last_time-1 or (self.lap and lap<self.lap):
            self.best = self.disk = self.lap = None
            self.identity = key
            self.next_read = 0
        self.last_time = elapsed
        d = sc.get('lap_distance_m')
        sec = sc.get('lap_seconds')
        if lap!=self.lap:
            duration = sc.get('last_lap_time') or 0
            if (self.lap==lap-1 and self.valid and self.current and self.current[0][1]<1
                    and duration>0 and abs(duration-self.current[-1][1])<1
                    and (not self.best or duration<self.best.duration)):
                self.best = Lap(duration,self.current)
            self.current = []
            self.lap = lap
            self.valid = True
            self.next_read = 0
        if not self.loading and time.monotonic()>=self.next_read:
            self.next_read = time.monotonic()+15
            self.loading = True
            threading.Thread(target=self.refresh,args=(key,),daemon=True).start()
        if sc.get('in_pits') or sc.get('count_lap_flag') in (0,1):
            self.valid = False
        if sc.get('in_pits') or d is None or d<0 or sec is None or sec<0:
            return None
        speed = s['speed_kmh']
        if not self.current or d>self.current[-1][0]:
            self.current.append((d,sec,speed))
        best = min((x for x in (self.best,self.disk) if x),key=lambda x:x.duration,default=None)
        return best.compare(d,sec,speed) if best else None
