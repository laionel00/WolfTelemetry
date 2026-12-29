import json
import sqlite3
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, MagicMock
from types import SimpleNamespace
import coach
import coach_store as store
import coach_live
import dashboard
import wolf


class HistoryTests(unittest.TestCase):
    def test_discard_finished_without_valid_laps(self):
        from contextlib import closing
        with tempfile.TemporaryDirectory() as folder:
            db=Path(folder)/'history.db'
            dashboard.ensure_db(db)
            with closing(sqlite3.connect(db)) as c, c:
                for sid in range(1,7):
                    c.execute("""INSERT INTO sessions(id,started_at,ended_at,source,session_type)
                        VALUES(?,datetime('now','-1 hour'),datetime('now','-20 minutes'),'LMU',?)""",(sid,sid*2))
                c.execute("UPDATE sessions SET ended_at=NULL WHERE id=5")
                c.execute("UPDATE sessions SET ended_at=datetime('now') WHERE id=6")
                c.executemany("INSERT INTO lap_times(session_id,lap,valid,lap_time,captured_at) VALUES(?,1,?,?,CURRENT_TIMESTAMP)",
                              [(2,0,90),(3,1,0),(4,1,89)])
                c.execute("INSERT INTO session_flags VALUES(1,1)")
            self.assertEqual({r['id'] for r in dashboard.sql_sessions(db)},{4,5})
            dashboard.ensure_db(db)
            with closing(sqlite3.connect(db)) as c:
                self.assertEqual({r[0] for r in c.execute('select id from sessions')},{4,5,6})
                self.assertEqual(c.execute('select count(*) from session_flags').fetchone()[0],0)

    def test_record_modes(self):
        from contextlib import closing
        for mode in ('best_laps','best_sessions'):
            with self.subTest(mode=mode), tempfile.TemporaryDirectory() as tmp:
                path=Path(tmp)/'history.db'
                dashboard.ensure_db(path)
                with closing(sqlite3.connect(path)) as c:
                    c.executescript("""
                        INSERT INTO sessions(id,track,car,started_at,source) VALUES
                         (1,'Spa','A','a','LMU'),(2,'Spa','B','b','LMU'),(3,'Spa','C','c','LMU'),
                         (4,'Monza','A','d','LMU'),(5,'Spa','D','e','LMU');
                        INSERT INTO lap_times(session_id,lap,lap_time,valid,captured_at) VALUES
                         (1,1,90,1,'a'),(1,2,89,1,'a'),(2,1,80,1,'b'),(2,2,70,0,'b'),
                         (3,1,100,1,'c'),(4,1,94,1,'d'),(5,1,91,1,'e');
                        INSERT INTO samples(session_id,lap,recorded_at,wheels_json,game_json)
                         SELECT session_id,lap,'a','{}',json_object('scoring',json_object('model',
                            CASE session_id WHEN 3 THEN 'McLaren' WHEN 4 THEN NULL ELSE 'BMW' END)) FROM lap_times;
                        INSERT INTO overlay_samples SELECT session_id,lap,1,'{}' FROM lap_times;
                        INSERT INTO coach_library(id,favorite) VALUES('1.1',1);
                    """)
                    self.assertEqual(dashboard.session_models(c)[4],'BMW')
                    with closing(dashboard.connect(path)) as preview:
                        plan=dashboard.history_plan(preview,mode)
                    self.assertEqual(plan['kept'],3)
                    with c:
                        self.assertEqual(dashboard.clear_history(c,mode),plan)
                    retained={(2,1),(3,1),(4,1)}
                    self.assertEqual(c.execute('SELECT count(*) FROM coach_library').fetchone()[0],0)
                    if mode=='best_sessions':retained.add((2,2))
                    for table in ('lap_times','samples','overlay_samples'):
                        self.assertEqual(set(c.execute('SELECT session_id,lap FROM '+table)),retained)
                    self.assertEqual(c.execute('PRAGMA integrity_check').fetchone()[0],'ok')

    def test_clear(self):
        from contextlib import closing
        with tempfile.TemporaryDirectory() as tmp:
            path=Path(tmp)/'clear.db'
            dashboard.ensure_db(path)
            with closing(sqlite3.connect(path)) as c:
                c.row_factory=sqlite3.Row
                c.executescript('''
                    INSERT INTO sessions(id,started_at,source) VALUES(1,'a','LMU'),(2,'b','LMU');
                    INSERT INTO coach_library(id,favorite,hidden) VALUES('1.2',1,0),('1.1',0,0),('2.1',1,1);
                    INSERT INTO coach_library(id,favorite,payload) VALUES('Iabc',1,'{"meta":{}}');
                    INSERT INTO lap_times(session_id,lap,lap_time,captured_at) VALUES(1,1,60,'a'),(1,2,59,'b'),(2,1,70,'c');
                    INSERT INTO samples(session_id,lap,recorded_at,wheels_json) SELECT session_id,lap,'a','{}' FROM lap_times;
                    INSERT INTO dynamics(session_id,lap,captured,frames) SELECT session_id,lap,0,X'00' FROM lap_times;
                ''')
                with self.assertRaises(ValueError), c:
                    dashboard.clear_history(c,'all',{'sessions':5})
                self.assertEqual(c.execute("SELECT count(*) FROM sessions").fetchone()[0],2)
                with closing(dashboard.connect(path)) as preview:
                    plan=dashboard.history_plan(preview,'all')
                self.assertEqual(plan['kept'],0)
                result=dashboard.clean_database(path,'all',plan)
                self.assertTrue(result['compacted'])
                for table in ("sessions","samples","dynamics","lap_times","coach_library","coach_pref"):
                    self.assertEqual(c.execute("SELECT count(*) FROM "+table).fetchone()[0],0)
                self.assertEqual(c.execute("PRAGMA integrity_check").fetchone()[0],"ok")
                self.assertGreater(dashboard.storage_usage(path)["database"],0)


