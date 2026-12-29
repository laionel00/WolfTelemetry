import json
import tempfile
import unittest
from pathlib import Path

import overlays
import wolf
from fuel_strategy import Strategy, show_fuel, fuel_preview, draw_fuel


class Race(unittest.TestCase):
    def setUp(self):
        self.s = wolf.mock(1)
        self.s.update(lap=4, fuel_l=30)
        self.game = self.s['game']
        self.game.update(session=10, game_phase=5, track_length_m=4000, virtual_energy=.4)
        self.sc = self.game['scoring']
        self.sc.update(position=1, vehicle_class='GT3', capacity=100, completed_laps=3,
                       max_laps=13, lap_distance_m=2000, estimated_lap=100)
        self.raw = dict(expectedUsage=dict(fuelConsumption=10, virtualEnergyFractionPerLap=.08))
        self.opt = overlays.normalize(dict(fuel=dict(early=True, safety=1, low_tank=True, tank_at=1)))['fuel']
        self.strategy = Strategy()

    def plan(self):
        return self.strategy.calculate(self.s, self.raw, self.opt)

    def seed_laps(self):
        self.strategy.observe(self.s)
        usage=self.raw['expectedUsage']
        self.strategy.laps.extend([(usage['fuelConsumption'],100*usage['virtualEnergyFractionPerLap'],100)]*5)

    def test_energy_to_finish(self):
        self.s.update(fuel_l=57.64)
        self.game.update(virtual_energy=.697)
        self.sc.update(max_laps=0, session_end=1530, session_elapsed=0,
                       estimated_lap=144, lap_distance_m=1120)
        self.raw['expectedUsage'].update(fuelConsumption=7.93, virtualEnergyFractionPerLap=.0956)
        plan = self.plan()
        self.assertAlmostEqual(plan['laps'],10.72)
        self.assertAlmostEqual(plan['need'],92.9396)
        self.assertAlmostEqual(plan['refill'],35.2996)
        self.assertAlmostEqual(plan['energy_need'],112.0432)
        self.assertAlmostEqual(plan['energy_add'],42.3432)
        labels = []
        draw_fuel(plan,self.s,lambda x,y,t,*args: labels.append(t),lambda *args: None)
        self.assertIn('112.1%',labels)
        self.assertIn('35.3 L',labels)
        self.opt.update(safety=0)
        self.game.update(virtual_energy=1)
        self.sc.update(session_end=500)
        self.assertEqual(self.plan()['energy_add'],0)
        self.assertAlmostEqual(self.plan()['energy_need'],3.72*9.56)

    def test_five_lap_gate(self):
        self.opt.update(last=True)
        self.strategy.laps.extend([(10,8,100)]*4)
        self.assertEqual(self.plan()['state'],'NORMAL')
        self.s.update(fuel_l=5)
        self.assertEqual(self.plan()['state'],'CRITICAL')
        self.s.update(fuel_l=30)
        self.strategy.laps.append((9,7,99))
        self.assertEqual(self.plan()['state'],'ESTRATÉGICO')
        self.assertEqual(self.plan()['average'],(9.8,7.8))
        self.strategy.laps.append((8,6,98))
        self.assertEqual(self.plan()['average'],(9.4,7.4))
        self.assertFalse(self.plan()['selected_last'])

    def test_balanced_stint(self):
        self.sc.update(capacity=120,max_laps=24)
        self.opt.update(safety=2)
        self.raw['expectedUsage'].update(fuelConsumption=83/20.7,virtualEnergyFractionPerLap=1/20.7)
        self.seed_laps()
        self.assertEqual(self.plan()['state'],'NORMAL')
        self.sc.update(max_laps=23)
        for percent in (100,90,80,70,50):
            self.strategy=Strategy()
            self.seed_laps()
            self.opt.update(tank_percent=percent)
            plan=self.plan()
            self.assertAlmostEqual(plan['strategic_full'],83)
            self.assertAlmostEqual(plan['strategic_target'],.83*percent)
            self.assertAlmostEqual(plan['strategic_target']/plan['average'][0]-2,.207*percent-2)
            self.assertEqual(plan['state']=='ESTRATÉGICO',percent==100)
        self.sc.update(vehicle_class='LMP2')
        self.assertEqual(self.plan()['strategic_target'],60)

    def test_stint_preview(self):
        self.sc.update(capacity=120)
        self.strategy.laps.extend([(4,4,100),(4,4,100),(4,4.5,100),(4,5,100),(4,5,100)])
        with tempfile.TemporaryDirectory() as folder:
            path=Path(folder)/'fuel.jsonl'
            self.strategy.record(path,self.s,self.plan())
            avg,last=fuel_preview(path,self.s)
            self.assertAlmostEqual(avg['full'],400/4.5)
            self.assertAlmostEqual(last['full'],80)

    def test_finish_target(self):
        self.seed_laps()
        self.assertEqual(self.opt['tank_percent'],100)
        self.assertEqual(self.plan()['state'],'ESTRATÉGICO')
        labels = []
        draw_fuel(self.plan(),self.s,lambda x,y,t,*args: labels.append(t),lambda *args: None)
        self.assertIn('Parando na próxima · sair com 72.0% EV',labels)
        self.opt['tank_percent']=89
        self.assertEqual(self.plan()['state'],'NORMAL')
        self.opt['safety']=0
        self.assertEqual(self.plan()['state'],'ESTRATÉGICO')
        self.opt=overlays.normalize({'fuel':{'early':True,'tank_percent':0}})['fuel']
        self.assertEqual(self.opt['tank_percent'],0)
        self.assertEqual(self.plan()['state'],'NORMAL')

    def test_33_lap_early_stop(self):
        # 120 L at 8 L/lap covers 15 laps after the stop.
        self.sc.update(max_laps=33, capacity=120, pit_distance=0,
                       session_end=None, position=1)
        self.raw['expectedUsage'].update(fuelConsumption=8, virtualEnergyFractionPerLap=.05)
        for safety, warning in ((0,17),(2,19)):
            self.strategy = Strategy()
            self.opt.update(safety=safety, tank_percent=100)
            for lap in range(15,24):
                for fraction in (0,.5,.99):
                    remaining = 23.995-lap-fraction
                    self.s.update(lap=lap, fuel_l=remaining*8, elapsed=100*(lap+fraction))
                    self.game.update(virtual_energy=remaining*.05)
                    self.sc.update(completed_laps=lap-1, lap_distance_m=4000*fraction)
                    self.strategy.observe(self.s)
                    if lap==15 and fraction==0:
                        self.seed_laps()
                    plan = self.plan()
                    expected = 'CRITICAL' if lap==23 else 'ESTRATÉGICO' if lap==warning else 'NORMAL'
                    self.assertEqual(plan['state'],expected,(safety,lap,fraction))
                    if lap==warning:
                        self.assertTrue(show_fuel(plan,self.opt))
                        self.assertAlmostEqual(plan['after'][0],120)

    def test_thresholds(self):
        for capacity in (75,100,120):
            for percent in (70,80,90,100):
                self.strategy = Strategy()
                self.seed_laps()
                self.sc.update(capacity=capacity)
                self.opt.update(tank_percent=percent)
                p = self.plan()
                self.assertEqual(p['trip'], [15,12])
                self.assertEqual(p['arrival'], [15,28])
                self.assertEqual(p['after'], [90,72])
                self.assertEqual(p['refill'], 75)
                self.assertEqual(p['state']=='ESTRATÉGICO', capacity*percent>=9000)

    def test_single_lap_and_reset(self):
        self.seed_laps()
        for _ in range(2):
            p = self.plan()
            self.assertEqual(p['state'],'ESTRATÉGICO')
            self.assertTrue(show_fuel(p,self.opt))
        for lap in (5,6):
            self.s.update(lap=lap,elapsed=lap)
            self.sc.update(completed_laps=lap-1)
            self.strategy.observe(self.s)
            p = self.plan()
            self.assertEqual(p['state'],'NORMAL')
            self.assertFalse(show_fuel(p,self.opt))
        self.s.update(lap=1,elapsed=0)
        self.strategy.observe(self.s)
        self.assertEqual(self.plan()['state'],'NORMAL')
        self.assertEqual(self.plan()['valid_laps'],0)

    def test_priority(self):
        self.seed_laps()
        self.assertEqual(self.plan()['state'],'ESTRATÉGICO')
        self.game.update(virtual_energy=.07)
        self.assertEqual(self.plan()['state'],'CRITICAL')
        self.game.update(virtual_energy=.8)
        self.s.update(fuel_l=9)
        self.assertEqual(self.plan()['state'],'CRITICAL')
        self.s.update(fuel_l=45)
        self.assertEqual(self.plan()['state'],'NORMAL')

    def test_guards(self):
        self.seed_laps()
        for session in (1,5,9):
            self.game.update(session=session)
            self.assertEqual(self.plan()['state'],'NORMAL')
        self.game.update(session=10,virtual_energy=None)
        self.assertEqual(self.plan()['state'],'NORMAL')
        self.game.update(virtual_energy=.11)
        self.assertEqual(self.plan()['state'],'NORMAL')
        self.game.update(virtual_energy=.99)
        self.s.update(fuel_l=96)
        self.assertEqual(self.plan()['state'],'NORMAL')
        self.s.update(fuel_l=30)
        self.raw['expectedUsage']['virtualEnergyFractionPerLap']=.12
        self.seed_laps()
        self.assertEqual(self.plan()['state'],'NORMAL')

    def test_clock_and_leader(self):
        self.sc.update(max_laps=0,session_end=600,session_elapsed=600,lap_distance_m=0)
        self.assertEqual(self.plan()['laps'],1)
        self.sc.update(position=5,leader_pace=80,leader_distance=1000,session_elapsed=490)
        self.assertEqual(self.plan()['laps'],2)
        self.sc.update(leader_finished=True,lap_distance_m=1000)
        self.assertEqual(self.plan()['laps'],.75)
        self.sc.update(finished=True)
        self.assertEqual(self.plan()['safety'],0)

    def test_green_consumption(self):
        for t in range(51):
            self.s.update(elapsed=t,lap=1+t//10,fuel_l=90-t*.8)
            self.game.update(game_phase=6 if t==15 else 5,virtual_energy=1-t*.005)
            self.sc.update(in_pits=t==25)
            self.strategy.observe(self.s)
        self.assertEqual(len(self.strategy.laps),2)
        self.assertEqual(self.plan()['average'],(10,8))
        self.assertAlmostEqual(self.strategy.consumed[0],40)
        for t in range(51,91):
            self.s.update(elapsed=t,lap=1+t//10,fuel_l=90-t*.8)
            self.game.update(virtual_energy=1-t*.005)
            self.sc.update(count_lap_flag=1 if t==55 else 2)
            self.strategy.observe(self.s)
        self.assertEqual(self.plan()['valid_laps'],5)
        self.assertFalse(self.plan()['collecting'])
        self.assertEqual(self.plan()['average'][0],8)
        self.assertAlmostEqual(self.plan()['average'][1],5)

    def test_files(self):
        self.seed_laps()
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder)/'overlays.json'
            overlays.save(path,dict(fuel=self.opt))
            self.assertEqual(overlays.normalize(overlays.load(path))['fuel'],self.opt)
            log = path.with_suffix('.jsonl')
            self.strategy.record(log,self.s,self.plan())
            self.assertEqual(json.loads(log.read_text(encoding='utf8'))['window'],4)
