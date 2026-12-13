"""Wolf desktop HUD. One Tk process, one shared-memory reader."""
import ctypes
import json
import math
from fuel_strategy import Strategy, draw_fuel, show_fuel
from hud_metrics import CHANNELS, Reference, channels
import multiprocessing as mp
import os
import re
import threading
import time
from collections import deque
from urllib.request import urlopen

TITLES = dict(brakes="Freios · °C", damage="Integridade", engine="Motor · °C",
              gear="Marcha · km/h", lift="Alívio e rolagem", pedals="Pedais · %",
              delta="Δ velocidade · km/h", wheel="Volante", trace="Últimos 6 s",
              tyres="Pneus", weather="Tempo", fuel="Combustível")


class Usage:
    def __init__(self):
        self.previous = {}
        self.last = time.monotonic()

    def sample(self, ps):
        if ps is None:
            return dict(wolf_cpu=None, wolf_ram=None)
        parent = ps.Process()
        current = {}
        memory = 0
        for proc in [parent, *parent.children(recursive=True)]:
            try:
                key = proc.pid, proc.create_time()
                cpu = proc.cpu_times()
                mem = proc.memory_info()
                current[key] = cpu.user + cpu.system
                memory += getattr(mem, 'private', mem.rss)
            except ps.Error:
                continue
        now = time.monotonic()
        used = sum(max(0, v-self.previous.get(k, v)) for k,v in current.items())
        percent = 100*used/max(.001, now-self.last)/(ps.cpu_count() or 1)
        first = not self.previous
        self.previous, self.last = current, now
        return dict(wolf_cpu=None if first else min(100, percent),
                    wolf_ram=100*memory/ps.virtual_memory().total)


def save(path, data):
    path.parent.mkdir(exist_ok=True, parents=True)
    tmp = path.with_suffix('.tmp')
    tmp.write_text(json.dumps(data), encoding='utf8')
    tmp.replace(path)


def load(path):
    try:
        data = json.loads(path.read_text(encoding='utf8'))
        return data if isinstance(data, dict) else {}
    except (ValueError, OSError):
        return {}


COLORS = dict(normal='#389aff', near='#37e579', change='#ff344e', cut='#bc79ff')


GEAR_FIELDS = ('show_speed','show_rpm','show_target','show_bar')


BRAKE_LIMITS = dict(low=250,ideal_low=350,ideal_high=600,high=690)
BRAKE_COLORS = dict(cold='#378bff',warm='#55dfcd',ideal='#79e552',hot='#ffb342',over='#f13949')


def brake_color(value,opt):
    if value < opt['low']:
        return opt['cold']
    if value < opt['ideal_low']:
        return opt['warm']
    if value <= opt['ideal_high']:
        return opt['ideal']
    return opt['hot'] if value <= opt['high'] else opt['over']


def text_on(color):
    rgb = [int(color[i:i+2],16)/255 for i in (1,3,5)]
    linear = [v/12.92 if v<=.04045 else ((v+.055)/1.055)**2.4 for v in rgb]
    return '#000000' if sum(x*y for x,y in zip(linear,(.2126,.7152,.0722)))>.179 else '#ffffff'


TYRE_LIMITS = dict(cold_end=55,cool_end=69,ready_end=74,ideal_end=85,warm_end=90)
TYRE_COLORS = dict(cold='#398bff',cool='#38d8be',ready='#c4ea49',ideal='#57df62',
                   warm='#e4ab35',hot='#f24251')
ENGINE_LIMITS = dict(oil_min=80,oil_max=105,water_min=80,water_max=100)
ENGINE_COLORS = dict(cold='#61baff',ideal='#5ce69b',hot='#ff6374')


def thermal_options(data,key):
    tyres = key=='tyres'
    limits = TYRE_LIMITS if tyres else ENGINE_LIMITS
    colors = TYRE_COLORS if tyres else ENGINE_COLORS
    raw = data.get(key) if isinstance(data.get(key),dict) else {}
    values = {k:int(raw.get(k,v)) for k,v in limits.items()}
    nums = list(values.values())
    pairs = zip(nums,nums[1:]) if tyres else zip(nums[::2],nums[1::2])
    if min(nums)<0 or max(nums)>300 or any(a>=b for a,b in pairs):
        values = limits.copy()
    for k,v in colors.items():
        color = str(raw.get(k,''))
        values[k] = color if re.fullmatch('#[0-9a-fA-F]{6}',color) else v
    mode = raw.get('trend')
    hidden = not raw.get('rates',True) and not raw.get('lap_delta',False)
    values['trend'] = mode if mode in ('both','lap','second','off') else ('off' if hidden else 'both')
    if tyres:
        values['advanced'] = bool(raw.get('advanced',False))
    values['stable'] = max(0,min(5,float(raw.get('stable',.2))))
    return values


def thermal_color(key,value,opt):
    if key=='tyres':
        for field,color in zip(TYRE_LIMITS,TYRE_COLORS):
            if round(value)<=opt[field]:
                return opt[color]
        return opt['hot']
    if round(value,1)<opt[key+'_min']:
        return opt['cold']
    return opt['hot'] if round(value,1)>opt[key+'_max'] else opt['ideal']


def compound_badges(sc):
    codes = ('S','M','H','W')
    names = sc.get('compounds',[])
    types = sc.get('compound_types',[])
    badges = []
    for axle in range(2):
        name = names[axle].strip().upper() if axle<len(names) else ''
        code = next((k for k in codes if name.startswith(k)),None)
        idx = types[2*axle] if len(types)>2*axle else -1
        badges.append(code or (codes[idx] if 0<=idx<4 else '—'))
    return tuple(badges)


class TemperatureHistory:
    def __init__(self):
        self.identity = self.last = self.lap = self.crossing = None
        self.samples = deque()

    def update(self,s,temps,badges=()):
        now,lap = s['elapsed'],s['lap']
        identity = (s['track'],s['car'],s['game']['session'],badges)
        if (identity!=self.identity or now<self.last or now-self.last>2
                or lap<self.lap or lap>self.lap+1):
            self.samples.clear()
            self.identity = identity
            self.crossing = None
            self.lap = lap
            self.delta = [None]*len(temps)
        if lap!=self.lap:
            if self.crossing is not None:
                self.delta = [a-b if a is not None and b is not None else None
                              for a,b in zip(temps,self.crossing)]
            self.crossing = temps
            self.lap = lap
        self.last = now
        if not self.samples or now>self.samples[-1][0]:
            self.samples.append((now,temps))
        while len(self.samples)>1 and self.samples[1][0]<=now-1:
            self.samples.popleft()
        stamp,prev = self.samples[0]
        return [(a-b)/(now-stamp) if now-stamp>=.999 and a is not None and b is not None else None
                for a,b in zip(temps,prev)]


