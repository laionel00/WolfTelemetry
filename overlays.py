"""Wolf desktop HUD. One Tk process, one shared-memory reader."""
import preferences
import diagnostics
import radar
import coach_live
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
              tyres="Pneus", weather="Tempo", fuel="Combustível",
              analyzer='Wolf Brake Analyzer',corner='Wolf Corner Coach',live='Wolf Live Reference',network='Conexão',radar='Radar de proximidade')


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


GEAR_FIELDS = ('show_speed','show_rpm','show_target','show_bar','show_model','show_gear',
               'show_rpm_pct','show_target_pct','show_limiter','show_unit','show_marker')


def gear_rows(opt):
    return [field for field in GEAR_FIELDS[:3] if opt[field] or
            (field!='show_speed' and opt[field+'_pct'])]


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
        values['show_wear_percent'] = bool(raw.get('show_wear_percent',True))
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
    magnitude = abs(change)*(1.8 if DISPLAY.get("temp")=="°F" else 1)
    if per_lap:
        if abs(round(change,1)) <= opt['stable']:
            return 'Estável','#bdd2df'
        number = f'{magnitude:.1f}'
    else:
        if abs(change)<.0005:
            return 'Estável','#bdd2df'
        number = '<0,01' if magnitude<.01 else f'{magnitude:.2f}'.replace('.',',')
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


METRICS = {
    "cpu_percent":("CPU","%"), "ram_percent":("RAM","%"),
    "lmu_cpu_percent":("LMU CPU","%"), "lmu_ram_mb":("LMU RAM","MB"),
    "wolf_cpu":("Wolf CPU","%"), "wolf_ram":("Wolf RAM","%"),
    "gpu_percent":("GPU","%"), "gpu_vram_mb":("VRAM","MB"),
    "cpu_temperature_c":("CPU","°C"), "gpu_temperature_c":("GPU","°C")
}


def network_columns(opt):
    left = 224
    for key,(name,unit) in METRICS.items():
        if opt.get(key):
            width = 8*(len(name)+(9 if unit=="MB" else 8))+10
            yield key,left,width
            left += width


def clear_background(key,opt):
    return not opt.get("background",True)


DAMAGE_FIELDS = dict(aero='Aero', body='Lataria', suspension='Suspensão', tyres='Pneus')


def panel_size(key, opt):
    if key=='damage':
        count=sum(opt.get('show_'+k,True) for k in DAMAGE_FIELDS)
        return (352,194) if opt.get('advanced') else (240, max(76,32+27*count))
    if key=='radar': return 236,240
    if key=="network":
        return 224+sum(width for _,_,width in network_columns(opt)),24
    if key=="lift" and opt.get("minimal"):
        return 206,44
    if key=='corner':
        return 402,coach_live.corner_height(coach_live.corner_options(opt))
    if key in coach_live.PANELS:
        return coach_live.PANELS[key]
    if key=='fuel':
        return 364,264
    if key=='delta' and opt['display']!='both':
        return 206,68
    if key=='weather':
        return 300,weather_height(opt)
    if key=='tyres' and opt.get('advanced'):
        return 480,218
    if key=='tyres':
        return 206,132+36*len(trend_modes(opt))
    if key=='engine':
        return 156+88*len(trend_modes(opt)),100
    if key=='brakes':
        return 206,134 if opt['stats'] else 100
    if key == 'trace':
        return opt['width'], max(125,12+15*len(opt['channels'])) + wheel_band(opt)
    if key == 'pedals':
        return (opt['width'],100) if not opt['vertical'] else (opt['width'],160)
    if key == 'wheel' and not opt['degrees']:
        return 96,96
    if key != 'gear':
        return 206,100
    if opt.get('style') in ('racing','leds','wings'):
        return 272,136
    wide = bool(gear_rows(opt))
    return (206 if wide else 76), (100 if opt['show_bar'] else 89)


