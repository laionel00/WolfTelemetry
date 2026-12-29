import json
import sqlite3
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

import overlays
import preferences
import wolf


class PreferencesTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.folder = Path(temp.name)

    def test_cg_model_profiles(self):
        self.assertEqual(preferences.cg_profiles(self.folder), {})
        for model in ('A', 'B'):
            preferences.cg_profiles(self.folder, dict(model=model, values={'mass':1200,'front':510}))
        for invalid in (-1, float('nan'), True, 'bad'):
            with self.assertRaises(ValueError):
                preferences.cg_profiles(self.folder, dict(model='A', values={'mass':invalid}))
        preferences.cg_profiles(self.folder, dict(model='A', values={}))
        self.assertEqual(preferences.cg_profiles(self.folder), {'B':{'mass':1200,'front':510}})

    def test_first_open_and_partial_update(self):
        self.assertEqual(preferences.settings(self.folder), {})
        self.assertEqual(set(preferences.ICONS), set(overlays.TITLES))
        preferences.settings(self.folder, dict(lang="en",speed="mph",temp="°F",icons="only"))
        preferences.settings(self.folder, dict(capture=["gear","bad","gear"]))
        saved = preferences.settings(self.folder)
        self.assertEqual(saved["lang"], "en")
        self.assertEqual(saved["capture"], ["gear"])
        with self.assertRaises(ValueError):
            preferences.settings(self.folder, dict(temp="K"))

    def test_pending_capture_and_units(self):
        db = self.folder/"test.db"
        rec = wolf.Recorder(db)
        s = wolf.mock(1)
        rec.capture(s)
        self.assertEqual(rec.overlay_batch, [])
        preferences.settings(self.folder,dict(speed="mph",temp="°F"))
        rec.configure_panels(["gear","engine"])
        s["game"].update(water_temp_c=100,oil_temp_c=95)
        s["game"]["scoring"].update(rpm=4500,limit=7200)
        s["speed_kmh"] = 160.9344
        for i in range(3):
            s["elapsed"] += .01
            rec.capture(s)
        rec.close()
        with sqlite3.connect(db) as con:
            rows = con.execute("SELECT payload FROM overlay_samples").fetchall()
        con.close()
        self.assertEqual(len(rows), 3)
        data=json.loads(rows[0][0])
        self.assertNotIn("wheels",data["values"])
        self.assertEqual(data["values"]["speed_kmh"],160.9344)
        self.assertEqual(data["values"]["water_temp_c"],100)
        self.assertIn("212.0°",data["labels"]["engine"])
        self.assertIn("100",data["labels"]["gear"])

    def test_active_ping_log(self):
        folder = self.folder/'UserData'/'Log'
        folder.mkdir(parents=True)
        old = folder/'trace.txt'
        old.write_bytes(b'NetCommClien 1: [NETLOG] Joining 1.2.3.4:1234\n'
                        b'NetCommClien 1: [NETLOG] sync et=80.0 ping: 0.1000)\n')
        proc = Mock(info={'name':'Le Mans Ultimate.exe'})
        proc.exe.return_value = str(self.folder/'Le Mans Ultimate.exe')
        proc.create_time.return_value = old.stat().st_mtime - 1
        reader = preferences.SessionPing()
        with patch('psutil.process_iter',return_value=[proc]):
            self.assertEqual(reader.read((0x01020304,1234),81),(100,1))
            proc.create_time.return_value = old.stat().st_mtime + 1
            self.assertEqual(reader.read((0x01020304,1234),81),(None,None))
            current = folder/'trace_2026_12_21_16_28_37-15.txt'
            current.write_bytes(old.read_bytes().replace(b'0.1000',b'0.1744'))
            import os
            os.utime(current,(old.stat().st_mtime+2,)*2)
            self.assertEqual(reader.read((0x01020304,1234),81),(174,1))

    def test_session_ping(self):
        log=self.folder/'trace.txt'
        log.write_bytes(b"NetCommClien 1: [NETLOG] Joining 192.0.2.1:1100, connection\n"
                        b"NetCommClien 1: [NETLOG] sync et=80.000 ping: 0.1790)\n")
        source=preferences.SessionPing()
        server=('192.0.2.1',1200)
        self.assertEqual(source.update(log,server,100),(179,20))
        self.assertEqual(source.update(log,('192.0.2.2',1200),100),(None,None))
        with log.open('ab') as f:
            f.write(b'NetCommClien 1: [NETLOG] sync et=120.0 ping: 0.1841)\n')
        self.assertEqual(source.update(log,server,165),(184,45))
        self.assertEqual(source.update(log,server,1300),(None,None))
        self.assertEqual(source.update(log,server,2),(None,None))

    def test_relay_ping(self):
        log=self.folder/'trace.txt'
        log.write_bytes(b"NetCommClien 5306: [NETLOG] Joining 192.0.2.1:30476, connection timeout 20.0s\n"
                        b"NetCommClien 1494: [NETLOG] Joining a protected server...\n"
                        b"NetCommClien 3294: [NETLOG] sync et=1668.3251 ping: 0.1840)\n")
        source=preferences.SessionPing()
        server=('192.0.2.2',33108)
        self.assertEqual(source.update(log,server,1669),(184,1))
        with log.open('ab') as stream:
            stream.write(b"NetCommClien 5947: [NETLOG] Calling Shutdown\n")
        self.assertEqual(source.update(log,server,1670),(None,None))

    def test_network_and_lift(self):
        config=overlays.normalize({'network':dict.fromkeys(overlays.METRICS,True),'lift':{'minimal':True}})
        width=224
        for count in range(len(overlays.METRICS)+1):
            opt=dict.fromkeys(list(overlays.METRICS)[:count],True)
            current,height=overlays.panel_size('network',opt)
            self.assertEqual(height,24)
            if count:self.assertGreater(current,width)
            else:self.assertEqual(current,224)
            width=current
        view=overlays.PanelReadout(width)
        positions=[]
        original=view.create_text
        def capture(x,y,**kwargs):
            positions.append((x,y))
            original(x,y,**kwargs)
        view.create_text=capture
        view.connection=dict(ping_ms=179,ping_age_s=46,fps=144)
        view.metrics=dict.fromkeys(overlays.METRICS,42)
        overlays.draw(view,'network',wolf.mock(1),[],None,{},True,config['network'])
        self.assertEqual(len(view.labels),12)
        self.assertEqual({y for x,y in positions},{12})
        self.assertTrue(all(a[0]<b[0] for a,b in zip(positions,positions[1:])))
        self.assertLess(positions[-1][0],width)
        self.assertIn('LMU 179 ms · 46s',view.labels)
        self.assertEqual(overlays.panel_size('lift',config['lift']),(206,44))
        self.assertTrue(all(config[k]['background'] for k in overlays.TITLES))
        config=overlays.normalize({'gear':{'background':False}})
        self.assertTrue(overlays.clear_background('gear',config['gear']))
        self.assertFalse(overlays.clear_background('lift',config['lift']))
        self.assertEqual(overlays.normalize(config),config)

    def test_shift_panel_flash(self):
        from unittest.mock import MagicMock,patch
        s=wolf.mock(1)
        s["game"]["scoring"].update(rpm=7100,limit=7200)
        for style in ("classic","racing","leds","wings"):
            default=overlays.normalize({"gear":{"style":style}})["gear"]
            self.assertEqual(default["full_flash"],style=="racing")
            for background,enabled in ((True,True),(True,False),(False,True),(False,False)):
                opt=dict(default,background=background,full_flash=enabled,change="#f0ff03")
                c=MagicMock()
                c.__getitem__.return_value=str(overlays.panel_size("gear",opt)[0])
                with patch("overlays.time.monotonic",side_effect=[1,1.25]):
                    for on in (True,False):
                        c.reset_mock()
                        overlays.draw(c,"gear",s,[],None,{},True,opt)
                        colors=[m.kwargs["fill"] for m in c.create_polygon.call_args_list]
                        self.assertEqual(opt["change"] in colors,background and enabled and on)
                        if not background:
                            self.assertFalse(colors)
                            self.assertIsNone(c.flash_key)

    def test_early_stop(self):
        from desktop_app import DesktopController
        app=DesktopController(self.folder,self.folder/"test.db")
        app.data_dir.mkdir()
        app.process=Mock()
        app.process.poll.return_value=None
        app._request_shutdown()
        self.assertTrue(app.stop_file.exists())
        self.assertFalse(app.start_recording()["ok"])
        app.stop_recording()
        app.process.wait.assert_called_once_with(timeout=3)
        self.assertFalse(app.stop_file.exists())
