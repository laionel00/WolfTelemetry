"""Windows smoke test. Uses Tk events and a temporary layout, never moves the system pointer."""
import ctypes
import tempfile
import tkinter as tk
from pathlib import Path
from unittest.mock import patch, Mock
import overlays
import wolf


def check(folder, dragging):
    settings = overlays.normalize({'locked':not dragging,'gear':{'on':True,'alpha':25,
                                  **dict.fromkeys(overlays.GEAR_FIELDS,dragging)}})
    settings['gear']['background'] = dragging
    settings['hide_paused'] = True
    pipe = Mock()
    pipe.poll.side_effect = iter([True]+[False]*200)
    pipe.recv.return_value = settings,False
    root = tk.Tk()
    passed = []
    def verify():
        try:
            window = root.winfo_children()[0]
            canvas = window.winfo_children()[0]
            if not dragging:
                assert str(window.attributes('-transparentcolor')) == '#010203'
            assert (window.winfo_width(),window.winfo_height()) == ((206,100) if dragging else (76,89))
            user = ctypes.windll.user32
            hwnd = user.GetParent(window.winfo_id())
            assert bool(user.GetWindowLongW(hwnd,-20)&32) == (not dragging)
            gdi = ctypes.windll.gdi32
            region = gdi.CreateRectRgn(0,0,0,0)
            assert user.GetWindowRgn(hwnd,region)>0
            assert not gdi.PtInRegion(region,0,0) and gdi.PtInRegion(region,50,50)
            gdi.DeleteObject(region)
            if dragging:
                canvas.event_generate('<ButtonPress-1>',x=30,y=25)
                canvas.event_generate('<B1-Motion>',x=300,y=200)
                root.update_idletasks()
                canvas.event_generate('<ButtonRelease-1>',x=30,y=25)
            actual = [canvas.winfo_rootx(),canvas.winfo_rooty()]
            saved = overlays.load(folder/'overlay_positions.json').get('gear')
            print('edit' if dragging else 'locked',actual,saved)
            assert actual == saved == [294,539]
            passed.append(True)
        finally:
            for timer in root.tk.call('after','info'):
                root.after_cancel(timer)
            root.destroy()
    monitor={'MultiStintState':'DRIVING'}
    def paused():
        passed.append(root.winfo_children()[0].state()=='withdrawn')
        monitor['MultiStintState']='DRIVING'
        sample['elapsed']+=1
    def freeze():
        sample['elapsed']+=.1
        monitor['MultiStintState']='PAUSED'
    root.after(160,freeze)
    root.after(340,paused)
    def enter_garage():
        sample['game']['scoring']['in_garage']=True
        settings['hide_paused']=False
    def exit_garage():
        passed.append(root.winfo_children()[0].state()=='withdrawn')
        sample['game']['scoring'].update(in_garage=False,in_pits=True)
        sample['elapsed']+=1
    root.after(530,enter_garage)
    root.after(720,exit_garage)
    root.after(950,verify)
    sample = wolf.mock(1)
    sample['game']['scoring'].update(rpm=6700,limit=7000,in_pits=False)
    with patch.object(overlays,'Rest',return_value=Mock(values={'monitor':monitor})), patch.object(tk,'Tk',return_value=root), patch('psutil.process_iter',return_value=[Mock(info={'name':'Le Mans Ultimate'})]), patch.object(wolf,'LiveReader') as reader:
        reader.return_value.read.return_value = sample
        overlays.run(pipe,folder)
    assert passed == [True, True, True], passed