def normalize(data):
    pinned = bool(data.get('pinned',False))
    result = dict(locked=pinned or bool(data.get('locked',True)), pinned=pinned,
                  hide_paused=bool(data.get('hide_paused',False)))
    for key in TITLES:
        item = data.get(key)
        item = item if isinstance(item, dict) else {}
        result[key] = dict(on=bool(item.get('on')), background=bool(item.get('background',True)),
                           size=max(60,min(180,int(item.get('size',100)))),
                           alpha=max(25,min(100,int(item.get('alpha',92)))))
    result['radar'].update(radar.options(data.get('radar')))
    damage=data.get('damage') if isinstance(data.get('damage'),dict) else {}
    result['damage'].update(advanced=bool(damage.get('advanced')))
    for field in DAMAGE_FIELDS:
        result['damage']['show_'+field]=bool(damage.get('show_'+field,True))
    network=data.get('network')
    result['network'].update({k:bool(isinstance(network,dict) and network.get(k)) for k in METRICS})
    lift=data.get('lift')
    result['lift']['minimal']=bool(isinstance(lift,dict) and lift.get('minimal'))
    result['corner'].update(coach_live.corner_options(data.get('corner') if isinstance(data.get('corner'),dict) else {}))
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
    panel = result['fuel']
    for name,default in dict(critical=True,early=False,above=True).items():
        panel[name] = bool(fuel.get(name,default))
    for name,default,low,high in [('critical_at',1,.01,100),('tank_percent',100,0,100),
                                  ('banner_font',18,8,32),('banner_alpha',100,1,100)]:
        panel[name] = max(low,min(high,float(fuel.get(name,default))))
    for name,default in dict(critical_bg='#d71928',critical_fg='#ffffff',
                             early_bg='#ffda32',early_fg='#171a20').items():
        value = str(fuel.get(name,''))
        panel[name] = value if re.fullmatch('#[a-fA-F0-9]{6}',value) else default
    for name,default in [('critical_text','PARAR NESTA VOLTA'),
                         ('early_text','POSSIBILIDADE DE PARAR NA PRÓXIMA VOLTA')]:
        panel[name] = str(fuel.get(name,'')).strip()[:56] or default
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
                               show_wheels=bool(raw.get('show_wheels', bool({'abs','lock'}.intersection(enabled)))),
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
    result['gear'].update(style=gear.get('style') if gear.get('style') in ('racing','leds','wings') else 'classic',
                          full_flash=bool(gear.get('full_flash',gear.get('style')=='racing')),
                          flash_seconds=max(0,min(15,float(gear.get('flash_seconds',0)))),
                          flash_ms=max(200,min(1000,int(gear.get('flash_ms',250)))),
                          percent=max(1,min(100,float(pct))),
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
        result['gear'][field] = bool(gear.get(field,gear.get(field.removesuffix('_pct'),True)))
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
                    self.process = mp.Process(target=run_process, args=(reader, self.path.parent), daemon=True)
                    self.process.start()
                    reader.close()
                self.writer.send((self.config, reset))
            return self.config

    def publish_metrics(self,status):
        with self.lock:
            if self.config['network']['on'] and self.process and self.process.is_alive():
                try:
                    self.writer.send((None,{k:status.get(k) for k in METRICS}))
                except (OSError,ValueError):
                    pass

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
        self.closed = False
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
        while not self.closed:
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
                    due[key] = time.monotonic() + {'weather':10,'monitor':.2}.get(key,1)
            time.sleep(.2)


class SignalFilter:
    def __init__(self):
        self.stamp = self.started = self.changed = None

    def update(self, sample, now, options, monitor=None):
        stamp = sample['elapsed']
        if stamp != self.stamp or self.changed is None:
            self.stamp,self.changed = stamp,now
        # The LMU clock can advance and the flag can stay green in the pause menu.
        state = monitor if isinstance(monitor,dict) else {}
        paused = (state.get('MultiStintState')=='PAUSED' or state.get('gamePhase')=='GPHASE_PAUSED'
                  or state.get('isPaused') is True or sample['game'].get('game_phase')==9
                  or now-self.changed>=.45)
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


def run_process(pipe, folder):
    diagnostics.start(folder / "wolf_telemetry.db", "overlay")
    run(pipe, folder)


def run(pipe, folder):
    import tkinter as tk
    import wolf
    import psutil
    stalls = diagnostics.stalls
    root = tk.Tk()
    root.withdraw()
    debug_path = folder/'logs'/'overlay-debug.log'
    diagnostic = os.environ.get('WOLF_OVERLAY_DEBUG')=='1'
    def debug(message):
        if diagnostic:
            try:
                debug_path.parent.mkdir(parents=True, exist_ok=True)
                with debug_path.open('a', encoding='utf8') as log:
                    log.write(message+'\n')
            except OSError:
                pass
    debug('started')
    user = ctypes.windll.user32
    layout = folder/'overlay_positions.json'
    positions = load(layout)
    windows = {}
    config = {}
    rest = Rest()
    connection = preferences.Connection()
    metrics = {}
    display = {}
    history = deque(maxlen=3700)
    reference = Reference(folder/'wolf_telemetry.db')
    reader = None
    check = 0
    drag = {}
    strategy = Strategy()
    coach = coach_live.Live(folder/'wolf_telemetry.db')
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
            win.configure(bg='#101115')
            win.overrideredirect(True)
            win.attributes('-topmost',True,'-alpha',opt['alpha']/100)
            scale = opt['size']/100
            w,h = (round(v*scale) for v in panel_size(key,opt))
            canvas = tk.Canvas(win,width=w,height=h,bg='#101115',highlightthickness=0,bd=0)
            if key=='fuel':
                canvas.strategy = strategy
            if key in thermal:
                canvas.thermal = thermal[key]
            if key=='tyres':
                canvas.wear_history = wear_history
            canvas.coach = coach
            canvas.pack()
            windows[key] = canvas
            rows = max(1,(root.winfo_screenheight()-80)//108)
            origin={'analyzer':(24,40),'corner':(480,40),'live':(480,226)}.get(key,(24+i//rows*214,40+i%rows*108))
            move(key,*positions.get(key,origin))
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
        diameter = round(22*config[key_visible]['size']/100)
        region = ctypes.c_void_p(gdi.CreateRoundRectRgn(0,0,w+1,h+1,diameter,diameter))
        # Windows owns the region after a successful call.
        if region and not user.SetWindowRgn(hwnd,region,True):
            gdi.DeleteObject(region)
        win.attributes('-alpha',config[key_visible]['alpha']/100)

    def banner(c,opt,state):
        if state=='NORMAL':
            if hasattr(c,'notice'):
                c.notice.master.withdraw()
            return
        z = opt['size']/100
        w,h = int(c['width']),round(48*z)
        if not hasattr(c,'notice'):
            win = tk.Toplevel(c.master)
            win.withdraw()
            win.overrideredirect(True)
            win.attributes('-topmost',True)
            c.notice = tk.Canvas(win,width=w,height=h,highlightthickness=0,bd=0)
            c.notice.pack()
        board = c.notice
        win = board.master
        x,y = positions['fuel']
        y += -h if opt['above'] else int(c['height'])
        top = user.GetSystemMetrics(77)
        if y<top or y+h>top+user.GetSystemMetrics(79):
            y = positions['fuel'][1]+(int(c['height']) if opt['above'] else -h)
        win.geometry(f'{w}x{h}+{x}+{y}')
        if board.__dict__.get('alert')!=state:
            board.alert = state
            kind = 'critical' if state=='CRITICAL' else 'early'
            board.configure(bg=opt[kind+'_bg'])
            board.delete('all')
            text = opt[kind+'_text']
            size = round(z*opt['banner_font'])
            item = board.create_text(w/2,h/2,text=text,fill=opt[kind+'_fg'],font=('Consolas',-size,'bold'))
            while board.bbox(item)[2]>w-4 and size>5:
                size -= 1
                board.itemconfigure(item,font=('Consolas',-size,'bold'))
        if win.state()=='withdrawn':
            reveal(board,'fuel')
            win.attributes('-alpha',opt['banner_alpha']/100)

    def tick():
        nonlocal display, config, reader, check, reference, last_sample, last_seen, signals
        diagnostics.beat()
        started = time.monotonic()
        try:
            while pipe.poll():
                previous = config
                incoming,reset = pipe.recv()
                if incoming is None:
                    metrics.update(reset)
                    continue
                config = incoming
                debug('config received')
                apply(reset,previous)
                debug('apply completed')
        except (EOFError,OSError):
            root.destroy()
            return
        now = time.monotonic()
        if now >= check:
            display = preferences.settings(folder)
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
        stalls.check("config_processes", time.monotonic()-started)
        radius = config['radar']['radius'] if 'radar' in windows else 0
        sample = reader.read(hud=windows,radar_range=radius) if reader and windows else None
        paused = False
        if sample and config:
            sample['raw_abs']=sample['abs_active']
            paused = signals.update(sample,now,config['trace'],rest.values.get('monitor'))
            last_sample,last_seen = sample,now
        elif reader and last_sample and now-last_seen < .2:
            stalls.previous = None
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
        coaching = 'corner' in windows or 'live' in windows
        if not coaching or garage or not sample:
            coach.reset()
        elif not paused:
            coach.update(dict(sample,abs_active=sample['raw_abs']),now,'corner' in windows and config['locked'])
        if sample and 'fuel' in windows and (not garage or sample['game']['scoring'].get('finished')):
            strategy.observe(sample)
            plan = strategy.calculate(sample,rest.values.get('fuel'),config['fuel'])
            windows['fuel'].plan = plan
            strategy.record(folder/'fuel_strategy.jsonl',sample,plan)
        if not sample or garage or (config.get('hide_paused') and paused):
            if not sample or garage:
                strategy.clean = False
                history.clear()
            for c in windows.values():
                if hasattr(c,"notice"):
                    c.notice.master.withdraw()
                if c.master.state()!='withdrawn':
                    c.master.withdraw()
            stalls.previous = None
            return root.after(75,tick)
        stalls.tick(started, 1/60)
        stalls.check("prepare", time.monotonic()-now)
        delta = None
        if sample and 'delta' in windows:
            delta = reference.update(sample,config['delta']['scope'])
        if sample and 'trace' in windows:
            history.append((now,channels(sample) + wheel_states(sample)))
            while history and history[0][0]<now-config['trace']['seconds']:
                history.popleft()
        else:
            history.clear()
        for key,c in windows.items():
            c.display = display
            clear = clear_background(key,config[key])
            if c.__dict__.get('clear') != clear:
                c.clear = clear
                background = '#010203' if clear else '#101115'
                c.configure(bg=background)
                c.master.configure(bg=background)
                c.master.attributes('-transparentcolor',background if clear else '')
            if key=="network":
                c.connection = connection.sample(sample)
                c.metrics = metrics
            visible = True
            if key=='radar' and config[key]['nearby_only']:
                visible = bool(sample.get('nearby'))
                if not visible:
                    c.radar_state = (0,{})
            if key=='fuel' and sample:
                banner(c,config[key],c.plan['state'])
                visible = show_fuel(c.plan,config[key])
            if visible:
                panel_start = time.monotonic()
                try:
                    draw(c,key,sample,history,delta,rest.values,config['locked'],config[key])
                except (ValueError,TypeError,KeyError,AttributeError,OverflowError,IndexError):
                    draw(c,key,None,history,None,{},config['locked'],config[key])
                stalls.check(key, time.monotonic()-panel_start)
                if c.master.state()=='withdrawn':
                    reveal(c,key)
                    debug('revealed '+key)
            elif c.master.state()!='withdrawn':
                c.master.withdraw()
        stalls.check("tick", time.monotonic()-started, 1/60)
        spent = (time.monotonic()-now)*1000
        root.after(max(1,round(1000/60-spent)) if sample else 350,tick)

    root.after(0,tick)
    timer = ctypes.windll.winmm
    active = timer.timeBeginPeriod(1)==0
    try:
        root.mainloop()
    finally:
        rest.closed = True
        if reader: reader.close()
        coach.worker.shutdown(wait=False,cancel_futures=True)
        coach.audio.shutdown(wait=False,cancel_futures=True)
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


def arc_gradient():
    stops=((40,117,255),(25,220,255),(48,232,129),(228,240,64),(255,151,30),(255,34,51))
    colors=[]
    for i in range(24):
        pos=i*(len(stops)-1)/23
        left=min(int(pos),len(stops)-2)
        rgb=[round(a+(b-a)*(pos-left)) for a,b in zip(stops[left],stops[left+1])]
        colors.append('#%02x%02x%02x'%tuple(rgb))
    return tuple(colors)


ARC_COLORS=arc_gradient()


def shift_flash(canvas,identity,state,opt,now):
    if state!='change':
        canvas.flash_key=None
        return False
    if canvas.__dict__.get('flash_key')!=identity:
        canvas.flash_key=identity
        canvas.flash_start=now
    elapsed=now-canvas.flash_start
    duration=opt['flash_seconds']
    return (not duration or elapsed<duration) and int(elapsed*1000/opt['flash_ms'])%2==0


def temperature(value):
    return 32+1.8*value if DISPLAY.get("temp")=="°F" else value


DISPLAY = {}


def overlay_text(c,clear,x,y,text,fill,font):
    font = (DISPLAY.get("font","Consolas"), *font[1:])
    stroke = int(DISPLAY.get("outline","1"))
    if clear and stroke and not isinstance(c,PanelReadout):
        for dx,dy in ((-stroke,0),(stroke,0),(0,-stroke),(0,stroke)):
            c.create_text(x+dx,y+dy,text=text,fill="#070a10",font=font)
    c.create_text(x,y,text=text,fill=fill,font=font)

WORDS = {"ROLANDO":"COASTING","PARADO":"IDLE","FREIO":"BRAKE","ACELERANDO":"THROTTLE",
         "LIMITADOR":"LIMITER","TROCA":"SHIFT","Troca":"Shift","Estável":"Stable",
         "Dianteira":"Front","Traseira":"Rear","Suspensão":"Suspension","Lataria":"Body",
         "Frear em":"Brake in","Zona de frenagem":"Braking zone","Saída":"Exit",
         "Entrada":"Entry","Ápice est.":"Est. apex","Curva":"Corner","ATIVO":"ON",
         "Sem LMU":"No LMU","Aderência":"Grip","Comb.":"Fuel","Abastecer":"Refuel",
         "Pista":"Track","Agora":"Now","Umidade":"Humidity","Pneus":"Tyres",
         "Motor":"Engine","Marcha":"Gear","Freio":"Brake","Acel.":"Gas",
         "Melhor":"Best","histórico":"history","sessão":"session",
         "Sem referência":"No reference","Aguardando LMU":"Waiting for LMU",
         "Água":"Water","Óleo":"Oil","Últ. volta":"Last lap","Voltas":"Laps",
         "Combustível":"Fuel","COMBUSTÍVEL":"FUEL","Volta":"Lap","Chuva":"Rain"}


def rounded(c,z,x,y,w,h,r,fill,outline=''):
    r=min(w/2,h/2,r)
    a,b=x+w,y+h
    points=(x+r,y,a-r,y,a,y,a,y+r,a,b-r,a,b,a-r,b,x+r,b,x,b,x,b-r,x,y+r,x,y)
    c.create_polygon(*(v*z for v in points),smooth=True,splinesteps=10,
                     fill=fill,outline=outline,width=1)


def health_color(value):
    if value is None:
        return '#93a4b7'
    stops = ((255,79,94),(255,144,47),(255,217,83),(55,229,151))
    pos = value * 3
    i = min(2,int(pos))
    return '#' + ''.join(f'{round(a+(b-a)*(pos-i)):02x}' for a,b in zip(stops[i],stops[i+1]))


def damage_values(sc,wheels,data):
    def fraction(v):
        return v if isinstance(v,(float,int)) and 0<=v<=1 else None

    def remaining(v):
        return 1-v if fraction(v) is not None else None

    wear = (data or {}).get('wearables') or {}
    aero = remaining((wear.get('body') or {}).get('aero'))
    suspension = wear.get('suspension') or []
    suspension = [remaining(v) for v in suspension] if isinstance(suspension,list) else []
    tyres = []
    for key in ('FL','FR','RL','RR'):
        w = wheels.get(key,{})
        tyres.append(0 if w.get('flat') or w.get('detached') else fraction(w.get('wear_fraction')))
    worst = lambda values: min((v for v in values if v is not None),default=None)
    totals = dict(aero=aero,body=fraction(sc.get('body')),suspension=worst(suspension),
                  tyres=0 if sc.get('flat') else worst(tyres))
    return totals,tyres,suspension if len(suspension)==4 else [None]*4


def draw_damage(c,z,opt,sc,wheels,data,label,box,en):
    totals,tyres,susp = damage_values(sc,wheels,data)
    fields = [k for k in DAMAGE_FIELDS if opt.get('show_'+k,True)]
    advanced = opt.get('advanced')
    def line(color,*points,weight=2):
        c.create_line(*(p*z for p in points),fill=color,width=max(1,round(weight*z)),joinstyle='round')

    def circle(x,y,r,color,fill=''):
        c.create_oval((x-r)*z,(y-r)*z,(x+r)*z,(y+r)*z,outline=color,fill=fill,width=max(1,round(2*z)))

    if not fields:
        label(176 if advanced else 120,50,'No indicators' if en else 'Sem indicadores',14)
        return
    left = 113 if advanced else 0
    for i,key in enumerate(fields):
        y = 102+(i-(len(fields)-1)/2)*34 if advanced else 41+i*27
        value = totals[key]
        ink = health_color(value)
        x = left+19
        if key=='tyres':
            circle(x,y,8,ink)
            circle(x,y,4,ink)
        elif key=='suspension':
            line(ink,x,y-10,x,y-7,x+5,y-5,x-5,y-2,x+5,y+1,x-5,y+4,x,y+7,x,y+10)
        elif key=='body':
            line(ink,x-9,y+4,x-9,y-1,x-5,y-6,x+5,y-6,x+9,y-1,x+9,y+4,x-9,y+4)
            line(ink,x-8,y-1,x+8,y-1)
            for dx in (-7,4):
                box(x+dx,y+4,3,3,ink)
        else:
            line(ink,x-9,y-5,x+9,y-5,x+4,y,x-6,y,x-9,y-5)
            line(ink,x,y,x,y+5,x-7,y+5,x+7,y+5)
        label(left+72,y,DAMAGE_FIELDS[key],13)
        for j in range(10):
            bx = left+118+j*6
            box(bx,y-4,5,8,'#394555')
            if value is not None and value*10>j:
                box(bx,y-4,5*min(1,value*10-j),8,ink)
        label(left+207,y,f'{value:.0%}' if value is not None else '—',17,ink)
    if not advanced:
        return

    # Top view, nose up. Only the last contact has spatial coordinates.
    shell = health_color(totals['body']) if 'body' in fields else '#627388'
    glass = '#101924'
    def shape(fill,edge,*points):
        c.create_polygon(*(v*z for v in points),fill=fill,outline=edge,width=max(1,round(z*2)))

    shape('#283547',shell,29,42,39,33,73,33,83,42,86,68,81,81,81,117,
          86,129,83,155,73,161,39,161,29,155,26,129,31,117,31,81,26,68)
    shape(glass,'#7d91aa',36,75,43,67,69,67,76,75,71,92,41,92)
    shape(glass,'#7d91aa',41,116,71,116,76,135,36,135)
    for x in (36,76):
        line(glass,x,86,x,117,weight=4)
    line('#8195ab',26,150,86,150,weight=5)
    for i,(x,y) in enumerate(((21,62),(91,62),(21,132),(91,132))):
        inside = 1 if x<56 else -1
        if 'tyres' in fields:
            box(x-5,y-12,10,24,health_color(tyres[i]))
            for dy in (-7,0,7):
                box(x-5,y+dy,10,2,glass)
        if 'suspension' in fields:
            color = health_color(susp[i])
            line(color,x+inside*7,y-5,x+inside*16,y,x+inside*7,y+5)
            circle(x+inside*16,y,3,color,glass)
    impact = sc.get('impact')
    if 'body' in fields and impact and None not in impact and any(impact) and totals['body'] not in (None,1):
        dx,dz = impact
        scale = max(abs(dx),abs(dz)/2.2)
        x,y = 56+27*dx/scale,97+60*dz/scale
        circle(x,y,8,'#fff0df','#bf313f')
        label(x,y,'!',14)
        label(56,178,'Last hit' if en else 'Últ. impacto',12,'#ffac61')


def draw(c,key,s,history,delta,rest,locked,options=None):
    c.delete('all')
    opt = options or normalize({})[key]
    width,height = panel_size(key,opt)
    global DISPLAY
    DISPLAY = c.__dict__.get("display", {})
    mph = DISPLAY.get("speed")=="mph"
    english = DISPLAY.get("lang")=="en"
    compact = width == 76
    z = int(c['width'])/width
    mint,red,white,dim = '#36e1b5','#ff6076','#eff8ff','#93b1c9'
    flash_ink = None
    def label(x,y,text,size=15,color=white):
        if isinstance(text,str):
            if y==14 and (text in ("Motor · °C","Pneus","Marcha",TITLES[key]) or text.startswith("Melhor ·")):
                if DISPLAY.get("icons")=="only":
                    text=preferences.ICONS[key]
                else:
                    if english and key not in ("delta","engine","tyres","gear"):
                        text=preferences.EN[key]+(" · °C" if key=="brakes" else "")
                    text=preferences.ICONS[key]+" "+text
            if english:
                for word,translation in WORDS.items():
                    text=text.replace(word,translation)
            text=text.replace("°C",DISPLAY.get("temp","°C"))
            if mph: text=text.replace("km/h","mph")
        outline_hp = key=='tyres' and isinstance(text,str) and text.endswith('%')
        overlay_text(c,clear or outline_hp,x*z,y*z,text=text,fill=flash_ink or color,font=('Consolas',-round(size*z),'bold'))
    def box(x,y,w,h,color):
        if clear and color in ('#163349','#123a39','#113b39','#153349','#122639'):
            return
        c.create_rectangle(x*z,y*z,(x+w)*z,(y+h)*z,fill=color,width=0)
    clear = clear_background(key,opt)
    if key=='radar':
        radar.draw(c,z,opt,(s or {}).get('nearby',[]),label,clear)
        return
    if not clear:
        rounded(c,z,1,1,width-2,height-2,7,'#17191f','#464951' if locked else '#ff902f')
        box(9,1,min(36,width-18),2,'#ff902f')
    if key=="network":
        info=c.__dict__.get("connection",{})
        ping,fps=info.get("ping_ms"),info.get("fps")
        age=info.get("ping_age_s") or 0
        suffix=f" · {age}s" if age>=30 else ""
        label(73,12,f"LMU {ping if ping is not None else '—'} ms{suffix}",12,"#ffc064" if suffix else white)
        label(184,12,f"{fps if fps is not None else '—'} FPS",12)
        metrics=c.__dict__.get("metrics",{})
        for k,left,span in network_columns(opt):
            name,unit=METRICS[k]
            n=metrics.get(k)
            if unit=="°C" and n is not None:
                n=temperature(n)
            value='—' if n is None else f'{n:.0f}{unit}' if unit=="MB" else f'{n:.1f}{unit}'
            label(left+span/2,12,name+' '+value,12,white)
        return
    if key=='corner' or (key=='lift' and (clear or opt.get('minimal'))):
        pass
    elif s and (key in ('weather','fuel') or (key=='tyres' and opt.get('advanced'))):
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
        label(width/2,14,'Marcha' if compact else TITLES[key],13,'#ffac61')
    if not s:
        if key=='gear':
            c.flash_key=None
        label(width/2,height/2 if key=='corner' else 53,'Sem LMU' if compact else 'Aguardando LMU',14)
        return
    game = s['game']
    sc = game['scoring']
    if key in coach_live.PANELS:
        return coach_live.render(c,key,dict(s,abs_active=s.get('raw_abs',s['abs_active'])),label,box,z,opt)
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
            rounded(c,z,x,y,94,h,8,color)
            label(x+40,y+16,f'{temperature(t):.0f}°',21,ink)
            label(x+80,y+16,stats.trend[i],18,ink)
            if opt['stats']:
                avg = f'{temperature(stats.average[i]):.0f}' if stats.average else '—'
                peak = f'{temperature(stats.peak[i]):.0f}' if stats.peak else '—'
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
        h = 48+18*len(modes)
        for i,(value,wheel) in enumerate(zip(temps,s["wheels"].values())):
            x,y = 7+i%2*108,25+i//2*(h+4)
            if i%2==0:
                code = badges[i//2]
                bg = {'S':'#ff5b61','M':'#ffd148','H':'#f5f6ff','W':'#63b8ff'}.get(code,dim)
                rounded(c,z,93,y+5,20,22,7,bg)
                label(103,y+16,code,15,'#08131c')
            color = thermal_color('tyres',value,opt) if value is not None else '#263b4e'
            rounded(c,z,x,y,84,h,8,color)
            label(x+42,y+14,f'{temperature(value):.0f}°' if value is not None else '—',21,text_on(color))
            draw_tyre_life(c,z,x+4,y+26,76,wheel.get('wear_fraction'),opt,label)
            for j,mode in enumerate(modes):
                row_y = y+55+18*j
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
        flash = shift_flash(c,identity,'normal' if clear else state,opt,now)
        alarm = flash and opt['full_flash']
        if alarm:
            rounded(c,z,0,0,width,height,11,color)
            flash_ink = text_on(color)
            dim=color=white=flash_ink
        rpm,limit = sc.get('rpm'),sc.get('limit')
        model = (sc.get('model') or s.get('car') or 'Carro não identificado').strip()
        if opt['style'] in ('racing','leds','wings'):
            arc=opt['style']=='racing'
            limiter=opt['show_limiter'] and sc.get('speed_limiter')
            top=24 if opt['show_model'] or limiter else 4
            if opt['show_model']:
                if not clear and not alarm: rounded(c,z,3,3,width-6,20,8,'#10151e')
                label(104 if limiter else 136,13,model[:25 if limiter else 34],12,white)
            if not locked:
                label(12,13,preferences.ICONS[key],13,'#ffc556')
            if limiter:
                box(198,3,74,20,'#531522' if not alarm else opt['change'])
                label(235,13,'LIMITADOR',11,white)
            full=limit or target or 1
            ratio=max(0,min(1,(rpm or 0)/full))
            if opt['show_bar']:
                if arc:
                    # The last segment marks the shift target, even with a per-gear profile.
                    full=target if target and 0<gear<(sc.get("max_gears") or 99) else full
                    ratio=max(0,min(1,(rpm or 0)/full))
                    lit=24 if ratio>=1 else min(23,math.ceil(23*ratio))
                    cy=(top+height)/2
                    def arc_point(side,f,extra=0):
                        angle=(f-.5)*1.72
                        return ((136+side*(39+(35+extra)*math.cos(angle)))*z,
                                (cy-(60+extra)*math.sin(angle))*z)
                    for side in (-1,1):
                        for i in range(24):
                            shade='#3b4354' if not alarm else '#9e1824'
                            if i<lit:
                                shade=white if alarm else ARC_COLORS[i]
                            c.create_line(*arc_point(side,i/24),*arc_point(side,(i+.84)/24),
                                          fill=shade,width=7*z)
                        if opt['show_marker'] and 0<target<=full:
                            c.create_line(*arc_point(side,target/full,-7),*arc_point(side,target/full,7),
                                          fill=white,width=2*z)
                else:
                    strip=opt['style']=='leds'
                    for i in range(20):
                        pos=i if strip else min(i,19-i)*2
                        on=pos<ratio*20
                        shade='#394355'
                        if on:
                            shade=('#35d69e' if pos<12 else '#ffaf30' if pos<16 else '#ff4156')
                            if state!='normal':shade=white if flash else color
                        x=22+12*i
                        if strip:
                            c.create_oval((x-4)*z,(top+1)*z,(x+4)*z,(top+9)*z,fill=shade,outline='')
                        else:
                            box(x-5,top+1,10,10,shade)
                    if opt['show_marker'] and 0<target<=full:
                        frac=target/full
                        for f in ([frac] if strip else [frac/2,1-frac/2]):
                            x=(16+240*f)*z
                            c.create_line(x,top*z,x,(top+12)*z,fill=white,width=2*z)
                    top+=14
            center=(top+height)/2
            speed,number,current=opt['show_speed'],opt['show_gear'],opt['show_rpm']
            if speed:
                y=top+17 if number else center-(12 if current else 0)
                size=(30 if arc else 26) if number else 40
                unit=opt['show_unit']
                label(119 if unit else 136,y,round(s['speed_kmh']/(1.609344 if mph else 1)),size)
                if unit:
                    label(162 if number else 169,y+4,'km/h',12,dim)
            if number:
                y=(top+32*speed+height-21*current)/2
                label(136,y,{-1:'R',0:'N'}.get(gear,gear),(54 if arc else 44) if speed and current else 62,
                      white if flash or state=='normal' else color)
            if current:
                y=height-13 if number else center+(21 if speed else 0)
                label(136,y,f'{rpm:.0f} RPM' if rpm is not None else '— RPM',15 if number or speed else 20)
            if opt['show_rpm_pct']:
                label(34,center-12,'RPM',11,dim)
                label(34,center+9,f'{100*rpm/limit:.1f}%' if limit and rpm is not None else '—',16,color)
            if opt['show_target'] or opt['show_target_pct']:
                y=center-(21 if opt['show_target'] and opt['show_target_pct'] else 11)
                label(238,y,'TROCA',11,dim)
                if opt['show_target']:
                    y+=21
                    label(238,y,target or '—',18,'#ffda56')
                if opt['show_target_pct']:
                    label(238,y+20,f'{100*target/limit:.1f}%' if limit and target else '—',13)
            return
        if compact and len(model)>10:
            model = model.split()[0]
        chars = 10 if compact else 30
        if len(model)>chars:
            model = model[:chars-1]+'…'
        font_size = min(14,round((94 if compact else 270)/max(1,len(model))))
        if opt['show_model']:
            label(width/2,12,model,font_size,'#ffac61')
        if opt['show_limiter'] and sc.get('speed_limiter'):
            label(38,24,'LIMITADOR',10,red)
        if opt['show_gear']:
            c.create_oval(10*z,25*z,67*z,82*z,outline=color,width=(7 if flash else 4)*z,fill='' if clear or alarm else '#091623')
            label(39,53,{-1:'R',0:'N'}.get(gear,gear),40)
        rows = gear_rows(opt)
        cx=136 if opt['show_gear'] else width/2
        y = 53 - (sum(28 if field=='show_speed' else 19 for field in rows)/2)
        for field in rows:
            if field == 'show_speed':
                label(cx-17 if opt['show_unit'] else cx,y+14,round(s['speed_kmh']/(1.609344 if mph else 1)),32)
                if opt['show_unit']:
                    label(cx+37,y+17,'km/h',12,dim)
                y += 28
            elif field == 'show_rpm':
                current = f'{rpm:.0f} RPM' if rpm is not None else '— RPM'
                if not opt['show_rpm']:
                    current=''
                if opt['show_rpm_pct'] and limit and limit>0 and rpm is not None:
                    current += f' {100*rpm/limit:.1f}%'
                label(cx,y+10,current.strip() or '—',13,color)
                y += 19
            else:
                goal = f'{target}' if target else '—'
                pct = round(100*target/limit,1) if limit and limit>0 else opt['percent']
                parts=[]
                if opt['show_target_pct']:
                    parts.append(f'{pct:g}%')
                if opt['show_target']:
                    parts.append(str(goal))
                label(cx,y+10,'Troca '+' · '.join(parts),12,white)
                y += 19
        if opt['show_bar']:
            length = width-24
            box(12,89,length,5,'#203548')
            full = limit or target
            if full and full>0:
                box(12,89,length*max(0,min(1,(rpm or 0)/full)),5,color)
                if opt['show_marker'] and 0 < target <= full:
                    box(11+length*target/full,87,2,9,white)
    elif key=='engine':
        temps = [game['oil_temp_c'],game['water_temp_c']]
        stats = c.__dict__.setdefault('thermal',TemperatureHistory())
        rates = stats.update(s,temps)
        for i,(name,field) in enumerate([('ÓLEO','oil'),('ÁGUA','water')]):
            value,y = temps[i],42+i*34
            if not clear: rounded(c,z,5,y-15,width-10,30,7,'#242b39' if i==0 else '#202735')
            label(32,y,('OIL','WATER')[i] if english else name,12,'#a7b1c2')
            if value is None:
                label(101,y,'—',19,dim)
                continue
            color = thermal_color(field,value,opt)
            label(101,y,f'{temperature(value):.1f}°',20,color)
            for j,mode in enumerate(modes):
                text,tint = temperature_trend(opt,stats,rates,i,mode)
                label(194+88*j,y,text,13,tint)
    elif key=='pedals':
        for i,(name,v,color) in enumerate([('F',b,red),('A',t,mint)]):
            if opt['vertical']:
                x = width*(.25+.5*i)
                label(x,36,name,15,color)
                box(x-width*.15,49,width*.3,78,'#213448')
                box(x-width*.15,127-78*v,width*.3,78*v,color)
                if not clear:
                    for tick in range(1,4):
                        box(x-width*.15,49+19.5*tick,width*.3,1,'#17191f')
                label(x,143,round(100*v),18)
            else:
                y = 40+i*34
                label(15,y,name,16,color)
                box(30,y-7,width-89,14,'#213448')
                box(30,y-7,(width-89)*v,14,color)
                if not clear:
                    for tick in range(1,4):
                        box(30+(width-89)*tick/4,y-7,1,14,'#17191f')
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
                          fill='#ff902f' if not offset else '#829ab2',width=6*z)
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
            if mph: kmh /= 1.609344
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
        base=(height-42)/2 if clear or opt.get('minimal') else 29
        y=base+31 if clear or opt.get('minimal') else 72
        for i in range(10):
            box(9+19*i,base+2,15,13,mint if coast else '#4a6078')
        label(103,y,'ROLANDO' if coast else 'FREIO' if b>.03 else 'ACELERANDO' if t>.03 else 'PARADO')
        label(22,y,'TC' if s['tc_active'] else '',12,mint)
        label(185,y,'ABS' if s['abs_active'] else '',12,red)
    elif key=='damage':
        draw_damage(c,z,opt,sc,s['wheels'],rest.get(key),label,box,english)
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
        if plan.get('state')=='ESTRATÉGICO':
            rounded(c,z,1,1,width-2,height-2,10,opt['early_bg'])
            rounded(c,z,5,5,width-10,height-10,7,'#1c2230')
        draw_fuel(plan,s,label,box)


TRACE_LABELS = ('ABS','TC','Freio','Acel.','Slip','Lock','Emb.','FFB','Dir.','km/h','Δ ang.')
TRACE_COLORS = ('#ffcf56','#60bcff','#ff566d','#3de0a1','#ff9849','#ff729d',
                '#a6b8ff','#ceb5ff','#53caff','#ecf5ff','#ffe698')


WHEEL_COLORS = ('#8293a2', '#3de0a1', '#ffcf56', '#ff455b')


def wheel_band(opt):
    return 56 if opt['show_wheels'] else 0


def wheel_states(sample):
    braking = (sample.get('brake') or 0) > .08
    wheels = [sample.get('wheels', {}).get(k, {}) for k in ('FL','FR','RL','RR')]
    def state(i,wheel):
        slip = wheel.get('slip')
        if not braking or (sample.get('speed_kmh') or 0) < 15:
            return 0
        if slip is not None and math.isfinite(slip):
            if slip < -.85:
                return 3
            if slip <= -.15:
                return 2
        # Pressure imbalance during ABS is a warning, never proof of lock.
        pressure = wheel.get('applied')
        other = wheels[i ^ 1].get('applied')
        if sample.get('abs_active') and pressure is not None and other is not None:
            if other >= .05 and pressure < .85 * other:
                return 2
        if slip is None or not math.isfinite(slip):
            return 0
        return 1
    return tuple(state(i,w) for i,w in enumerate(wheels))


def draw_trace(c,z,width,height,opt,history):
    seconds = opt['seconds']
    keys = opt['channels']
    left, right, top, bottom = 53,width-10,23,height-10
    span = right-left
    band = wheel_band(opt)
    if band and history and len(history[-1][1]) == len(CHANNELS)+4:
        bottom -= band
        start_time = history[-1][0]-seconds
        names = ('FL','FR','RL','RR') if DISPLAY.get('lang')=='en' else ('DE','DD','TE','TD')
        for i,name in enumerate(names):
            y = (bottom+14+i*14)*z
            level = history[-1][1][len(CHANNELS)+i]
            c.create_rectangle(8*z,y-5*z,18*z,y+5*z,fill=WHEEL_COLORS[level],outline='')
            overlay_text(c,clear_background('trace',opt),34*z,y,text=name,fill='#c9deed',
                         font=('Consolas',-round(11*z),'bold'))
            c.create_line(left*z,y,right*z,y,fill='#23394b')
            # Keep the strongest event in each pixel at long time scales.
            peaks = {}
            for stamp,values in history:
                state = values[len(CHANNELS)+i]
                if state >= 1:
                    x = round((left+span*(stamp-start_time)/seconds)*z)
                    peaks[x] = max(state,peaks.get(x,0))
            for x,state in sorted(peaks.items(),key=lambda item:item[1]):
                h = (1 if state == 1 else 4)*z
                c.create_line(x,y-h,x,y+h,fill=WHEEL_COLORS[state],width=max(2,round(2*z)))
    overlay_text(c,clear_background("trace",opt),(left+right)*z/2,12*z,text=preferences.ICONS["trace"] if DISPLAY.get("icons")=="only" else "📈 "+("History" if DISPLAY.get("lang")=="en" else "Histórico")+f" · {seconds} s",fill='#abc5d8',
                  font=('Consolas',-round(13*z),'bold'))
    for i,key in enumerate(keys):
        idx = CHANNELS.index(key)
        overlay_text(c,clear_background("trace",opt),27*z,(14+i*15)*z,text=DISPLAY.get("speed","km/h") if idx==9 else TRACE_LABELS[idx],fill=TRACE_COLORS[idx],
                      font=('Consolas',-round(12*z),'bold'))
    if not clear_background('trace',opt):
        for i in range(1,4):
            x = (left+span*i/4)*z
            c.create_line(x,top*z,x,bottom*z,fill='#2a303a',dash=(2,4))
    for i in range(5):
        y = top+(bottom-top)*i/4
        c.create_line(left*z,y*z,right*z,y*z,fill='#49515d' if i in (0,4) else '#303640')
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
        c.create_line(points,fill=TRACE_COLORS[idx],width=max(1,1.8*z),joinstyle='round')
        x,y = points[-1]
        c.create_line(x-2*z,y,x+2*z,y,fill=TRACE_COLORS[idx],width=max(2,4*z),capstyle='round')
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


def draw_tyre_life(c,z,x,y,width,remaining,opt,label):
    rounded(c,z,x,y,width,19,5,'#0d1c29','#b33040' if remaining == 0 else '')
    if remaining is not None and 0 < remaining <= 1:
        if remaining >= .8:
            color = '#137653'
        elif remaining > .5:
            color = '#ffda32'
        elif remaining > .25:
            color = '#f58120'
        else:
            color = '#b33040'
        rounded(c,z,x,y,width*remaining,19,5,color)
    if opt.get('show_wear_percent',True):
        label(x+width/2,y+9,tyre_percent(remaining),15,'#ffffff')


def tyre_percent(remaining):
    return f'{remaining:.0%}' if remaining is not None and 0 <= remaining <= 1 else '—'


def draw_tyres(c,z,s,opt,temps,badges,stats,rates,wear,label,box):
    modes = trend_modes(opt)
    muted,white,mint = '#a6b8ca','#f2f8ff','#50e0b6'
    for i,w in enumerate(s['wheels'].values()):
        right = i%2
        x,y = 6+236*right,6+105*(i//2)
        if opt.get('background',True): rounded(c,z,x,y,232,101,10,'#252d3d','#323c4e')
        tread = x+154 if right else x+4
        info = x+5 if right else x+83
        for part,val in enumerate(w['surface_c']):
            valid = val is not None and val>-270
            color = thermal_color('tyres',val,opt) if valid else '#263b4e'
            px = tread+part*25
            # Round the outer shoulders and keep all three contact zones contiguous.
            rounded(c,z,px,y+5,24,91,10 if part!=1 else 2,color)
            if part!=1:
                box(px+(12 if part==0 else 0),y+5,12,91,color)
            for offset in (28,38,62,72):
                box(px,y+offset,24,1,'#354666')
            for offset in (16,79):
                box(px,y+offset,24,2,'#16283c')
            label(px+12,y+50,f'{temperature(val):.0f}' if valid else '—',12,text_on(color))
        code = badges[i//2]
        rounded(c,z,info,y+6,18,20,8,{'S':'#ff6666','M':'#ffdb55','H':white,'W':'#66bcff'}.get(code,muted))
        label(info+9,y+16,code,14,'#081523')
        label(info+33,y+16,('FL','FR','RL','RR')[i],12,muted)
        pressure = w['pressure_kpa']
        label(info+79,y+16,f'{pressure:.0f}' if pressure and pressure>0 else '—',21,white)
        label(info+123,y+18,'kPa',12,muted)
        box(info,y+30,140,2,'#335267')
        inner = [v for v in w['inner_layer_c'] if v is not None and v>-270]
        avg = sum(inner)/3 if len(inner)==3 else None
        for dx,name,val in [(0,'CARC.',temps[i]),(74,'INT.',avg)]:
            label(info+dx+16,y+43,name,11,muted)
            label(info+dx+52,y+43,f'{temperature(val):.0f}°' if val is not None else '—',14,white)
        for j,mode in enumerate(modes):
            text,tint = temperature_trend(opt,stats,rates,i,mode)
            pos = info+36+j*71 if len(modes)==2 else info+71
            label(pos,y+58,text+('/s' if mode=='second' else ' V'),11,tint)
        remain = w.get('wear_fraction')
        valid = remain is not None and 0<=remain<=1
        loss,laps = wear.estimate(i,remain if valid else None)
        draw_tyre_life(c,z,info,y+76,42,remain,opt,label)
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
                label(x,y+65,f'{temperature(temp):.0f}°' if temp is not None else '—',17)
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
        label(71 if both else 150,y+14,f'Pista {temperature(track):.1f} °C' if track is not None else 'Pista —',15)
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

class PanelReadout:
    """Capture the label values without opening a window or drawing pixels."""
    def __init__(self, width):
        self.width = width
        self.labels = []

    def __getitem__(self, key):
        return self.width

    def create_text(self, x, y, **kwargs):
        self.labels.append(str(kwargs["text"]))

    def delete(self, *args):
        self.labels.clear()

    def skip(self, *args, **kwargs):
        pass

    create_polygon = create_line = create_rectangle = create_oval = skip


class OverlayCapture:
    def __init__(self, db):
        self.db = db
        self.views = {}
        self.reference = Reference(db)
        self.strategy = Strategy()
        self.coach = None
        self.rest = None
        self.last = -math.inf

    def configure(self, panels):
        try:
            self.config = normalize(load(self.db.parent/"overlays.json"))
        except (TypeError,ValueError):
            self.config = normalize({})
        self.display = preferences.settings(self.db.parent)
        self.panels = panels
        needed = set(panels) & {"weather","fuel","wheel","damage"}
        if needed and self.rest is None:
            self.rest = Rest()
        if self.rest:
            self.rest.enabled = needed
        if set(panels) & {"corner","live"} and self.coach is None:
            self.coach = coach_live.Live(self.db)
        self.views = {k:v for k,v in self.views.items() if k in panels}

    def close(self):
        if self.rest:
            self.rest.closed = True
        if self.coach:
            self.coach.worker.shutdown(wait=False,cancel_futures=True)
            self.coach.audio.shutdown(wait=False,cancel_futures=True)

    def read(self, s, connection):
        stamp = s["elapsed"]
        if 0 <= stamp-self.last < .099999:
            return None
        self.last = stamp
        if self.coach and ("corner" in self.panels or "live" in self.panels):
            self.coach.update(s,time.monotonic(),False)
        rest = self.rest.values.copy() if self.rest else {}
        result = {}
        for key in self.panels:
            opt = self.config[key]
            if key not in self.views:
                self.views[key] = PanelReadout(panel_size(key,opt)[0])
            view = self.views[key]
            view.display,view.coach = self.display,self.coach
            view.connection = connection.values
            delta = self.reference.update(s,opt["scope"]) if key=="delta" else None
            if key=="fuel":
                view.strategy = self.strategy
                self.strategy.observe(s)
                view.plan = self.strategy.calculate(s,rest.get(key),opt)
            try:
                draw(view,key,s,[],delta,rest,True,opt)
                result[key] = list(view.labels)
            except (ValueError,TypeError,KeyError,AttributeError,OverflowError,IndexError):
                result[key] = None
        return result
