import math
import ctypes
import json
from types import SimpleNamespace
from unittest.mock import patch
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
    def test_basic_telemetry_skips_dynamic_channels(self):
        from pyLMUSharedMemory import lmu_data
        layout = lmu_data.LMULayout()
        layout.data.telemetry.activeVehicles = 1
        layout.data.scoring.scoringInfo.mNumVehicles = 1
        layout.data.scoring.vehScoringInfo[0].mIsPlayer = True
        car = layout.data.telemetry.telemInfo[0]
        car.mFrontRideHeight = .05
        car.mWheels[0].mTireLoad = 1200
        reader = wolf.LiveReader.__new__(wolf.LiveReader)
        reader.d = lmu_data
        reader.map = SimpleNamespace(address=ctypes.addressof(layout))
        with patch('wolf.coach.wheels',side_effect=AssertionError), patch('wolf.dynamics.frame',side_effect=AssertionError):
            for hud in (False,['gear']):
                sample = reader.read(hud=hud)
                self.assertIsNone(sample['frame'])
                self.assertAlmostEqual(sample['game']['front_ride_height_m'],.05)
                self.assertNotIn('yaw',sample['game']['scoring'])
                self.assertFalse({'g_lateral','g_vertical','downforce_n','tyre_load_n'} & sample['game'].keys())
                self.assertFalse({'applied','slip','suspension_deflection_m','ride_height_m'} & sample['wheels']['FL'].keys())
        sample = reader.read(dynamic=True)
        self.assertIsNotNone(sample['frame'])
        self.assertEqual(sample['game']['tyre_load_n'],1200)
        self.assertIn('slip',sample['wheels']['FL'])
        with tempfile.TemporaryDirectory() as tmp:
            db = Path(tmp)/'test.db'
            rec = wolf.Recorder(db)
            rec.panels = ['analyzer']
            rec.capture(reader.read(hud=rec.panels))
            rec.close()
            con=dashboard.connect(db)
            try:
                row=con.execute('select * from samples').fetchone()
                self.assertNotIn('yaw',json.loads(row['game_json'])['scoring'])
                self.assertNotIn('applied',json.loads(row['wheels_json'])['FL'])
                self.assertEqual(dynamics.query(con,{'sessions':['1']}),[])
                self.assertEqual(dynamics.query(con,{'id':['1'],'list':['1']}),[])
                self.assertEqual(dynamics.query(con,{'id':['1'],'lap':['1']})['rows'],[])
            finally:
                con.close()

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
                self.assertEqual([s['id'] for s in dynamics.query(con,{'sessions':['1']})],[1])
                self.assertEqual([r['lap'] for r in dynamics.query(con,{'id':['1'],'list':['1']})],[1])
            finally:
                con.close()

    def test_disabled_panel_is_idle(self):
        script = Path('dynamics.html').read_text(encoding='utf8').split('<script>')[1].split('</script>')[0]
        env = """
const assert=require('assert'),elements={},routes=[]
global.location={search:'?id=1'}
global.localStorage={}
global.ResizeObserver=class{observe(){}}
class Elem{
 constructor(){this.nextElementSibling={};this.style={}}
 closest(){return {}} append(){} replaceChildren(){}
}
global.document={getElementById:id=>elements[id]??=new Elem,createElement:()=>new Elem}
global.fetch=async url=>{
 routes.push(url)
 return {ok:true,json:async()=>url.includes('mode')?{enabled:false}:url.includes('live')?{rows:[],disabled:true}:[]}
}
global.setTimeout=()=>{throw Error('No polling while disabled')}
"""
        checks = """
;(async()=>{
 await init()
 assert.deepEqual(routes,['/api/dynamics/mode'])
 assert($('openHud').disabled)
 await updateHud()
 await $('refresh').onclick()
 assert($('pick').hidden)
 assert.deepEqual(routes,['/api/dynamics/mode','/api/dynamics?live=1','/api/dynamics?sessions=1'])
})()
"""
        subprocess.run(['node'],input=(env+script.split('if(live){')[0]+checks).encode(),check=True)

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