def trend_modes(opt):
    mode = opt['trend']
    return ('second','lap') if mode=='both' else () if mode=='off' else (mode,)


def temperature_trend(opt,stats,rates,i,mode):
    per_lap = mode=='lap'
    change = stats.delta[i] if per_lap else rates[i]
    if change is None:
        return '—','#93b1c9'
    if per_lap:
        if abs(round(change,1)) <= opt['stable']:
            return 'Estável','#bdd2df'
        number = f'{abs(change):.1f}'
    else:
        if abs(change)<.0005:
            return 'Estável','#bdd2df'
        number = '<0,01' if abs(change)<.01 else f'{abs(change):.2f}'.replace('.',',')
    if change>0:
        return f'▲ +{number}°' if not number.startswith('<') else f'▲ {number}°','#ffac4b'
    return f'▼ -{number}°' if not number.startswith('<') else f'▼ {number}°','#63c7ff'


class BrakeHistory:
    def __init__(self):
        self.identity = self.last = self.release = None
        self.active = False
        self.previous = self.trend = self.average = self.peak = None

    def update(self,s,temps):
        now = s['elapsed']
        identity = (s['track'],s['car'],s['game']['session'])
        if identity!=self.identity or now<self.last or now-self.last>3:
            self.__init__()
            self.identity = identity
            self.previous = now,temps
            self.trend = ['–']*4
            self.last = now
        dt = now-self.last
        self.last = now
        stamp,prev = self.previous
        if now-stamp>=.25:
            self.trend = ['↑' if t-p>.4 else '↓' if p-t>.4 else '–' for t,p in zip(temps,prev)]
            self.previous = now,temps
        if s['brake']>=.03:
            if not self.active:
                self.average = list(temps)
                self.peak = list(temps)
            self.active = True
            self.release = None
        elif self.active and s['brake']<=.01:
            if self.release is None:
                self.release = now
            self.active = now-self.release<=.5
        if self.active:
            weight = 1-math.exp(-dt/1.0)
            for i,t in enumerate(temps):
                self.average[i] += weight*(t-self.average[i])
                self.peak[i] = max(t,self.peak[i])


WEATHER_FIELDS = ('now','forecast','air','rain','track','wet','grip')


def weather_height(opt):
    slots = opt['now'] or opt['forecast']
    return 14+(60+19*opt['air']+17*opt['rain'] if slots else 0)+28*bool(opt['track'] or opt['wet'])+26*opt['grip']


def panel_size(key, opt):
    if key=='fuel':
        return 364,264
    if key=='delta' and opt['display']!='both':
        return 206,68
    if key=='weather':
        return 300,weather_height(opt)
    if key=='tyres' and opt.get('advanced'):
        return 480,218
    if key=='tyres':
        return 206,100+36*len(trend_modes(opt))
    if key=='engine':
        return 156+88*len(trend_modes(opt)),100
    if key=='brakes':
        return 206,134 if opt['stats'] else 100
    if key == 'trace':
        return opt['width'], max(125,12+15*len(opt['channels']))
    if key == 'pedals':
        return (opt['width'],100) if not opt['vertical'] else (opt['width'],160)
    if key == 'wheel' and not opt['degrees']:
        return 96,96
    if key != 'gear':
        return 206,100
    wide = any(opt[field] for field in GEAR_FIELDS[:3])
    return (206 if wide else 76), (100 if opt['show_bar'] else 89)


def normalize(data):
    pinned = bool(data.get('pinned',False))
    result = dict(locked=pinned or bool(data.get('locked',True)), pinned=pinned,
                  hide_paused=bool(data.get('hide_paused',False)))
    for key in TITLES:
        item = data.get(key)
        item = item if isinstance(item, dict) else {}
        result[key] = dict(on=bool(item.get('on')),
                           size=max(60,min(180,int(item.get('size',100)))),
                           alpha=max(25,min(100,int(item.get('alpha',92)))))
    weather = data.get('weather') if isinstance(data.get('weather'),dict) else {}
    result['weather'].update({k:bool(weather.get(k,True)) for k in WEATHER_FIELDS})
    if not any(result['weather'][k] for k in ('now','forecast','track','wet','grip')):
        result['weather']['now'] = True
    fuel = data.get('fuel') if isinstance(data.get('fuel'),dict) else {}
    for flag,limit in [('near_end','end_at'),('low_tank','tank_at')]:
        result['fuel'][flag]=bool(fuel.get(flag,False))
        result['fuel'][limit]=max(0.01,float(fuel.get(limit,3)))
    result['fuel'].update(use_leader=bool(fuel.get('use_leader',True)),
                          fuel_only=bool(fuel.get('fuel_only',False)))
    result['fuel'].update(last=bool(fuel.get('last')),safety=max(0.0,float(fuel.get('safety') or 0)))
    for key in ('tyres','engine'):
        result[key].update(thermal_options(data,key))
    brakes = data.get('brakes') if isinstance(data.get('brakes'),dict) else {}
    limits = {k:int(brakes.get(k,v)) for k,v in BRAKE_LIMITS.items()}
    values = list(limits.values())
    if not (0<=values[0]<values[1]<values[2]<values[3]<=2000):
        limits = BRAKE_LIMITS
    result['brakes'].update(limits,stats=bool(brakes.get('stats',True)))
    for k,v in BRAKE_COLORS.items():
        color = str(brakes.get(k,''))
        result['brakes'][k] = color if re.fullmatch('#[0-9a-fA-F]{6}',color) else v
    for key in ('pedals','trace','wheel','delta'):
        raw = data.get(key) if isinstance(data.get(key),dict) else {}
        if key=='trace':
            selected = raw.get('channels',['brake','throttle','abs','tc'])
            enabled = list(dict.fromkeys(k for k in selected if k in CHANNELS)) if isinstance(selected,list) else []
            result[key].update(seconds=max(2,min(60,int(raw.get('seconds',6)))),
                               width=max(206,min(960,int(raw.get('width',360)))),
                               abs_ms=max(0,min(300,int(raw.get('abs_ms',50)))),
                               abs_brake=max(0,min(100,int(raw.get('abs_brake',0)))),
                               channels=enabled or ['brake','throttle'])
        if key=='pedals':
            result[key].update(vertical=bool(raw.get('vertical')),width=max(150,min(600,int(raw.get('width',206)))))
        if key=='wheel':
            result[key].update(span=max(90,min(2160,int(raw.get('span',720)))),degrees=bool(raw.get('degrees',True)),alerts=bool(raw.get('alerts',True)))
        if key=='delta':
            display = raw.get('display')
            result[key]['display'] = display if display in ('time','speed') else 'both'
            result[key].update(scope='history' if raw.get('scope')=='history' else 'session')
    gear = data.get('gear') if isinstance(data.get('gear'),dict) else {}
    rpm = int(gear.get('shift') or 0)
    pct = gear.get('percent', rpm if 0 < rpm <= 100 else 98)
    result['gear'].update(percent=max(1,min(100,float(pct))),
                          lead=max(1,min(20,float(gear.get('lead',5)))))
    profiles = result['gear']['profiles'] = {}
    raw = gear.get('profiles',{})
    if isinstance(raw,dict):
        for model,profile in raw.items():
            if not model or not isinstance(profile,dict):
                continue
            values = profile.get('rpm')
            if isinstance(values,list) and 1 <= len(values) <= 15 and all(
                    type(v) is int and 1 <= v <= 50000 for v in values):
                profiles[model] = dict(advanced=bool(profile.get('advanced')),rpm=values.copy())
    for field in GEAR_FIELDS:
        result['gear'][field] = bool(gear.get(field,True))
    for field,default in COLORS.items():
        color = str(gear.get(field,''))
        result['gear'][field] = color if re.fullmatch('#[0-9a-fA-F]{6}',color) else default
    return result


