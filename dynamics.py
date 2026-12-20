"""Compact LMU frames. Time and distance retain their original precision."""
import re
import math
import json
import zlib
import time

SCHEMA = """
CREATE TABLE IF NOT EXISTS dynamics(
 id INTEGER PRIMARY KEY, session_id INTEGER NOT NULL, lap INTEGER NOT NULL,
 captured REAL NOT NULL, frames BLOB NOT NULL);
CREATE INDEX IF NOT EXISTS dynamics_lap ON dynamics(session_id,lap,id);
"""
KEYS = """t d v gas brake abs steer pitch yaw roll angle front rear gx gy gz
df dr x z fl fr rl rr sfl sfr srl srr pfl pfr prl prr fuel temp wet wear dt gear pit gap hfl hfr hrl hrr tc abs_map lock""".split()


def enabled(db):
    return db.with_suffix('.dynamics-on').is_file()


def configure(db, active):
    marker = db.with_suffix('.dynamics-on')
    if active:
        marker.touch()
    else:
        marker.unlink(missing_ok=True)
    return enabled(db)


def steering_range(settings):
    for k, item in settings.items():
        if k.split('.')[-1] == 'VM_STEER_LOCK':
            match = re.search(r'[0-9]+(?:[.,][0-9]+)?', str(item.get('display', '')))
            if match:
                span = float(match[0].replace(',', '.'))
                if 90 <= span <= 2160:
                    return span
    return None


def frame(car, score, scoring, speed, setup_span=None):
    rot, acc, up = car.mLocalRot, car.mLocalAccel, car.mOri[1]
    wheels = car.mWheels
    angle = math.degrees(math.atan2(-up.z, math.hypot(up.x, up.y))) if .95 < math.hypot(up.x, up.y, up.z) < 1.05 else None
    span = car.mPhysicalSteeringWheelRange
    if not span > 0:
        span = setup_span or car.mVisualSteeringWheelRange
    values = [
        speed, car.mUnfilteredThrottle*100, car.mUnfilteredBrake*100, int(car.mABSActive),
        car.mUnfilteredSteering*span/2 if span > 0 else None,
        *map(math.degrees, (rot.x, rot.y, rot.z)), angle,
        car.mFrontRideHeight*1000, car.mRearRideHeight*1000,
        acc.x/9.80665, -acc.z/9.80665, acc.y/9.80665,
        car.mFrontDownforce, car.mRearDownforce, car.mPos.x, car.mPos.z,
        *(w.mTireLoad for w in wheels),
        *(w.mSuspensionDeflection*1000 for w in wheels),
        *(w.mBrakePressure*100 for w in wheels),
        car.mFuel, scoring.mTrackTemp, scoring.mAvgPathWetness,
        sum(w.mWear for w in wheels)/4, car.mDeltaTime, car.mGear, int(score.mInPits),
        score.mTimeBehindNext if score.mPlace>1 and score.mLapsBehindNext==0 and score.mTimeBehindNext>0 else None,
        *(w.mRideHeight*1000 for w in wheels), int(car.mTCActive), int(car.mABS), None
    ]
    return [car.mElapsedTime, score.mLapDist if math.isfinite(score.mLapDist) else None,
            *(round(x, 5) if x is not None and math.isfinite(x) else None for x in values)]


def flush(con, sid, lap, rows):
    if rows and sid:
        payload = zlib.compress(json.dumps(rows, allow_nan=False, separators=(',', ':')).encode(), 1)
        con.execute('INSERT INTO dynamics(session_id,lap,captured,frames) VALUES(?,?,?,?)',
                    (sid, lap, time.time(), payload))
        con.commit()
    rows.clear()


def legacy(r):
    g = json.loads(r['game_json'] or '{}') or {}
    pos = g.get('position_m') or {}
    def scale(x, k):
        return None if x is None else x*k
    fields = dict(t=r['elapsed'], d=(g.get('scoring') or {}).get('lap_distance_m'),
                  gear=r['gear'], pit=(g.get('scoring') or {}).get('in_pits'), v=r['speed_kmh'], gas=scale(r['throttle'],100), brake=scale(r['brake'],100),
                  abs=r['abs_active'], x=pos.get('x'), z=pos.get('z'), fuel=r['fuel_l'],
                  front=scale(g.get('front_ride_height_m'),1000), rear=scale(g.get('rear_ride_height_m'),1000),
                  gx=g.get('g_lateral'), gy=g.get('g_longitudinal'), gz=g.get('g_vertical'),
                  df=g.get('front_downforce_n'), dr=g.get('rear_downforce_n'),
                  temp=g.get('track_temp_c'), wet=g.get('track_wetness'))
    for name, wheel in json.loads(r['wheels_json'] or '{}').items():
        fields['h'+name.lower()] = scale(wheel.get('ride_height_m'),1000)
    return [fields.get(k) for k in KEYS]


def restore_steering(con, sid, lap, rows):
    # Older dynamic frames omitted raw steering. Match only close conventional samples.
    snap = con.execute("""SELECT settings_json FROM setup_snapshots
        WHERE session_id=? AND lap<=? ORDER BY lap DESC,id DESC LIMIT 1""", (sid, lap)).fetchone()
    if not snap:
        return
    span = steering_range(json.loads(snap[0]))
    if not span:
        return
    samples = con.execute("""SELECT elapsed, steering FROM samples WHERE session_id=? AND lap=?
        AND elapsed IS NOT NULL AND steering IS NOT NULL ORDER BY elapsed""", (sid, lap)).fetchall()
    if not samples:
        return
    i = 0
    for row in rows:
        if row[0] is None:
            continue
        while i+1 < len(samples) and abs(samples[i+1][0]-row[0]) <= abs(samples[i][0]-row[0]):
            i += 1
        if abs(samples[i][0]-row[0]) <= .15:
            row[KEYS.index('steer')] = samples[i][1]*span/2


def query(con, q):
    sid, lap = (int(q.get(k,['0'])[0]) for k in ('id','lap'))
    if 'live' in q:
        last = con.execute('SELECT * FROM dynamics ORDER BY id DESC LIMIT 1').fetchone()
        if not last or time.time()-last['captured'] > 1.2:
            return {'rows':[]}
        sid, lap = last['session_id'], last['lap']
        batches = reversed(con.execute('SELECT frames FROM dynamics WHERE session_id=? AND lap=? ORDER BY id DESC LIMIT 100',(sid,lap)).fetchall())
    elif 'list' in q:
        return [dict(r) for r in con.execute("""SELECT s.lap, count(*) AS samples, max(s.speed_kmh) AS vmax,
          CASE WHEN l.valid=1 THEN l.lap_time END AS seconds FROM samples s LEFT JOIN lap_times l
          ON l.session_id=s.session_id AND s.lap=l.lap WHERE s.session_id=? GROUP BY s.lap ORDER BY s.lap DESC""",(sid,))]
    else:
        batches = con.execute('SELECT frames FROM dynamics WHERE session_id=? AND lap=? ORDER BY id',(sid,lap))
    rows = [row for b in batches for row in json.loads(zlib.decompress(b[0]))]
    old = not rows
    if old:
        rows = [legacy(r) for r in con.execute('SELECT * FROM samples WHERE session_id=? AND lap=? ORDER BY id',(sid,lap))]
    if 'live' not in q and rows and all(r[KEYS.index('steer')] is None for r in rows):
        restore_steering(con, sid, lap, rows)
    return dict(keys=KEYS, rows=rows, old=old, sid=sid, lap=lap)
