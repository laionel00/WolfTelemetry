import unittest
from unittest.mock import MagicMock
from pathlib import Path
import tempfile
import psutil
import overlays
import hud_metrics
import wolf


class Tests(unittest.TestCase):
    def test_damage_values(self):
        wheels = {key:dict(wear_fraction=.8) for key in wolf.WHEELS}
        wheels['FR']['flat'] = True
        totals, tyres, suspension = overlays.damage_values({},wheels,
            dict(wearables=dict(body=dict(aero=-1),suspension=[0,.25,.5,None])))
        self.assertEqual(tyres,[.8,0,.8,.8])
        self.assertEqual(suspension,[1,.75,.5,None])
        self.assertEqual(totals,dict(aero=None,body=None,suspension=.5,tyres=0))
        self.assertEqual(overlays.health_color(0),'#ff4f5e')
        self.assertEqual(overlays.health_color(1),'#37e597')

    def test_damage_modes(self):
        sample = wolf.mock(1)
        sample['game']['scoring'].update(body=.75,impact=[.6,-2])
        for advanced in (True,False):
            opt = overlays.normalize(dict(damage=dict(advanced=advanced,show_tyres=False)))['damage']
            panel = overlays.PanelReadout(overlays.panel_size('damage',opt)[0])
            overlays.draw(panel,'damage',sample,[],None,{},True,opt)
            self.assertIn('75%',panel.labels)
            self.assertNotIn('Pneus',panel.labels)
            self.assertEqual('!' in panel.labels,advanced)
            self.assertIn('—',panel.labels)

    def test_draw(self):
        sample = wolf.mock(1)
        sample['game'].update(oil_temp_c=104,water_temp_c=89)
        sample['game']['scoring'].update(angle=23, rpm=4500, limit=7200, flat=False, body=.9)
        canvas = MagicMock()
        canvas.__getitem__.return_value = '206'
        for key in overlays.TITLES:
            with self.subTest(key=key):
                canvas.reset_mock()
                overlays.draw(canvas,key,sample,[(1,(0,)*11),(2,(1,)*11)],(.2,2.5),{},False)
                self.assertTrue(canvas.create_text.called)

    def test_reference(self):
        lap = hud_metrics.Lap(90,[(0,0,90),(50,2,100),(200,5,140)])
        self.assertEqual(lap.compare(25,1.5,97),(.5,2))
        self.assertIsNone(lap.compare(80,3,110))
        ref = overlays.Reference(Path('unused'))
        ref.loading = True
        sample = wolf.mock(1)
        sc = sample['game']['scoring']
        sc.update(in_pits=False,lap_distance_m=0,lap_seconds=0,count_lap_flag=2)
        self.assertIsNone(ref.update(sample,'session'))
        sc.update(lap_distance_m=50,lap_seconds=2)
        ref.update(sample,'session')
        sample['lap']+=1
        sc.update(lap_distance_m=0,lap_seconds=0,last_lap_time=2)
        sample['speed_kmh']+=8
        self.assertEqual(ref.update(sample,'session'),(0,8))
        self.assertIsNone(ref.update(sample,'history'))

    def test_unavailable_load(self):
        from types import SimpleNamespace
        wheels = [SimpleNamespace(mTireLoad=0,mLongitudinalGroundVel=-20,mLateralGroundVel=0,
                    mRotation=r,mStaticUndeflectedRadius=40) for r in (0,-50,-50,-65)]
        spin,lock,_,_=hud_metrics.wheel_signals(SimpleNamespace(mWheels=wheels),72)
        self.assertAlmostEqual(spin,.3)
        self.assertEqual(lock,1)

    def test_new_panels(self):
        cfg=overlays.normalize({'trace':{'channels':['tc','abs','tc'],'seconds':45,'width':700},
                                'wheel':{'degrees':False},'pedals':{'vertical':True,'width':175}})
        self.assertEqual(cfg['trace']['channels'],['tc','abs'])
        self.assertEqual(overlays.panel_size('wheel',cfg['wheel']),(96,96))
        self.assertEqual(overlays.panel_size('pedals',cfg['pedals']),(175,160))
        sample=wolf.mock(1)
        sample['game']['scoring'].update(angle=12,slide=12)
        for key in ['pedals','wheel','trace','delta']:
            c=MagicMock()
            c.__getitem__.return_value=str(overlays.panel_size(key,cfg[key])[0])
            overlays.draw(c,key,sample,[(1,(0,)*11),(2,(1,)*11)],(0,0),{},True,cfg[key])
            if key=='delta':
                self.assertEqual(c.create_text.call_args.kwargs['fill'],'#a3aab3')

    def test_weather(self):
        node = {'WNV_TEMPERATURE':{'currentValue':20},'WNV_RAIN_CHANCE':{'currentValue':42}}
        data = {'RACE':dict.fromkeys(['START','NODE_25','NODE_50','NODE_75','FINISH'],node)}
        self.assertEqual(overlays.forecast(data,10),[(20,42)]*5)

    def test_time_forecast(self):
        node={'WNV_TEMPERATURE':{'currentValue':30},'WNV_RAIN_CHANCE':{'currentValue':5},
              'WNV_SKY':{'currentValue':1}}
        data={'PRACTICE':dict.fromkeys(['START','NODE_25','NODE_50','NODE_75','FINISH'],node)}
        game={'session':1,'scoring':{'session_elapsed':540,'session_end':3600}}
        slots=overlays.upcoming_weather(data,game)
        self.assertEqual([t/60 for t,*_ in slots],[3,15,27])
        self.assertEqual(slots[0][1:],(1,30,5))
        game['scoring']['session_end']=0
        self.assertEqual(overlays.upcoming_weather(data,game),[])
        self.assertEqual(overlays.upcoming_weather(None,game),[])

    def test_tyre_life(self):
        s=wolf.mock(1)
        hist=overlays.WearHistory()
        sc=s['game']['scoring']
        sc.update(count_lap_flag=2,last_lap_time=90)
        for n in range(1,7):
            s.update(lap=n,elapsed=n)
            sc.update(in_pits=n==3,off_track=n==4)
            for w in s['wheels'].values():
                w['wear_fraction']=1-.02*n
            hist.update(s,('M','M'))
        self.assertEqual(len(hist.losses),2)
        self.assertAlmostEqual(hist.estimate(0,.88)[1],44)
        hist.update(s,('H','H'))
        self.assertEqual(hist.estimate(0,1),(None,None))

    def test_tyre_hp_threshold(self):
        for level,color in ((.80,'#137653'),(.799,'#ffda32'),(.501,'#ffda32'),
                            (.50,'#f58120'),(.251,'#f58120'),(.25,'#b33040'),(.01,'#b33040')):
            canvas=MagicMock()
            overlays.draw_tyre_life(canvas,1,0,0,76,level,{},MagicMock())
            self.assertEqual(canvas.create_polygon.call_args.kwargs['fill'],color)

    def test_remaining_tyre_percent(self):
        s=wolf.mock(1)
        for wheel,remain in zip(s["wheels"].values(),(1,.83,.42,0)):
            wheel.update(wear_fraction=remain,carcass_c=None)
        for advanced in (False,True):
            opt=overlays.normalize({"tyres":{"advanced":advanced}})["tyres"]
            c=MagicMock()
            c.__getitem__.return_value=str(overlays.panel_size("tyres",opt)[0])
            overlays.draw(c,"tyres",s,[],None,{},True,opt)
            labels=[call.kwargs["text"] for call in c.create_text.call_args_list]
            labels=[v for v,call in zip(labels,c.create_text.call_args_list) if call.kwargs.get('fill')!='#070a10']
            self.assertEqual([v for v in labels if v.endswith("%")],["100%","83%","42%","0%"])
            opt=overlays.normalize({'tyres':dict(opt,show_wear_percent=False)})['tyres']
            c.reset_mock()
            overlays.draw(c,'tyres',s,[],None,{},True,opt)
            self.assertFalse(any(call.kwargs['text'].endswith('%') for call in c.create_text.call_args_list))
            fills=[call.kwargs.get('fill') for call in c.create_polygon.call_args_list]
            self.assertEqual(fills.count('#137653'),2)
            self.assertEqual(fills.count('#f58120'),1)
            self.assertNotIn('#b33040',fills)
            self.assertTrue(any(call.kwargs.get('outline')=='#b33040' for call in c.create_polygon.call_args_list))
        for invalid in (None,-1,1.2):
            self.assertEqual(overlays.tyre_percent(invalid),"—")

    def test_overview(self):
        opt=overlays.normalize({'tyres':{'advanced':True}})['tyres']
        self.assertEqual(overlays.panel_size('tyres',opt),(480,218))
        s=wolf.mock(1)
        canvas=MagicMock()
        canvas.__getitem__.return_value='480'
        overlays.draw(canvas,'tyres',s,[],None,{},True,opt)
        labels=[call.kwargs['text'] for call in canvas.create_text.call_args_list]
        for key in ('CARC.','INT.','kPa'):
            self.assertEqual(labels.count(key),4)

    def test_racing_shift(self):
        opt=overlays.normalize({'gear':dict(style='racing',flash_seconds=1,flash_ms=250)})['gear']
        c=MagicMock()
        c.__getitem__.return_value='272'
        s=wolf.mock(1)
        s['game']['scoring'].update(rpm=7100,limit=7200)
        overlays.draw(c,'gear',s,[],None,{},True,opt)
        self.assertEqual(overlays.panel_size('gear',opt),(272,136))
        self.assertEqual(c.create_line.call_count,50)
        self.assertIn('7100 RPM',[x.kwargs['text'] for x in c.create_text.call_args_list])
        self.assertEqual([overlays.shift_flash(c,3,'change',opt,t) for t in (0,.25,.5,1)],
                         [True,False,True,False])
        self.assertTrue(overlays.shift_flash(c,4,'change',opt,1.1))

    def test_shift_light(self):
        opt = overlays.normalize({'gear':{'shift':0}})['gear']
        sc = dict(limit=7200,max_gears=6)
        for rpm,state in [(6600,'normal'),(6696,'near'),(7055,'near'),(7056,'change'),(7200,'cut')]:
            sc['rpm']=rpm
            target,light,hold=overlays.shift_light(sc,3,opt,1)
            self.assertEqual((target,light),(7056,state))
        sc['rpm']=6900
        self.assertEqual(overlays.shift_light(sc,3,opt,1.2,hold)[1],'cut')
        self.assertEqual(overlays.shift_light(sc,3,opt,1.5,hold)[1],'near')
        sc['limit']=7000
        self.assertEqual(overlays.shift_light(sc,3,opt,2)[:2],(6860,'change'))
        for gear in (-1,0,6):
            self.assertEqual(overlays.shift_light(sc,gear,opt,2)[1],'normal')

    def test_model(self):
        sample = wolf.mock(1)
        sc = sample['game']['scoring']
        sc.update(model='Vantage',rpm=6000,limit=7200)
        canvas = MagicMock()
        canvas.__getitem__.return_value = '206'
        for name in ('Vantage', ''):
            sc['model'] = name
            canvas.reset_mock()
            overlays.draw(canvas,'gear',sample,[],None,{},True)
            labels = [call.kwargs['text'] for call in canvas.create_text.call_args_list]
            self.assertIn(name or sample['car'],labels)
            self.assertIn('Troca 98% · 7056',labels)

    def test_speed_limiter_indicator(self):
        sample = wolf.mock(1)
        sample['game']['scoring'].update(model='Aston Martin Vantage',rpm=6000,limit=7200)
        canvas = MagicMock()
        canvas.__getitem__.return_value = '206'
        overlays.draw(canvas,'gear',sample,[],None,{},True)
        labels = [call.kwargs['text'] for call in canvas.create_text.call_args_list]
        self.assertNotIn('LIMITADOR',labels)

        sample['game']['scoring']['speed_limiter'] = True
        canvas.reset_mock()
        overlays.draw(canvas,'gear',sample,[],None,{},True)
        labels = [call.kwargs['text'] for call in canvas.create_text.call_args_list]
        self.assertIn('LIMITADOR',labels)

    def test_speed_only(self):
        s=wolf.mock(1)
        s['speed_kmh']=294
        s['game']['scoring'].update(rpm=6200,limit=7200,speed_limiter=True)
        for style in ('classic','racing'):
            fields=dict.fromkeys(overlays.GEAR_FIELDS,False)
            fields.update(style=style,show_speed=True)
            opt=overlays.normalize({'gear':fields})['gear']
            c=MagicMock()
            c.__getitem__.return_value=str(overlays.panel_size('gear',opt)[0])
            overlays.draw(c,'gear',s,[],None,{},True,opt)
            c.create_text.assert_called_once()
            call=c.create_text.call_args
            self.assertEqual(call.kwargs['text'],294)
            self.assertEqual(-call.kwargs['font'][1],40 if style=='racing' else 32)
            c.create_oval.assert_not_called()
            c.create_line.assert_not_called()

    def test_gear_fields(self):
        from itertools import product
        sample = wolf.mock(1)
        sample['game']['scoring'].update(model='Aston Martin Vantage',rpm=6000,limit=7200)
        for flags in product((False,True),repeat=4):
            opt = overlays.normalize({'gear':dict(zip(overlays.GEAR_FIELDS,flags))})['gear']
            w,h = overlays.panel_size('gear',opt)
            canvas = MagicMock()
            canvas.__getitem__.return_value = str(w)
            overlays.draw(canvas,'gear',sample,[],None,{},True,opt)
            labels = [str(call.kwargs['text']) for call in canvas.create_text.call_args_list]
            self.assertEqual('km/h' in labels,flags[0])
            self.assertEqual(any('RPM' in v for v in labels),flags[1])
            self.assertEqual(any('Troca' in v for v in labels),flags[2])
            self.assertEqual(canvas.create_rectangle.call_count>1,flags[3])
            self.assertIn('Aston Martin Vantage' if any(flags[:3]) else 'Aston',labels)
            self.assertEqual((w,h),(206 if any(flags[:3]) else 76,100 if flags[3] else 89))
            canvas.create_oval.assert_called_once()

    def test_vehicle_profiles(self):
        data = {'gear':{'profiles':{'Aston':{'advanced':True,'rpm':[6500,6800]}}}}
        opt = overlays.normalize(data)['gear']
        sc = dict(model='Aston',limit=7200,max_gears=3,rpm=6600)
        self.assertEqual(overlays.shift_light(sc,1,opt,0)[:2],(6500,'change'))
        self.assertEqual(overlays.shift_light(sc,2,opt,0)[:2],(6800,'near'))
        self.assertEqual(overlays.gear_target(dict(sc,model='BMW'),1,opt),7056)
        opt['profiles']['Aston']['advanced'] = False
        self.assertEqual(overlays.gear_target(sc,1,opt),7056)
        self.assertEqual(opt['profiles']['Aston']['rpm'],[6500,6800])

    def test_filter_pause_and_lock(self):
        cfg=overlays.normalize({'locked':False,'pinned':True,'trace':{'abs_ms':60,'abs_brake':20}})
        self.assertTrue(cfg['locked'])
        sample=wolf.mock(1)
        filt=overlays.SignalFilter()
        for stamp,brake,active in [(1,.1,False),(1.05,.5,False),(1.09,.5,False),(1.11,.5,True)]:
            sample.update(abs_active=True,elapsed=stamp,brake=brake)
            self.assertFalse(filt.update(sample,stamp,cfg['trace']))
            self.assertEqual(sample['abs_active'],active)
        self.assertTrue(filt.update(sample,2,cfg['trace']))
        sample['elapsed']=1.2
        self.assertFalse(filt.update(sample,2.1,cfg['trace']))
        sample['game']['game_phase']=9
        self.assertTrue(filt.update(sample,2.2,cfg['trace']))

    def test_pause_with_running_clock(self):
        sample=wolf.mock(1)
        sample['game']['game_phase']=5
        filt=overlays.SignalFilter()
        for i,state in enumerate(('DRIVING','PAUSED','PAUSED','DRIVING')):
            sample['elapsed']+=.2
            self.assertEqual(filt.update(sample,i*.2,overlays.normalize({})['trace'],
                             {'MultiStintState':state}),state=='PAUSED')

    def test_single_brake_icon(self):
        for locked in (True,False):
            canvas=overlays.PanelReadout(206)
            canvas.display={'icons':'only'}
            overlays.draw(canvas,'brakes',wolf.mock(1),[],None,{},locked)
            self.assertEqual(canvas.labels.count(overlays.preferences.ICONS['brakes']),1)

    def test_shared_plot_and_angle(self):
        cfg=overlays.normalize({})
        sample=wolf.mock(1)
        sample['steering']=.5
        sample['game']['scoring'].update(angle=None,visual_span=720)
        self.assertEqual(overlays.steering_angle(sample,cfg['wheel'],{}),180)
        self.assertEqual(overlays.steering_angle(sample,cfg['wheel'],{'wheel':540}),135)
        c=MagicMock()
        rows=[(1,(0,0,0,0)),(2,(1,1,.75,.25))]
        overlays.draw_trace(c,1,360,125,cfg['trace'],rows)
        self.assertEqual(c.create_oval.call_count,2)
        for i,call in enumerate(c.create_oval.call_args_list):
            x,y,r,b=call.args
            self.assertEqual((y+b)/2,115-92*rows[-1][1][i+2])

    def test_missing_load_trace(self):
        import coach
        from types import SimpleNamespace
        wheel=SimpleNamespace(mLongitudinalGroundVel=30,mRotation=-100,
            mStaticUndeflectedRadius=30,mTireLoad=0,mBrakePressure=.4)
        self.assertIsNone(coach.wheels(wheel,108)['slip'])
        normal=coach.wheels(wheel,108,False)
        s=dict(speed_kmh=108,brake=.9,abs_active=True,
               wheels=dict(FL=normal,FR=dict(normal,applied=.2),RL=normal,RR=dict(normal,slip=-.91)))
        self.assertEqual(overlays.wheel_states(s),(1,2,1,3))
        s['abs_active']=False
        self.assertEqual(overlays.wheel_states(s),(1,1,1,3))

    def test_trace_wheel_switch(self):
        on=overlays.normalize({})['trace']
        off=overlays.normalize({'trace':dict(on,show_wheels=False)})['trace']
        self.assertEqual(on['channels'],off['channels'])
        self.assertEqual(overlays.panel_size('trace',on)[1]-overlays.panel_size('trace',off)[1],56)
        self.assertFalse(overlays.normalize({'trace':off})['trace']['show_wheels'])
        self.assertTrue(overlays.normalize({'trace':dict(on,channels=['brake'])})['trace']['show_wheels'])
        c=MagicMock()
        overlays.draw_trace(c,1,360,125,off,[(1,(0,)*len(overlays.CHANNELS)+(3,2,1,0))])
        c.create_rectangle.assert_not_called()

    def test_trace_wheels(self):
        sample=wolf.mock(1)
        sample['brake']=.7
        for key,value in zip(('FL','FR','RL','RR'),(-.9,-.2,.02,None)):
            sample['wheels'][key]['slip']=value
        states=overlays.wheel_states(sample)
        self.assertEqual(states,(3,2,1,0))
        sample['brake']=0
        self.assertEqual(overlays.wheel_states(sample),(0,0,0,0))
        c=MagicMock()
        opt=overlays.normalize({})['trace']
        rows=[(1,(0,)*len(overlays.CHANNELS)+states)]
        overlays.draw_trace(c,1,360,181,opt,rows)
        self.assertEqual(c.create_rectangle.call_count,4)
        colors=[call.kwargs['fill'] for call in c.create_line.call_args_list]
        self.assertIn(overlays.WHEEL_COLORS[3],colors)
        self.assertIn(overlays.WHEEL_COLORS[2],colors)

    def test_brake_zones(self):
        opt=overlays.normalize({})['brakes']
        for t,k in [(249,'cold'),(250,'warm'),(349,'warm'),(350,'ideal'),(600,'ideal'),(601,'hot'),(690,'hot'),(691,'over')]:
            self.assertEqual(overlays.brake_color(t,opt),opt[k])
        opt=overlays.normalize({'brakes':{'low':210,'warm':'#abcdef'}})['brakes']
        self.assertEqual(overlays.brake_color(211,opt),'#abcdef')
        self.assertEqual(overlays.normalize({'brakes':{'low':500}})['brakes']['low'],250)

    def test_braking(self):
        sample=wolf.mock(1)
        history=overlays.BrakeHistory()
        for stamp,pressure,temp in [(1,.8,300),(1.4,.8,520),(1.7,0,510),(2,0,535)]:
            sample.update(elapsed=stamp,brake=pressure)
            history.update(sample,[temp]*4)
        self.assertEqual(history.peak,[535]*4)
        self.assertEqual(history.trend,['↑']*4)
        self.assertTrue(300<history.average[0]<535)
        sample.update(elapsed=2.5)
        history.update(sample,[400]*4)
        self.assertEqual(history.trend,['↓']*4)
        self.assertEqual(history.peak,[535]*4)
        sample.update(elapsed=3,brake=.8)
        history.update(sample,[420]*4)
        self.assertEqual(history.peak,[420]*4)

    def test_delta_modes(self):
        for mode in ('speed','time','both'):
            c=MagicMock()
            c.__getitem__.return_value='206'
            opt=overlays.normalize({'delta':{'display':mode}})['delta']
            overlays.draw(c,'delta',wolf.mock(1),[],(.5,1),{},True,opt)
            texts=[call.kwargs['text'] for call in c.create_text.call_args_list]
            self.assertEqual('+1.0 km/h' in texts,mode!='time')
            self.assertEqual('+0.500 s' in texts,mode!='speed')
            self.assertEqual(overlays.panel_size('delta',opt)[1],100 if mode=='both' else 68)

    def test_thermal_zones(self):
        cfg=overlays.normalize({})
        opt=cfg['tyres']
        for temp,key in [(55,'cold'),(56,'cool'),(69,'cool'),(70,'ready'),(74,'ready'),
                         (75,'ideal'),(85,'ideal'),(86,'warm'),(90,'warm'),(91,'hot')]:
            self.assertEqual(overlays.thermal_color('tyres',temp,opt),opt[key])
        opt=cfg['engine']
        for field,high in [('oil',105),('water',100)]:
            for temp,key in [(79.9,'cold'),(80,'ideal'),(high,'ideal'),(high+.1,'hot')]:
                self.assertEqual(overlays.thermal_color(field,temp,opt),opt[key])
        self.assertEqual(overlays.compound_badges({'compounds':['Medium','Hard']}),('M','H'))

    def test_thermal_history(self):
        s=wolf.mock(1)
        hist=overlays.TemperatureHistory()
        s.update(elapsed=0,lap=1)
        self.assertEqual(hist.update(s,[75,80]),[None,None])
        s.update(elapsed=1,lap=2)
        self.assertEqual(hist.update(s,[76,79]),[1,-1])
        s.update(elapsed=2,lap=3)
        hist.update(s,[74,81])
        self.assertEqual(hist.delta,[-2,2])
        self.assertEqual(hist.update(s,[60,60],('M','M')),[None,None])
        self.assertEqual(hist.delta,[None,None])

    def test_lap_temperature_labels(self):
        cfg=overlays.normalize({'engine':{'rates':True,'lap_delta':True}})
        for key in ('tyres','engine'):
            opt=cfg[key]
            self.assertEqual(opt['trend'],'both')
            hist=overlays.TemperatureHistory()
            s=wolf.mock(1)
            for lap in range(1,4):
                s.update(lap=lap,elapsed=lap)
                rates=hist.update(s,[80,80,80,80] if lap<3 else [81.2,79.3,80.2,79.8])
            labels=[overlays.temperature_trend(opt,hist,rates,i,'lap')[0] for i in range(4)]
            self.assertEqual(labels,['▲ +1.2°','▼ -0.7°','Estável','Estável'])
            opt['stable']=0.1
            self.assertEqual(overlays.temperature_trend(opt,hist,rates,2,'lap')[0],'▲ +0.2°')

    def test_simultaneous_trends(self):
        cfg=overlays.normalize({})
        for key in ('engine','tyres'):
            canvas=MagicMock()
            opt=cfg[key]
            canvas.__getitem__.return_value=str(overlays.panel_size(key,opt)[0])
            s=wolf.mock(1)
            for lap,temp in enumerate([80,81,80.9974],1):
                s.update(lap=lap,elapsed=lap)
                s['game'].update(oil_temp_c=temp,water_temp_c=90)
                for w in s['wheels'].values():
                    w['carcass_c']=temp
                canvas.reset_mock()
                overlays.draw(canvas,key,s,[],None,{},True,opt)
            labels=[x.kwargs['text'] for x in canvas.create_text.call_args_list]
            self.assertEqual(labels.count('▼ <0,01°'),4 if key=='tyres' else 1)
            self.assertIn('Estável',labels)
            for mode,count in [('lap',1),('second',1),('both',2),('off',0)]:
                self.assertEqual(len(overlays.trend_modes({'trend':mode})),count)
            for rate,prefix in [(.0021,'▲'),(-.0026,'▼'),(-.0001,'Estável')]:
                self.assertTrue(overlays.temperature_trend(opt,None,[rate],0,'second')[0].startswith(prefix))

    def test_fuel_strategy(self):
        sample=wolf.mock(1)
        sample.update(fuel_l=20)
        game=sample['game']
        game.update(track_length_m=4000,virtual_energy=.6,game_phase=5)
        sc=game['scoring']
        sc.update(lap_distance_m=1000,session_elapsed=100,session_end=690,estimated_lap=120,capacity=80)
        data={'expectedUsage':{'fuelConsumption':8,'virtualEnergyFractionPerLap':.1}}
        strategy=overlays.Strategy()
        opt=overlays.normalize({})['fuel']
        plan=strategy.calculate(sample,data,opt)
        self.assertEqual(plan['laps'],5.75)
        self.assertEqual(plan['refill'],26)
        self.assertEqual(plan['energy_add'],0)
        self.assertAlmostEqual(plan['ratio'],.8)
        for reserve in (False,True,.25,.5,.75,1.5,2.25):
            config=overlays.normalize({'fuel':{'safety':reserve}})['fuel']
            plan=strategy.calculate(sample,data,config)
            self.assertEqual(plan['refill'],26+8*reserve)
            self.assertAlmostEqual(plan['energy_add'],max(0,10*reserve-2.5))
        opt['safety']=True
        plan=strategy.calculate(sample,data,opt)
        self.assertEqual(plan['refill'],34)
        self.assertAlmostEqual(plan['energy_add'],7.5)
        self.assertFalse(plan['multi'])
        sc.update(session_end=2000)
        self.assertTrue(strategy.calculate(sample,data,opt)['multi'])
        sc.update(session_end=0,max_laps=10,completed_laps=7)
        self.assertEqual(strategy.calculate(sample,data,opt)['laps'],2.75)
        sc.update(finished=True)
        self.assertEqual(strategy.calculate(sample,data,opt)['refill'],0)

    def test_last_lap_and_refuel(self):
        s=wolf.mock(1)
        s['game'].update(game_phase=5,track_length_m=900)
        sc=s['game']['scoring']
        sc.update(lap_distance_m=0,session_end=100,session_elapsed=30)
        strategy=overlays.Strategy()
        opt=dict(last=True,safety=False)
        self.assertIsNone(strategy.calculate(s,{},opt)['need'])
        for i in range(32):
            s.update(lap=1+i//10,elapsed=i,fuel_l=70-.3*i+(10 if i>=23 else 0))
            s['game']['virtual_energy']=1-.004*i
            strategy.observe(s)
        # Recording began at the line. Only the third lap included a refuel.
        self.assertEqual(len(strategy.laps),2)
        plan=strategy.calculate(s,{'expectedUsage':{'fuelConsumption':4}},opt)
        self.assertEqual(plan['average'][0],4)
        self.assertAlmostEqual(plan['last'][0],3)
        self.assertAlmostEqual(plan['ratio'],.75)
        self.assertEqual(plan['need'],21)
        self.assertTrue(plan['selected_last'])

    def test_weather_visibility(self):
        cfg=overlays.normalize({'weather':{'now':False,'forecast':False,'wet':False,'grip':False}})
        opt=cfg['weather']
        self.assertEqual(overlays.panel_size('weather',opt),(300,42))
        c=MagicMock()
        c.__getitem__.return_value='300'
        overlays.draw(c,'weather',wolf.mock(1),[],None,{},True,opt)
        labels=[call.kwargs['text'] for call in c.create_text.call_args_list]
        self.assertEqual(labels,['Pista 28.0 °C'])

    def test_leader_and_visibility(self):
        from fuel_strategy import projection,show_fuel
        s=wolf.mock(1)
        s['game'].update(session=10,track_length_m=4000,game_phase=5)
        sc=s['game']['scoring']
        sc.update(session_end=650,session_elapsed=100,leader_pace=100,
                  leader_distance=1000,lap_distance_m=2000,in_pits=True,realtime=True)
        self.assertEqual(projection(s,110),(5.5,550,5.5,True))
        sc['leader_distance']=3000
        self.assertEqual(projection(s,110),(6.5,550,5.5,True))
        self.assertFalse(overlays.garage_hidden(s))
        self.assertTrue(overlays.garage_hidden(s,{'inMonitor':True}))
        sc['in_garage']=True
        self.assertTrue(overlays.garage_hidden(s))
        sc.update(in_garage=False,realtime=False)
        self.assertTrue(overlays.garage_hidden(s))
        plan=dict(session_laps=5.5,autonomy=4)
        opt=overlays.normalize({})['fuel']
        self.assertTrue(show_fuel(plan,opt))
        opt.update(near_end=True,low_tank=True)
        self.assertFalse(show_fuel(plan,opt))
        plan['autonomy']=3
        self.assertTrue(show_fuel(plan,opt))
        opt.update(low_tank=False,end_at=5.5)
        self.assertTrue(show_fuel(plan,opt))
        sc['leader_pace']=None
        self.assertEqual(projection(s,110),(5.5,550,5.0,False))

    def test_race_projection_modes(self):
        from fuel_strategy import projection
        s=wolf.mock(1)
        s['game'].update(session=10,track_length_m=4000,game_phase=5)
        sc=s['game']['scoring']
        sc.update(position=2,session_end=650,session_elapsed=100,leader_pace=100,
                  leader_distance=3000,lap_distance_m=2000,in_pits=False,estimated_lap=110)
        self.assertEqual(projection(s,110,True),(6.5,550,5.5,True))
        self.assertEqual(projection(s,110,False),(5.5,550,5.0,False))
        sc['position']=1
        self.assertEqual(projection(s,110,True),(5.5,550,5.0,False))
        opt=overlays.normalize({'fuel':{'safety':1}})['fuel']
        plan=overlays.Strategy().calculate(s,{'expectedUsage':{'fuelConsumption':4}},opt)
        self.assertEqual(plan['need'],26)

    def test_fuel_only(self):
        from fuel_strategy import draw_fuel
        s=wolf.mock(1)
        s['game'].update(session=10,game_phase=5,virtual_energy=.5)
        sc=s['game']['scoring']
        sc.update(session_end=650,session_elapsed=100,estimated_lap=110)
        raw={'expectedUsage':{'fuelConsumption':4,'virtualEnergyFractionPerLap':.3}}
        for category,manual in [('LMP2',False),('GT3',True),('LMP3',False),('GTE',False)]:
            sc['vehicle_class']=category
            opt=overlays.normalize({'fuel':{'fuel_only':manual}})['fuel']
            plan=overlays.Strategy().calculate(s,raw,opt)
            self.assertIsNone(plan['energy_add'])
            self.assertIsNone(plan['ratio'])
            self.assertFalse(plan['multi'])
            self.assertEqual(plan['need'],20)
            text=MagicMock()
            draw_fuel(plan,s,text,MagicMock())
            self.assertFalse(any('EV' in call.args[2] or 'ENERGIA' in call.args[2] for call in text.call_args_list))

    def test_usage(self):
        usage = overlays.Usage()
        self.assertGreater(usage.sample(psutil)['wolf_ram'],0)
        self.assertTrue(0 <= usage.sample(psutil)['wolf_cpu'] <= 100)

    def test_options(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder)
            hud = overlays.Manager(path)
            hud.configure({'gear':{'size':250,'alpha':60,'percent':97.5,'near':'#123456'}})
            self.assertEqual(overlays.Manager(path).configure()['gear'],dict(overlays.COLORS,**dict.fromkeys(overlays.GEAR_FIELDS,True),profiles={},on=False,background=True,size=180,alpha=60,percent=97.5,lead=5,style='classic',full_flash=False,flash_seconds=0,flash_ms=250,near='#123456'))


if __name__ == '__main__':
    unittest.main()