class Manager:
    def __init__(self, folder):
        self.path = folder/'overlays.json'
        self.lock = threading.Lock()
        self.process = None
        try:
            self.config = normalize(load(self.path))
        except (TypeError, ValueError):
            self.config = normalize({})

    def configure(self, settings=None):
        with self.lock:
            reset = False
            if settings is None and self.process and self.process.is_alive():
                return self.config
            if settings is not None:
                reset = bool(settings.get('reset')) and not self.config.get('pinned') and not settings.get('pinned')
                config = normalize(settings)
                save(self.path, config)
                self.config = config
            if not any(self.config[k]['on'] for k in TITLES):
                self.close()
                if reset:
                    save(self.path.parent/'overlay_positions.json', {})
            else:
                if not self.process or not self.process.is_alive():
                    reader, self.writer = mp.Pipe(False)
                    self.process = mp.Process(target=run, args=(reader, self.path.parent), daemon=True)
                    self.process.start()
                    reader.close()
                self.writer.send((self.config, reset))
            return self.config

    def close(self):
        if self.process:
            self.writer.close()
            self.process.join(2)
            if self.process.is_alive():
                self.process.terminate()
                self.process.join(1)
            self.process = None


def forecast(data, session):
    group = 'RACE' if session >= 10 else 'QUALIFY' if 5 <= session <= 8 else 'PRACTICE'
    nodes = data.get(group, {})
    values = []
    for key in ('START','NODE_25','NODE_50','NODE_75','FINISH'):
        node = nodes[key]
        temp = float(node['WNV_TEMPERATURE']['currentValue'])
        rain = float(node['WNV_RAIN_CHANCE']['currentValue'])
        values.append((temp, rain))
    return values


class Rest:
    def __init__(self):
        self.enabled = set()
        self.values = {}
        threading.Thread(target=self.poll, daemon=True).start()

    def poll(self):
        port = int(os.environ.get('WOLF_LMU_REST_PORT','6397'))
        from lmu_rest import SetupRestReader
        from dynamics import steering_range
        setup = SetupRestReader(port=port,interval=5)
        paths = {'monitor':'sessions/GetGameState','fuel':'garage/UIScreen/TireManagement','weather':'sessions/weather','damage':'garage/UIScreen/RepairAndRefuel'}
        due = dict.fromkeys(paths,0)
        while True:
            if 'wheel' in self.enabled:
                payload = setup.poll()
                if payload:
                    self.values['wheel'] = steering_range(payload['settings'])
                elif setup.last_error:
                    self.values.pop('wheel',None)
            else:
                self.values.pop('wheel',None)
            for key,path in paths.items():
                if key not in self.enabled:
                    self.values.pop(key,None)
                    due[key] = 0
                elif time.monotonic() >= due[key]:
                    try:
                        with urlopen(f'http://127.0.0.1:{port}/rest/{path}',timeout=.55) as response:
                            payload = json.load(response)
                            self.values[key] = {'expectedUsage':payload.get('expectedUsage')} if key=='fuel' else payload
                    except (OSError,ValueError):
                        self.values.pop(key,None)
                    due[key] = time.monotonic() + {'weather':10,'monitor':.5}.get(key,1)
            time.sleep(.3)


class SignalFilter:
    def __init__(self):
        self.stamp = self.started = self.changed = None

    def update(self, sample, now, options):
        stamp = sample['elapsed']
        if stamp != self.stamp or self.changed is None:
            self.stamp,self.changed = stamp,now
        paused = sample['game'].get('game_phase')==9 or now-self.changed>=.45
        if paused or not sample['abs_active'] or sample['brake']*100 < options['abs_brake']:
            self.started = None
        elif self.started is None:
            self.started = stamp
        sample['abs_active'] = self.started is not None and (stamp-self.started)*1000+.001 >= options['abs_ms']
        return paused


def steering_angle(sample, options, rest):
    sc = sample['game']['scoring']
    if sc.get('angle') is not None:
        return sc['angle']
    span = rest.get('wheel') or sc.get('visual_span')
    if not span or not 90 <= span <= 2160:
        span = options['span']
    return sample['steering']*span/2


def garage_hidden(sample,monitor=None):
    if not sample:
        return True
    sc = sample['game']['scoring']
    in_monitor = isinstance(monitor,dict) and monitor.get('inMonitor') is True
    return in_monitor or sc.get('in_garage',False) or not sc.get('realtime',True)