def lap(offset=0):
    meta={'length':600,'track':'Wolf · GP','car':'Test','class':'GT','duration':30,'driver':'A'}
    rows=[]
    for i in range(301):
        d=i*2
        braking=100+offset<=d<160
        rows.append(dict(d=d,t=i/10,v=120 if d<150 else 65,gas=float(d>196),
                         brake=.8 if braking else 0,gear=4 if d<160 else 3,
                         abs=int(braking),tc=0,angle=15 if d>=130 else 0,
                         lat=1 if 140<=d<=200 or 370<=d<=410 else 0,
                         long=-1 if braking else 0,yaw=5,lock=0,map=3))
    return coach.Lap(meta,rows)


class CoachTests(unittest.TestCase):
    def test_distance_and_discrete(self):
        l=lap()
        self.assertAlmostEqual(l.at(149)['v'],92.5)
        self.assertEqual(l.at(159)['gear'],4)
        self.assertEqual(l.at(159)['abs'],1)
        self.assertAlmostEqual(l.at(601)['t'],30.05)
        self.assertAlmostEqual(l.at(-1)['t'],-.05)
        self.assertEqual(l.at(600)['d'],600)

    def test_invalid_and_duplicate(self):
        l=lap()
        self.assertEqual(len(coach.Lap(l.meta,[l.rows[0]]+l.rows).rows),301)
        for rows in [l.rows[100:],l.rows[:100]+l.rows[250:],l.rows[::-1],[dict(l.rows[0],v=float('nan'))]+l.rows[1:]]:
            with self.assertRaises(ValueError):
                coach.Lap(l.meta,rows)

    def test_fast_straight_recording_gap(self):
        meta=dict(track='Sarthe',car='GT',length=13500,duration=180)
        rows=[dict(t=i/5,d=i*15,v=270,brake=float(261<=i<266),gas=0)
              for i in range(901) if not 250<i<261]
        ref=coach.Lap(meta,rows,recorded=True)
        self.assertEqual(ref.gaps,[(3750,3915)])
        self.assertFalse(coach.analyze(ref,coach.options({}))[1])
        with self.assertRaises(ValueError):
            coach.Lap(meta,rows)
        with self.assertRaises(ValueError):
            coach.Lap(meta,[dict(r,v=80) for r in rows],recorded=True)

    def test_identity(self):
        m=lap().meta
        for bad in (dict(m,track='B'),dict(m,length=670),dict(m,layout='short')):
            self.assertFalse(coach.compatible(m,bad,True))
        self.assertFalse(coach.compatible(m,dict(m,car='B')))
        self.assertTrue(coach.compatible(m,dict(m,car='B'),True))

    def test_events(self):
        l=lap()
        zones,events=coach.analyze(l,coach.options({}))
        self.assertEqual(len(events),1)
        self.assertEqual(len(zones),2)
        self.assertIsNone(zones[1]['brake'])
        self.assertEqual(events[0]['start'],100)
        self.assertEqual(events[0]['distance'],60)
        self.assertAlmostEqual(events[0]['percent'],100)
        self.assertAlmostEqual(events[0]['trail'],1.5)
        self.assertAlmostEqual(events[0]['turning_abs'],1.5)
        self.assertEqual(events[0]['turn'],.8)
        self.assertIsNone(coach.analyze(l,coach.options({'on':90}))[0][0]['brake'])

    def test_hysteresis(self):
        rows=[dict(t=i*.1,brake=v) for i,v in enumerate((0,.15,0,.3,.06,.1,.01))]
        self.assertEqual(list(coach.segments(rows,'brake',.08,.03,.12)),[(3,6)])

    def test_wrap_event(self):
        l=lap()
        for p in l.rows:
            p.update(brake=.8 if p['d']>575 or p['d']<25 else 0,lat=0)
        zones,events=coach.analyze(l,coach.options({}))
        self.assertEqual(len(events),1)
        self.assertGreater(events[0]['end'],600)

    def test_report(self):
        r=coach.report(lap(10),lap(),coach.options({}))
        self.assertIn('Freio 10.0 m depois',r['zones'][0]['facts'])
        self.assertIn('Freio no ponto',coach.report(lap(2),lap(),coach.options({}))['zones'][0]['facts'])

    def test_no_abs_inference(self):
        w=SimpleNamespace(mLongitudinalGroundVel=10,mRotation=0,mStaticUndeflectedRadius=33,mTireLoad=450,mBrakePressure=.3)
        self.assertEqual(coach.wheels(w,40)['slip'],-1)
        self.assertIsNone(coach.wheels(w,2)['slip'])
        self.assertNotIn('abs',coach.wheels(w,40))

    def test_formats(self):
        a=lap()
        for fmt in ('json','csv','duckdb'):
            with self.subTest(fmt=fmt):
                data=store.encode(a,fmt)
                b=store.decode(data,fmt,{})
                self.assertEqual(a.rows,b.rows)
                self.assertEqual(a.meta,b.meta)
        with self.assertRaises(ValueError):
            store.decode(b'','ld',{})

    def test_native(self):
        import duckdb
        a=lap()
        with tempfile.TemporaryDirectory() as folder:
            p=Path(folder)/'native.duckdb'
            p.write_bytes(store.encode(a,'duckdb'))
            with duckdb.connect(str(p)) as c:
                c.execute('DROP TABLE wolf_lap')
            b=store.decode(p.read_bytes(),'duckdb',dict(a.meta))
            self.assertAlmostEqual(b.at(80)['v'],120)
            self.assertAlmostEqual(b.at(110)['brake'],.8)
            self.assertEqual(b.at(250)['gear'],3)

    def test_legacy_entry_model(self):
        from contextlib import closing
        with closing(sqlite3.connect(':memory:')) as c:
            c.executescript(wolf.SCHEMA)
            m=dict(entry='Equipe #27',car='Equipe #27')
            def add(i,model):
                c.execute("INSERT INTO sessions(id,started_at,source,car) VALUES(?,'','LMU',?)",(i,m['entry']))
                c.execute("INSERT INTO samples(session_id,recorded_at,wheels_json,game_json) VALUES(?,'','{}',?)",
                          (i,json.dumps(dict(scoring=dict(model=model)))))
            add(1,None)
            add(2,'Vantage')
            resolved=m.copy()
            store.resolve_model(c,resolved)
            self.assertEqual(resolved['car'],'Vantage')
            add(3,'Other')
            store.resolve_model(c,m)
            self.assertEqual(m['car'],m['entry'])

    def test_session_reset(self):
        with tempfile.TemporaryDirectory() as folder:
            db=Path(folder)/'test.db'
            dashboard.ensure_db(db)
            recorder=wolf.Recorder(db)
            recorder.capture(wolf.mock(90))
            recorder.capture(wolf.mock(1))
            recorder.close()
            dashboard.ensure_db(db)
            con=sqlite3.connect(db)
            try:
                self.assertEqual(con.execute('SELECT count(*) FROM sessions').fetchone()[0],2)
            finally:
                con.close()

    def test_invalid_import(self):
        a=lap()
        for key in ('in_pits','out_lap','invalid'):
            with self.assertRaises(ValueError):
                coach.Lap(dict(a.meta,**{key:True}),a.rows)

    def test_library(self):
        with tempfile.TemporaryDirectory() as folder:
            db=Path(folder)/'test.db'
            dashboard.ensure_db(db)
            key=store.api(db,dict(action='import',name='A',format='json'),store.encode(lap(),'json'))['id']
            store.api(db,dict(action='save',mode='manual',opt={},id=key))
            store.api(db,dict(action='edit',id=key,title='Wolf',favorite=True))
            self.assertEqual(store.api(db,dict(action='list'))['rows'][0]['title'],'Wolf')
            self.assertEqual(store.api(db,dict(action='report',id=key))['delta'],0)
            self.assertEqual(coach_live.fetch(db,lap().meta)[0],key)
            store.api(db,dict(action='edit',id=key,remove=True))
            self.assertFalse(store.api(db,dict(action='list'))['rows'])

    def test_ideal_sectors(self):
        from unittest.mock import patch
        from contextlib import closing
        with closing(sqlite3.connect(':memory:')) as c:
            c.executescript(wolf.SCHEMA)
            for n,times in enumerate([(9,10,11),(11,9,10),(10,11,9)],1):
                c.execute("INSERT INTO lap_times(session_id,lap,lap_time,sector1,sector2,sector3,valid,captured_at) VALUES(1,?,30,?,?,?,1,'')",(n,*times))
            def source(c,k):
                l=lap()
                parts=[(9,10,11),(11,9,10),(10,11,9)][int(k[-1])-1]
                for p in l.rows:
                    i=min(int(p['d']//200),2)
                    p['t']=sum(parts[:i])+parts[i]*(p['d']-200*i)/200
                return l
            with patch.object(store,'load',source):
                key,l=store.select(c,dict(mode='ideal',id='1.1',cross=False),lap().meta)
                self.assertEqual(l.meta['sectors'],[1,2,3])
                self.assertEqual(l.duration,27)
                self.assertEqual(l.at(400)['t'],18)
                self.assertAlmostEqual(coach.analyze(l,coach.options({}))[1][0]['duration'],2.7)

    def test_corner_display(self):
        import overlays
        self.assertEqual(coach_live.lap_time(108.22),'1:48.22')
        self.assertEqual(coach_live.lap_time(119.999),'2:00.00')
        l=lap()
        obj=SimpleNamespace(lap=l,active=coach.analyze(l,coach.options({}))[0][0],
            braked=None,low=None,zone=(0,0),apex=70)
        for limit in (0,20,30,50):
            opts=overlays.normalize({'corner':{'yellow':str(limit),'gear':False}})['corner']
            for d in (51,50,31,30,21,20,1,0,-1):
                obj.distance=d
                labels,boxes=Mock(),Mock()
                coach_live.corner_panel(obj,opts,labels,boxes,False)
                self.assertEqual(boxes.called,0<d<=limit)
                self.assertNotIn('Marcha',str(labels.call_args_list))
                self.assertIn('0:30.00',str(labels.call_args_list))
        opts=coach_live.corner_options(dict.fromkeys(coach_live.CORNER_FIELDS,False))
        self.assertEqual(coach_live.corner_height(opts),58)
        self.assertTrue(opts['cue'])

    def test_ideal_brakes_overlap(self):
        live=coach_live.Live(Path('unused'))
        self.addCleanup(live.worker.shutdown)
        self.addCleanup(live.audio.shutdown)
        s=wolf.mock(0)
        s.update(lap=2,brake=0)
        s['game'].update(track_length_m=600)
        live.lap=lap()
        live.lap.meta['ideal']=True
        live.context=(store.identity(s),s['game']['session'])
        live.next_read,live.lap_no=100,2
        live.opt=coach.options({})
        first,turn=coach.analyze(live.lap,live.opt)[0]
        second=dict(first,start=210,end=300,brake=dict(first['brake'],start=210,end=260))
        live.zones=[first,second,turn]
        for d,start in [(150,100),(180,210),(212,210),(370,700)]:
            s['game']['scoring'].update(count_lap_flag=2,lap_seconds=d/20,lap_distance_m=d)
            live.update(s,d/20,False)
            self.assertEqual(live.distance,start-d)

    def test_live(self):
        live=coach_live.Live(Path('unused'))
        self.addCleanup(live.worker.shutdown)
        self.addCleanup(live.audio.shutdown)
        audio=live.audio=Mock()
        s=wolf.mock(0)
        s.update(track='Wolf · GP',car='Test',lap=2)
        s['game'].update(track_length_m=600)
        sc=s['game']['scoring']
        sc.update(count_lap_flag=2)
        live.lap=lap()
        live.context=(store.identity(s),s['game']['session'])
        live.opt=coach.options(dict(approach=True))
        live.next_read=100
        live.lap_no=2
        live.zones=coach.analyze(live.lap,live.opt)[0]
        for d in range(60,125,2):
            s['brake']=.9 if d>=110 else 0
            sc.update(lap_seconds=d/20+.4,lap_distance_m=d)
            live.update(s,d/20,True)
        self.assertAlmostEqual(live.delta,.4)
        self.assertAlmostEqual(live.braked,10)
        audio.submit.assert_called_once()
        canvas=MagicMock()
        canvas.coach=live
        for k in coach_live.PANELS:
            coach_live.render(canvas,k,s,Mock(),Mock(),1)
        self.assertTrue(canvas.create_line.called)
        sc['in_pits']=True
        live.update(s,12,True)
        self.assertFalse(live.history)
        sc.update(in_pits=False,count_lap_flag=1,lap_seconds=None,lap_distance_m=60)
        audio.reset_mock()
        live.update(s,13,True)
        self.assertTrue(live.untimed)
        self.assertEqual(live.distance,40)
        audio.submit.assert_called_once()
        live.opt['untimed']=False
        live.update(s,14,True)
        self.assertIsNone(live.current)
        self.assertTrue(live.blocked)


if __name__=='__main__':
    unittest.main()

