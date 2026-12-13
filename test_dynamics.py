import math
import sqlite3
import tempfile
import unittest
import subprocess
from pathlib import Path

import dashboard
import dynamics
import wolf
from pyLMUSharedMemory.lmu_data import LMUVehicleTelemetry, LMUVehicleScoring, LMUScoringInfo


class Tests(unittest.TestCase):
    def test_dynamic_mode(self):
        with tempfile.TemporaryDirectory() as tmp:
            db = Path(tmp)/'test.db'
            self.assertFalse(dynamics.enabled(db))
            rec = wolf.Recorder(db)
            for i,active in enumerate([False, True, False]):
                self.assertEqual(dynamics.configure(db,active),active)
                sample=wolf.mock(i)
                if dynamics.enabled(db):
                    sample['frame']=[sample['elapsed']]+[None]*(len(dynamics.KEYS)-1)
                rec.capture(sample)
            rec.close()
            con=sqlite3.connect(db)
            try:
                self.assertEqual(con.execute('select count(*) from samples').fetchone()[0],3)
                self.assertEqual(con.execute('select count(*) from dynamics').fetchone()[0],1)
            finally:
                con.close()

    def test_channels(self):
        car = LMUVehicleTelemetry()
        car.mLocalRot.x, car.mLocalRot.y, car.mLocalRot.z = math.pi, -math.pi/2, math.pi/4
        car.mOri[1].y, car.mOri[1].z = math.cos(.1), -math.sin(.1)
        car.mLocalAccel.z = 9.80665
        car.mWheels[0].mBrakePressure = .4
        row = dynamics.frame(car, LMUVehicleScoring(), LMUScoringInfo(), 100)
        p = dict(zip(dynamics.KEYS, row, strict=True))
        self.assertEqual([p[k] for k in 'pitch yaw roll gy pfl'.split()], [180,-90,45,-1,40])
        self.assertAlmostEqual(p['angle'], math.degrees(.1), places=4)
        self.assertIsNone(p['steer'])
        span = dynamics.steering_range({'carSetup.garageValues.VM_STEER_LOCK':{'display':'514 (20.8) deg'}})
        car.mUnfilteredSteering=.5
        row=dynamics.frame(car, LMUVehicleScoring(), LMUScoringInfo(), 100, span)
        self.assertEqual(row[dynamics.KEYS.index('steer')],128.5)

    def test_migration_and_reconnect(self):
        with tempfile.TemporaryDirectory() as tmp:
            db = Path(tmp)/'test.db'
            con = sqlite3.connect(db)
            con.executescript(wolf.SCHEMA.split('CREATE TABLE IF NOT EXISTS dynamics')[0])
            con.close()
            dashboard.ensure_db(db)
            dashboard.ensure_db(db)
            rec = wolf.Recorder(db)
            s = wolf.mock(0)
            for i in range(3000):
                s.update(elapsed=i/100, frame=[i/100]+[None]*(len(dynamics.KEYS)-1))
                rec.capture(s)
                rec.capture(s)
                if i==999:
                    rec.end('game_closed')
            rec.close()
            con = dashboard.connect(db)
            try:
                rows = dynamics.query(con,{'id':['1'],'lap':['1']})['rows']
                self.assertEqual([x[0] for x in rows],[i/100 for i in range(3000)])
                self.assertEqual(con.execute('pragma integrity_check').fetchone()[0],'ok')
                self.assertEqual(con.execute('select count(*) from samples').fetchone()[0],150)
                self.assertEqual(len(dynamics.legacy(con.execute('select * from samples').fetchone())),len(dynamics.KEYS))
            finally:
                con.close()

    def test_js(self):
        script = Path('dynamics.html').read_text(encoding='utf8').split('<script>')[1].split('</script>')[0]
        subprocess.run(['node','--check'],input=script.encode(),check=True)
        subprocess.run(['node'],input=("global.location={search:''};global.localStorage={};"+script.split('if(live){')[0]+"""
const assert=require('node:assert/strict')
const pick=defaultLaps([{lap:10,samples:1,vmax:0},{lap:6,samples:900,vmax:.1},{lap:5,samples:73,vmax:230},{lap:4,samples:500,vmax:260,seconds:109},{lap:3,samples:500,vmax:260,seconds:110}])
assert.equal(pick.current.lap,3)
assert.equal(pick.best.lap,4)
assert.equal(defaultLaps([]).current,undefined)
const keys='t d v gas brake abs steer pitch gy fl fr rl rr sfl sfr srl srr'.split(' ')
let rows=Array.from({length:200},(_,i)=>[i/100,i*.5,180-i*.3,i<30?100:0,i>=45&&i<120?60:0,0,10,0,0,3000,3000,2000,2000,1,1,1,1])
let {a,events}=analyze({keys,rows},opt)
assert.equal(events.length,1)
assert.equal(a[15].score,100)
assert.equal(a[15].F,60)
assert.ok(Math.abs(events[0].wait-150)<1e-6)
assert.equal(match(events,25).d,22.5)
assert.equal(match(events,250),undefined)
rows.forEach(r=>{r[9]=r[10]=r[11]=r[12]=0})
let partial=analyze({keys,rows},opt).a[40]
assert.ok(partial.partial&&num(partial.score))
assert.equal(partial.F,undefined)
let heights=analyze({keys:['t','hfl','hfr','hrl','hrr'],rows:[[1,36,44,49,51]]},{wb:2500}).a[0]
assert.equal(heights.rakeMM,10)
assert.ok(Math.abs(heights.rake-0.22918)<.0001)
rows.forEach(r=>{r[7]=null;r[4]=0})
assert.equal(analyze({keys,rows},opt).a[40].score,undefined)
assert.equal(analyze({keys,rows},opt).events.length,0)
""").encode(),check=True)


if __name__ == '__main__':
    unittest.main()