def run(pipe, folder):
    import tkinter as tk
    import wolf
    import psutil
    root = tk.Tk()
    root.withdraw()
    debug_path = folder/'logs'/'overlay-debug.log'
    debug_path.parent.mkdir(parents=True, exist_ok=True)
    def debug(message):
        with debug_path.open('a', encoding='utf8') as log:
            log.write(message+'\n')
    debug('started')
    user = ctypes.windll.user32
    layout = folder/'overlay_positions.json'
    positions = load(layout)
    windows = {}
    config = {}
    rest = Rest()
    history = deque(maxlen=3700)
    reference = Reference(folder/'wolf_telemetry.db')
    reader = None
    check = 0
    drag = {}
    strategy = Strategy()
    wear_history = WearHistory()
    thermal = {k:TemperatureHistory() for k in ('tyres','engine')}
    signals = SignalFilter()
    last_sample = None
    last_seen = 0

    def move(key,x,y):
        canvas = windows[key]
        w,h = int(canvas['width']), int(canvas['height'])
        left,top,width,height = [user.GetSystemMetrics(i) for i in range(76,80)]
        x = max(left,min(x,left+width-w))
        y = max(top,min(y,top+height-h))
        # Keep Tk's geometry in sync across remapping and negative monitor origins.
        canvas.master.geometry(f'{w}x{h}+{x}+{y}')
        positions[key] = [x,y]

    def press(e):
        if not config['locked']:
            e.widget.grab_set()
            drag.update(x=e.x_root-e.widget.winfo_rootx(),
                        y=e.y_root-e.widget.winfo_rooty())

    def motion(e,key):
        if drag and not config['locked']:
            move(key,e.x_root-drag['x'],e.y_root-drag['y'])

    def release(e,key):
        if drag:
            motion(e,key)
            e.widget.grab_release()
            drag.clear()
            save(layout,positions)

    def apply(reset,previous):
        drag.clear()
        if reset:
            positions.clear()
            save(layout,positions)
        for key in list(windows):
            if reset or not config[key]['on'] or previous.get(key)!=config[key] or previous.get('locked')!=config['locked']:
                windows.pop(key).master.destroy()
        for i,key in enumerate(TITLES):
            opt = config[key]
            if not opt['on'] or key in windows:
                continue
            win = tk.Toplevel(root)
            win.withdraw()
            win.configure(bg='#091623')
            win.overrideredirect(True)
            win.attributes('-topmost',True,'-alpha',opt['alpha']/100)
            scale = opt['size']/100
            w,h = (round(v*scale) for v in panel_size(key,opt))
            canvas = tk.Canvas(win,width=w,height=h,bg='#091623',highlightthickness=0)
            if key=='fuel':
                canvas.strategy = strategy
            if key in thermal:
                canvas.thermal = thermal[key]
            if key=='tyres':
                canvas.wear_history = wear_history
            canvas.pack()
            windows[key] = canvas
            rows = max(1,(root.winfo_screenheight()-80)//108)
            move(key,*positions.get(key,(24+i//rows*214,40+i%rows*108)))
            canvas.configure(cursor='' if config['locked'] else 'fleur')
            canvas.bind('<Button-1>',press)
            canvas.bind('<B1-Motion>',lambda e,k=key:motion(e,k))
            canvas.bind('<ButtonRelease-1>',lambda e,k=key:release(e,k))

    def reveal(canvas,key_visible):
        win = canvas.master
        w,h = int(canvas['width']),int(canvas['height'])
        win.attributes('-alpha',0.0)
        win.deiconify()
        win.update_idletasks()
        hwnd = user.GetParent(win.winfo_id())
        style = user.GetWindowLongW(hwnd,-20) | 0x80000 | 0x80
        user.SetWindowLongW(hwnd,-20,style | 0x08000020 if config['locked'] else style & ~0x08000020)
        gdi = ctypes.windll.gdi32
        gdi.CreateRoundRectRgn.restype = ctypes.c_void_p
        diameter = round(30*config[key_visible]['size']/100)
        region = ctypes.c_void_p(gdi.CreateRoundRectRgn(0,0,w+1,h+1,diameter,diameter))
        # Windows owns the region after a successful call.
        if region and not user.SetWindowRgn(hwnd,region,True):
            gdi.DeleteObject(region)
        win.attributes('-alpha',config[key_visible]['alpha']/100)

    def tick():
        nonlocal config, reader, check, reference, last_sample, last_seen, signals
        try:
            while pipe.poll():
                previous = config
                config,reset = pipe.recv()
                debug('config received')
                apply(reset,previous)
                debug('apply completed')
        except (EOFError,OSError):
            root.destroy()
            return
        now = time.monotonic()
        if now >= check:
            check = now+2
            running = any('le mans ultimate' in (p.info['name'] or '').lower()
                          for p in psutil.process_iter(['name']))
            if not running and reader:
                reader.map.close()
                reader = None
                reference = Reference(folder/'wolf_telemetry.db')
            if running and not reader:
                try:
                    reader = wolf.LiveReader()
                except OSError:
                    pass
        sample = reader.read(hud=True) if reader else None
        paused = False
        if sample and config:
            paused = signals.update(sample,now,config['trace'])
            last_sample,last_seen = sample,now
        elif reader and last_sample and now-last_seen < .2:
            return root.after(16,tick)
        else:
            signals = SignalFilter()
            last_sample = None
        garage = bool(reader) and garage_hidden(sample,rest.values.get('monitor'))
        rest.enabled = (set() if garage else set(windows)) | {'monitor'} if sample else set()
        if 'weather' in windows and not config['weather']['forecast']:
            rest.enabled.discard('weather')
        if sample and sample['game']['scoring'].get('angle') is not None:
            rest.enabled.discard('wheel')
        if garage or (config.get('hide_paused') and paused):
            if garage:
                strategy.clean = False
                history.clear()
            for c in windows.values():
                if c.master.state()!='withdrawn':
                    c.master.withdraw()
            return root.after(75,tick)
        delta = None
        if sample and 'delta' in windows:
            delta = reference.update(sample,config['delta']['scope'])
        if sample and 'trace' in windows:
            history.append((now,channels(sample)))
            while history and history[0][0]<now-config['trace']['seconds']:
                history.popleft()
        else:
            history.clear()
        for key,c in windows.items():
            visible = sample or not config['locked']
            if key=='fuel' and sample:
                strategy.observe(sample)
                c.plan = strategy.calculate(sample,rest.values.get('fuel'),config[key])
                visible = show_fuel(c.plan,config[key])
            if visible:
                try:
                    draw(c,key,sample,history,delta,rest.values,config['locked'],config[key])
                except (ValueError,TypeError,KeyError,AttributeError,OverflowError,IndexError):
                    draw(c,key,None,history,None,{},config['locked'],config[key])
                if c.master.state()=='withdrawn':
                    reveal(c,key)
                    debug('revealed '+key)
            elif c.master.state()!='withdrawn':
                c.master.withdraw()
        spent = (time.monotonic()-now)*1000
        root.after(max(1,round(1000/60-spent)) if sample else 350,tick)

    root.after(0,tick)
    timer = ctypes.windll.winmm
    active = timer.timeBeginPeriod(1)==0
    try:
        root.mainloop()
    finally:
        if active:
            timer.timeEndPeriod(1)

def gear_target(sc, gear, opt):
    limit = sc.get('limit') or 0
    profile = opt.get('profiles',{}).get(sc.get('model'),{})
    if (profile.get('advanced') and 0 < gear <= len(profile['rpm'])
            and gear < (sc.get('max_gears') or 99)):
        return min(profile['rpm'][gear-1],round(limit)) if limit > 0 else 0
    return round(limit*opt['percent']/100) if limit > 0 else 0


def shift_light(sc, gear, opt, now, hold_until=0):
    limit = sc.get('limit') or 0
    target = gear_target(sc,gear,opt)
    rpm = sc.get('rpm') or 0
    state = 'normal'
    if gear > 0 and limit > 0 and rpm >= limit:
        hold_until = now + .4
    if gear > 0 and now < hold_until:
        state = 'cut'
    elif 0 < gear < (sc.get('max_gears') or 99) and target:
        if rpm >= target:
            state = 'change'
        elif rpm >= target - (limit or target)*opt['lead']/100 and rpm > 0:
            state = 'near'
    return target, state, hold_until


def draw(c,key,s,history,delta,rest,locked,options=None):
    c.delete('all')
    opt = options or normalize({})[key]
    width,height = panel_size(key,opt)
    compact = width == 76
    z = int(c['width'])/width
    mint,red,white,dim = '#36e1b5','#ff6076','#eff8ff','#93b1c9'
    def label(x,y,text,size=15,color=white):
        c.create_text(x*z,y*z,text=text,fill=color,font=('Consolas',-round(size*z),'bold'))
    def box(x,y,w,h,color):
        c.create_rectangle(x*z,y*z,(x+w)*z,(y+h)*z,fill=color,width=0)
    if not locked or key!='wheel' or opt['degrees']:
        box(0,0,width,2,mint if locked else '#ffc556')
    if s and (key in ('weather','fuel') or (key=='tyres' and opt.get('advanced'))):
        pass
    elif key in ('tyres','engine') and s:
        modes = trend_modes(opt)
        if key=='engine':
            label(80,14,'Motor · °C',13,dim)
            for j,mode in enumerate(modes):
                label(194+88*j,14,'Agora °C/s' if mode=='second' else 'Últ. volta',12,dim)
        else:
            label(103,14,'Pneus',13,dim)
    elif key not in ('gear','wheel','trace','delta') or not s:
        label(width/2,14,'Marcha' if compact else TITLES[key],13,dim)
    if not locked and not compact:
        label(12,13,'✥',14,'#ffc556')
    if not s:
        label(width/2,53,'Sem LMU' if compact else 'Aguardando LMU',14)
        return
    game = s['game']
    sc = game['scoring']
    t,b = s['throttle'],s['brake']
    if key=='brakes':
        temps = [w['brake_c']-273.15 for w in s['wheels'].values()]
        stats = c.__dict__.setdefault('braking',BrakeHistory())
        stats.update(s,temps)
        h = 49 if opt['stats'] else 32
        for i,t in enumerate(temps):
            x,y = 7+i%2*98,25+i//2*(h+4)
            if t<=-270:
                label(x+47,y+h/2,'—',20,dim)
                continue
            color = brake_color(round(t),opt)
            ink = text_on(color)
            box(x,y,94,h,color)
            label(x+40,y+16,f'{t:.0f}°',21,ink)
            label(x+80,y+16,stats.trend[i],18,ink)
            if opt['stats']:
                avg = f'{stats.average[i]:.0f}' if stats.average else '—'
                peak = f'{stats.peak[i]:.0f}' if stats.peak else '—'
                label(x+47,y+37,f'Ø{avg} ▲{peak}',12,ink)
    elif key=='tyres':
        badges = compound_badges(sc)
        temps = [w['carcass_c'] if w['carcass_c'] is not None and w['carcass_c']>-270 else None
                 for w in s['wheels'].values()]
        history_temp = c.__dict__.setdefault('thermal',TemperatureHistory())
        rates = history_temp.update(s,temps,badges)
        wear = c.__dict__.setdefault('wear_history',WearHistory())
        wear.update(s,badges)
        if opt.get('advanced'):
            draw_tyres(c,z,s,opt,temps,badges,history_temp,rates,wear,label,box)
            return
        h = 32+18*len(modes)
        for i,value in enumerate(temps):
            x,y = 7+i%2*108,25+i//2*(h+4)
            if i%2==0:
                code = badges[i//2]
                bg = {'S':'#ff5b61','M':'#ffd148','H':'#f5f6ff','W':'#63b8ff'}.get(code,dim)
                box(93,y+5,20,22,bg)
                label(103,y+16,code,15,'#08131c')
            if value is None:
                label(x+42,y+h/2,'—',21,dim)
                continue
            color = thermal_color('tyres',value,opt)
            box(x,y,84,h,color)
            label(x+42,y+16,f'{value:.0f}°',22,text_on(color))
            for j,mode in enumerate(modes):
                row_y = y+38+18*j
                box(x+3,row_y-8,78,17,'#0d1c29')
                text,tint = temperature_trend(opt,history_temp,rates,i,mode)
                label(x+42,row_y,text,12,tint)
                if i%2==0:
                    label(103,row_y,'/s' if mode=='second' else 'VOL',10,dim)
    elif key=='gear':
        gear = s['gear']
        now = time.monotonic()
        identity = (s.get('car'),gear,sc.get('limit'))
        hold = c.__dict__.get('hold_until',0) if c.__dict__.get('last_gear') == identity else 0
        target,state,c.hold_until = shift_light(sc,gear,opt,now,hold)
        c.last_gear = identity
        color = opt[state]
        flash = state == 'change' and int(now*4)%2 == 0
        rpm,limit = sc.get('rpm'),sc.get('limit')
        model = (sc.get('model') or s.get('car') or 'Carro não identificado').strip()
        if compact and len(model)>10:
            model = model.split()[0]
        chars = 10 if compact else 30
        if len(model)>chars:
            model = model[:chars-1]+'…'
        font_size = min(14,round((94 if compact else 270)/max(1,len(model))))
        label(width/2,12,model,font_size,mint)
        if not compact and sc.get('speed_limiter'):
            label(width-29,27,'LIMITADOR',10,red)
        c.create_oval(10*z,25*z,67*z,82*z,outline=color,width=(7 if flash else 4)*z,
                      fill='#091623')
        label(39,53,{-1:'R',0:'N'}.get(gear,gear),40)
        rows = [field for field in GEAR_FIELDS[:3] if opt[field]]
        y = 53 - (sum(28 if field=='show_speed' else 19 for field in rows)/2)
        for field in rows:
            if field == 'show_speed':
                label(119,y+14,round(s['speed_kmh']),29)
                label(173,y+17,'km/h',12,dim)
                y += 28
            elif field == 'show_rpm':
                current = f'{rpm:.0f} RPM' if rpm is not None else '— RPM'
                if limit and limit>0 and rpm is not None:
                    current += f' {100*rpm/limit:.1f}%'
                label(136,y+10,current,13,color)
                y += 19
            else:
                goal = f'{target}' if target else '—'
                pct = round(100*target/limit,1) if limit and limit>0 else opt['percent']
                label(136,y+10,f"Troca {pct:g}% · {goal}",12,white)
                y += 19
        if opt['show_bar']:
            length = width-24
            box(12,89,length,5,'#203548')
            full = limit or target
            if full and full>0:
                box(12,89,length*max(0,min(1,(rpm or 0)/full)),5,color)
                if 0 < target <= full:
                    box(11+length*target/full,87,2,9,white)
    elif key=='engine':
        temps = [game['oil_temp_c'],game['water_temp_c']]
        stats = c.__dict__.setdefault('thermal',TemperatureHistory())
        rates = stats.update(s,temps)
        for i,(name,field) in enumerate([('ÓLEO','oil'),('ÁGUA','water')]):
            value,y = temps[i],42+i*34
            box(6,y-15,width-12,30,'#142637')
            label(32,y,name,14,dim)
            if value is None:
                label(101,y,'—',19,dim)
                continue
            color = thermal_color(field,value,opt)
            label(101,y,f'{value:.1f}°',20,color)
            for j,mode in enumerate(modes):
                text,tint = temperature_trend(opt,stats,rates,i,mode)
                label(194+88*j,y,text,14,tint)
    elif key=='pedals':
        for i,(name,v,color) in enumerate([('F',b,red),('A',t,mint)]):
            if opt['vertical']:
                x = width*(.25+.5*i)
                label(x,36,name,15,color)
                box(x-width*.15,49,width*.3,78,'#213448')
                box(x-width*.15,127-78*v,width*.3,78*v,color)
                label(x,143,round(100*v),18)
            else:
                y = 40+i*34
                label(15,y,name,16,color)
                box(30,y-7,width-89,14,'#213448')
                box(30,y-7,(width-89)*v,14,color)
                label(width-30,y,round(100*v),20)
    elif key=='wheel':
        angle = steering_angle(s,opt,rest)
        x,y = 48,48
        a = math.radians(angle)
        alerts = []
        if opt['alerts']:
            now = time.monotonic()
            timers = c.__dict__.setdefault('alert_times',{})
            for tag,on,tint in [('TC',s['tc_active'],mint),('ABS',s['abs_active'],'#ffbe42'),
                                ('SLIP',sc.get('slide',0)>9 or sc.get('slip',0)>.18 or sc.get('lock',0)>.3,red)]:
                if on:
                    timers[tag]=now+.22
                if timers.get(tag,0)>now:
                    alerts.append((tag,tint))
        rim = alerts[-1][1] if alerts else white
        c.create_oval(9*z,9*z,87*z,87*z,outline=rim,width=6*z)
        for offset in (0,math.pi/2,math.pi,3*math.pi/2):
            dx,dy = math.sin(a+offset),-math.cos(a+offset)
            start = 32 if not offset else 0
            c.create_line((x+start*dx)*z,(y+start*dy)*z,(x+40*dx)*z,(y+40*dy)*z,
                          fill=mint if not offset else '#829ab2',width=6*z)
        if opt['degrees']:
            label(147,43 if alerts else 49,f'{angle:+.0f}°',22)
        for i,(tag,tint) in enumerate(alerts):
            if opt['degrees']:
                label(148+(i-(len(alerts)-1)/2)*35,72,tag,13,tint)
            else:
                label(48,48+(i-(len(alerts)-1)/2)*14,tag,13,tint)
    elif key=='trace':
        draw_trace(c,z,width,height,opt,history)
    elif key=='delta':
        label(103,14,'Melhor · '+('histórico' if opt['scope']=='history' else 'sessão'),13,dim)
        if delta is None:
            label(103,44 if height==68 else 56,'Sem referência',15,dim)
        else:
            seconds,kmh = delta
            for mode,val,digits,unit,y,sign in [('speed',kmh,1,'km/h',43,1),('time',seconds,3,'s',77,-1)]:
                if opt['display'] not in ('both',mode):
                    continue
                if opt['display']==mode:
                    y=44
                value = round(val,digits) or 0.
                color = '#a3aab3' if value==0 else mint if sign*value>0 else red
                label(103,y,f'{value:+.{digits}f} {unit}',24,color)
    elif key=='lift':
        coast = t<.03 and b<.03 and s['speed_kmh']>5
        for i in range(10):
            box(9+19*i,32,15,17,mint if coast else '#243b50')
        label(103,72,'ROLANDO' if coast else 'FREIO' if b>.03 else 'ACELERANDO' if t>.03 else 'PARADO')
        label(22,73,'TC' if s['tc_active'] else '',12,mint)
        label(185,73,'ABS' if s['abs_active'] else '',12,red)
    elif key=='damage':
        wear = rest.get(key,{}).get('wearables',{})
        aero = wear.get('body',{}).get('aero',-1)
        susp = max(wear.get('suspension',[]) or [-1])
        tyre = 0 if sc['flat'] else min(w['wear_fraction'] for w in s['wheels'].values())
        for i,(name,value) in enumerate([('Aero',1-aero),('Lataria',sc['body']),('Susp.',1-susp),('Pneus',tyre)]):
            label(51,32+i*18,name,14,dim)
            label(149,32+i*18,f'{value:.0%}' if 0<=value<=1 else '—',16,mint)
    elif key=='weather':
        draw_weather(c,z,game,rest.get('weather'),opt,label,box)
    elif key=='fuel':
        strategy = c.__dict__.get('strategy')
        if strategy is None:
            strategy = c.strategy = Strategy()
        plan = c.__dict__.get('plan')
        if plan is None:
            strategy.observe(s)
            plan = strategy.calculate(s,rest.get('fuel'),opt)
        draw_fuel(plan,s,label,box)


TRACE_LABELS = ('ABS','TC','Freio','Acel.','Slip','Lock','Emb.','FFB','Dir.','km/h','Δ ang.')
TRACE_COLORS = ('#ffcf56','#60bcff','#ff566d','#3de0a1','#ff9849','#ff729d',
                '#a6b8ff','#ceb5ff','#53caff','#ecf5ff','#ffe698')


def draw_trace(c,z,width,height,opt,history):
    seconds = opt['seconds']
    keys = opt['channels']
    left, right, top, bottom = 53,width-10,23,height-10
    span = right-left
    c.create_text((left+right)*z/2,12*z,text=f'Histórico · {seconds} s',fill='#abc5d8',
                  font=('Consolas',-round(13*z),'bold'))
    for i,key in enumerate(keys):
        idx = CHANNELS.index(key)
        c.create_text(27*z,(14+i*15)*z,text=TRACE_LABELS[idx],fill=TRACE_COLORS[idx],
                      font=('Consolas',-round(12*z),'bold'))
    for i in range(5):
        y = top+(bottom-top)*i/4
        c.create_line(left*z,y*z,right*z,y*z,fill='#23394b')
    if not history:
        return
    start = history[-1][0]-seconds
    rows = list(history)
    def point(j,idx):
        stamp,values = rows[j]
        value = min(1,max(0,values[idx]))
        return (left+span*(stamp-start)/seconds)*z,(bottom-(bottom-top)*value)*z

    step = max(1,len(rows)//span)
    indices = list(range(0,len(rows)-1,step))+[len(rows)-1]
    # First selected channel is on top. Events stay on the pedal, even when
    # the underlying pedal curve has been hidden.
    for key in reversed(keys):
        idx = CHANNELS.index(key)
        if idx<2 or len(indices)<2:
            continue
        points = [point(j,idx) for j in indices]
        c.create_line(points,fill=TRACE_COLORS[idx],width=max(1,1.7*z))
    for key,pedal in [('abs',2),('tc',3)]:
        if key not in keys:
            continue
        idx = CHANNELS.index(key)
        last_x = None
        radius = max(2,3*z)
        for j,(_,values) in enumerate(rows):
            if not values[idx]:
                last_x = None
                continue
            x,y = point(j,pedal)
            if last_x is None or x-last_x>=radius*2.5:
                c.create_oval(x-radius,y-radius,x+radius,y+radius,fill=TRACE_COLORS[idx],
                              outline='#091623',width=1)
                last_x = x

class WearHistory:
    """Estimate each tyre's remaining laps from up to five clean, complete laps."""
    def __init__(self):
        self.identity = self.lap = self.last = self.start = self.previous = None
        self.clean = False
        self.losses = deque(maxlen=5)

    def update(self,s,badges):
        g = s['game']
        sc = g['scoring']
        current = tuple(w.get('wear_fraction') for w in s['wheels'].values())
        if any(v is None or not 0 <= v <= 1 for v in current):
            self.clean = False
            return
        key = (s['track'],s['car'],g['session'],badges)
        lap,now = s['lap'],s['elapsed']
        if (self.identity != key or now<self.last or now-self.last>2 or
                lap not in (self.lap,self.lap+1) or
                any(v>p+.005 for v,p in zip(current,self.previous))):
            self.__init__()
            self.identity,self.lap = key,lap
        if lap!=self.lap:
            if self.clean and self.start and (sc.get('last_lap_time') or 0)>0:
                loss = tuple(a-b for a,b in zip(self.start,current))
                if min(loss)>=0:
                    self.losses.append(loss)
            self.lap,self.start,self.clean = lap,current,True
        self.previous,self.last = current,now
        if sc.get('in_pits') or sc.get('off_track') or sc.get('count_lap_flag')!=2:
            self.clean = False

    def estimate(self,i,remaining):
        if not self.losses or remaining is None:
            return None,None
        loss = sum(row[i] for row in self.losses)/len(self.losses)
        return (loss*100,remaining/loss) if loss>.00001 else (None,None)


def draw_tyres(c,z,s,opt,temps,badges,stats,rates,wear,label,box):
    modes = trend_modes(opt)
    muted,white,mint = '#a6b8ca','#f2f8ff','#50e0b6'
    for i,w in enumerate(s['wheels'].values()):
        right = i%2
        x,y = 6+236*right,6+105*(i//2)
        box(x,y,232,101,'#132537')
        tread = x+154 if right else x+4
        info = x+5 if right else x+83
        for part,val in enumerate(w['surface_c']):
            valid = val is not None and val>-270
            color = thermal_color('tyres',val,opt) if valid else '#263b4e'
            px = tread+part*25
            box(px,y+5,24,91,color)
            for offset in (16,72):
                box(px,y+offset,24,2,'#16283c')
            label(px+12,y+50,f'{val:.0f}' if valid else '—',12,text_on(color))
        code = badges[i//2]
        box(info,y+6,18,20,{'S':'#ff6666','M':'#ffdb55','H':white,'W':'#66bcff'}.get(code,muted))
        label(info+9,y+16,code,14,'#081523')
        label(info+33,y+16,('DE','DD','TE','TD')[i],13,muted)
        pressure = w['pressure_kpa']
        label(info+79,y+16,f'{pressure:.0f}' if pressure and pressure>0 else '—',21,white)
        label(info+123,y+18,'kPa',12,muted)
        box(info,y+30,140,2,'#335267')
        inner = [v for v in w['inner_layer_c'] if v is not None and v>-270]
        avg = sum(inner)/3 if len(inner)==3 else None
        for dx,name,val in [(0,'CARC.',temps[i]),(74,'INT.',avg)]:
            label(info+dx+16,y+43,name,11,muted)
            label(info+dx+52,y+43,f'{val:.0f}°' if val is not None else '—',14,white)
        for j,mode in enumerate(modes):
            text,tint = temperature_trend(opt,stats,rates,i,mode)
            pos = info+36+j*71 if len(modes)==2 else info+71
            label(pos,y+58,text+('/s' if mode=='second' else ' V'),11,tint)
        remain = w.get('wear_fraction')
        valid = remain is not None and 0<=remain<=1
        loss,laps = wear.estimate(i,remain if valid else None)
        box(info,y+68,140,4,'#324758')
        if valid:
            box(info,y+68,140*remain,4,mint)
        label(info+17,y+86,f'{remain:.0%}' if valid else '—',13,white)
        label(info+69,y+86,f'{loss:.1f}%/v' if loss else '—/v',11,muted)
        count = '—' if laps is None else ('99+' if laps>99 else f'{laps:.1f}')
        label(info+120,y+86,count+' v',12,white)


GRIP_NAMES = ('Verde','Baixa','Média','Alta','Saturada')


def upcoming_weather(data,game):
    if not data:
        return []
    session = game['session']
    sc = game['scoring']
    elapsed,end = sc.get('session_elapsed'),sc.get('session_end')
    if elapsed is None or not end or not 0<=elapsed<end or end>86400*2:
        return []
    try:
        nodes = data['RACE' if session>=10 else 'QUALIFY' if 5<=session<=8 else 'PRACTICE']
        values = forecast(data,session)
        future = []
        # LMU distributes five forecast slots evenly over the session.
        for i,key in enumerate(('START','NODE_25','NODE_50','NODE_75','FINISH')):
            seconds = end*i/5-elapsed
            if seconds<=0:
                continue
            sky = nodes[key].get('WNV_SKY',{}).get('currentValue')
            temp,chance = values[i]
            future.append((seconds,int(sky) if sky is not None else None,temp,chance))
        return future[:3]
    except (KeyError,TypeError,AttributeError,ValueError,OverflowError):
        return []


def sky_icon(c,z,x,y,sky):
    def line(x1,y1,x2,y2,color):
        c.create_line(x1*z,y1*z,x2*z,y2*z,fill=color,width=max(1,2*z))
    def disc(cx,cy,r,color):
        c.create_oval((cx-r)*z,(cy-r)*z,(cx+r)*z,(cy+r)*z,fill=color,width=0)
    if sky is None or not 0<=sky<=10:
        line(x-6,y,x+6,y,'#90aabc')
        return
    if sky<=3:
        sx,sy = (x,y) if sky==0 else (x-7,y-4)
        disc(sx,sy,8,'#ffcf38')
        for i in range(8):
            a,b = math.cos(i*math.pi/4),math.sin(i*math.pi/4)
            line(sx+11*a,sy+11*b,sx+15*a,sy+15*b,'#ffcf38')
    if sky:
        color = '#d5e4ee' if sky<4 else '#8ca7c5'
        for dx,dy,r in [(-10,2,6),(-1,-2,10),(10,1,7)]:
            disc(x+dx,y+dy,r,color)
        c.create_rectangle((x-10)*z,y*z,(x+10)*z,(y+8)*z,fill=color,width=0)
        if sky>=5:
            for dx in (-9,0,9):
                line(x+dx,y+10,x+dx-3,y+16,'#6cc6ff')
        if sky==10:
            line(x+4,y-5,x-2,y+5,'#ffd048')
            line(x-2,y+5,x+4,y+5,'#ffd048')
            line(x+4,y+5,x-3,y+13,'#ffd048')


def draw_weather(c,z,game,data,opt,label,box):
    future = upcoming_weather(data,game) if opt['forecast'] else []
    slots = [(0,game.get('cloud_coverage'),game.get('ambient_temp_c'),None)] if opt['now'] else []
    slots.extend(future)
    y = 7
    if opt['now'] or opt['forecast']:
        h = 60+19*opt['air']+17*opt['rain']
        columns = len(slots)+int(opt['forecast'] and not future)
        span = 292/columns
        for i,(seconds,sky,temp,rain) in enumerate(slots):
            x = 4+(i+.5)*span
            box(x-span/2+2,y,span-4,h-3,'#153349' if not seconds else '#122639')
            when = 'Agora' if not seconds else ('<1 min' if seconds<60 else f'+{seconds/60:.0f} min')
            label(x,y+11,when,12,'#62dfc4' if not seconds else '#aec4d7')
            sky_icon(c,z,x,y+37,sky)
            if opt['air']:
                label(x,y+65,f'{temp:.0f}°' if temp is not None else '—',17)
            if opt['rain']:
                intensity = game.get('rain_intensity')
                status = '—' if intensity is None else ('Chuva' if intensity>0 else 'Sem chuva')
                label(x,y+h-12,f'{rain:.0f}%' if seconds else status,12,'#82cfff')
        if opt['forecast'] and not future:
            label(296-span/2,y+h/2,'Sem previsão futura',12,'#a6bbce')
        y += h
    track,wet = game.get('track_temp_c'),game.get('track_wetness')
    both = opt['track'] and opt['wet']
    if opt['track']:
        label(71 if both else 150,y+14,f'Pista {track:.1f} °C' if track is not None else 'Pista —',15)
    if opt['wet']:
        label(220 if both else 150,y+14,f'Umidade {wet:.0%}' if wet is not None else 'Umidade —',14,'#91c8ee')
    if opt['track'] or opt['wet']:
        y+=28
    if opt['grip']:
        level = game.get('track_grip_level')
        grip = GRIP_NAMES[level] if level in range(5) else '—'
        label(87,y+13,'Aderência · '+grip,13,'#a9c9de')
        for i in range(5):
            box(171+i*24,y+8,20,9,'#43dcb7' if level in range(5) and i<=level else '#284254')