def check_fuel(folder, locked, early=False):
    settings = overlays.normalize({'locked':locked,'fuel':dict(on=True,low_tank=True,
        early=early,tank_at=1,last=True,safety=.25,alpha=25)})
    pipe = Mock()
    pipe.poll.side_effect = iter([True]+[False]*300)
    pipe.recv.return_value = settings,False
    sample = wolf.mock(1)
    sample.update(fuel_l=11.4)
    if early:
        sample['game'].update(track_length_m=4000)
        sample['game']['scoring'].update(vehicle_class='LMP2',position=1,capacity=100,
            completed_laps=0,max_laps=10,lap_distance_m=3000)
    raw={'fuel':{'expectedUsage':{'fuelConsumption':7.6}}}
    root=tk.Tk()
    states=[]
    notices=[]
    def observe(next_fuel):
        canvas=root.winfo_children()[0].winfo_children()[0]
        notices.append(hasattr(canvas,'notice') and canvas.notice.master.state()=='normal')
        states.append(root.winfo_children()[0].state())
        if early and len(states)==2:
            sample['lap']+=1
            sample['game']['scoring']['completed_laps']+=1
        sample['fuel_l']=next_fuel
        sample['elapsed']+=.1
    def finish():
        observe(11.4)
        for timer in root.tk.call('after','info'):
            root.after_cancel(timer)
        root.destroy()
    if early:
        sample['fuel_l']=20
    for delay,value in zip((180,340,500), (19,18,17) if early else (7.6,6,11.4)):
        root.after(delay,observe,value)
    root.after(660,finish)
    strategy=overlays.Strategy()
    if early:
        strategy.observe(sample)
        strategy.laps.extend([(7.6,None,100)]*5)
    with patch.object(overlays,'Strategy',return_value=strategy), patch.object(overlays,'Rest',return_value=Mock(values=raw)), patch.object(tk,'Tk',return_value=root), patch('psutil.process_iter',return_value=[Mock(info={'name':'Le Mans Ultimate'})]), patch.object(wolf,'LiveReader') as reader:
        reader.return_value.read.return_value = sample
        overlays.run(pipe,folder)
    if early:
        assert notices==[True,True,False,False],notices
        assert states==['normal','normal','withdrawn','withdrawn'],states
        return
    assert notices==[False,False,True,False],notices
    print('fuel',locked,states)
    assert states==['withdrawn','normal','normal','withdrawn'],states


def check_radar_visibility(folder,locked):
    settings=overlays.normalize({"locked":locked,"radar":{"on":True,"nearby_only":True}})
    pipe=Mock()
    pipe.poll.side_effect=iter([True]+[False]*300)
    pipe.recv.return_value=settings,False
    sample=wolf.mock(1)
    sample["nearby"]=[]
    root=tk.Tk()
    states=[]
    def observe(cars):
        states.append(root.winfo_children()[0].state())
        sample["nearby"]=cars
        sample["elapsed"]+=.1
    root.after(180,observe,[dict(id=3,x=2,ahead=1,angle=0,vehicle_class="GT3")])
    root.after(370,observe,[])
    root.after(550,observe,[])
    def finish():
        for timer in root.tk.call('after','info'):
            root.after_cancel(timer)
        root.destroy()
    root.after(640,finish)
    with patch.object(overlays,'Rest',return_value=Mock(values={})), patch.object(tk,'Tk',return_value=root), patch('psutil.process_iter',return_value=[Mock(info={'name':'Le Mans Ultimate'})]), patch.object(wolf,'LiveReader') as reader:
        reader.return_value.read.return_value=sample
        overlays.run(pipe,folder)
    assert states==["withdrawn","normal","withdrawn"],states
    print("radar",states)


def check_radar():
    import time
    import radar
    from test_radar import car
    player=car(0)
    cars=[car(i+1,3*(i%5)-6,-5*(i//5)-2) for i in range(60)]
    opt=overlays.normalize({})['radar']
    sample=wolf.mock(1)
    root=tk.Tk()
    root.withdraw()
    try:
        canvas=tk.Canvas(root,width=236,height=240)
        for count in (6,60):
            grid=cars[:count]
            start=time.perf_counter()
            for i in range(150):
                sample['nearby']=radar.contacts(player,grid,20)
                overlays.draw(canvas,'radar',sample,[],None,{},True,opt)
            elapsed=(time.perf_counter()-start)*1000/150
            print(count,'cars,',len(sample['nearby']),'nearby,',round(elapsed,3),'ms per Tk update')
            assert len(canvas.find_all())>2*len(sample['nearby'])
    finally:
        root.destroy()


if __name__ == '__main__':
    check_radar()
    with tempfile.TemporaryDirectory() as tmp:
        check_radar_visibility(Path(tmp),True)
        check_radar_visibility(Path(tmp),False)
        check(Path(tmp),True)
        check(Path(tmp),False)

        check_fuel(Path(tmp),False)
        check_fuel(Path(tmp),True)
        check_fuel(Path(tmp),True,early=True)
