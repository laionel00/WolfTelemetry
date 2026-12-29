"""Wolf Racing Coach. SI distances and seconds, speed in km/h, pedals in 0..1."""
import bisect
import math
import statistics

CHANNELS = ('v', 'brake', 'gas', 'angle', 'gear', 'long', 'lat', 'yaw', 'abs', 'tc')
DISCRETE = {'gear','abs','tc','lock','map'}
LIMITS = dict(t=(0,3600), d=(0,100000), v=(0,600), brake=(0,1), gas=(0,1),
              gear=(-1,12), angle=(-1800,1800), long=(-15,15), lat=(-15,15),
              yaw=(-1500,1500), abs=(0,1), tc=(0,1), lock=(0,1), map=(0,255))


def wheels(w, speed, load_available=True):
    ground = abs(w.mLongitudinalGroundVel)
    surface = abs(w.mRotation)*w.mStaticUndeflectedRadius*.01
    valid = speed >= 15 and ground >= 3 and (not load_available or w.mTireLoad >= 100) and surface >= 0
    return dict(applied=w.mBrakePressure if 0 <= w.mBrakePressure <= 1 else None,
                omega=w.mRotation if math.isfinite(w.mRotation) else None,
                slip=surface/ground-1 if valid and w.mStaticUndeflectedRadius and math.isfinite(surface) else None)


def point(s):
    g = s['game']
    sc = g['scoring']
    slips = [w['slip'] for w in s['wheels'].values() if w.get('slip') is not None]
    return dict(d=sc.get('lap_distance_m'), t=sc.get('lap_seconds'), v=s['speed_kmh'],
                gas=s['throttle'], brake=s['brake'], gear=s['gear'], angle=sc.get('angle'),
                long=g.get('g_longitudinal'), lat=g.get('g_lateral'), yaw=sc.get('yaw'),
                abs=s['abs_active'], tc=s['tc_active'], map=sc.get('abs_map'),
                lock=int(min(slips)<-.85 and (s['brake'] or 0)>.08) if slips else None)


def compatible(a,b,cross=False):
    if not a.get('track') or a['track']!=b.get('track') or abs(a['length']-b['length'])>.5:
        return False
    if a.get('layout',a['track'])!=b.get('layout',b['track']):
        return False
    same_entry=(a.get('entry') and a['entry']==b.get('entry') and
                (a['car']==a['entry'] or b['car']==b['entry']))
    return bool(same_entry or a.get('car') and a['car']==b.get('car') or
                cross and a.get('class') and a['class']==b.get('class'))


class Lap:
    def __init__(self, meta, rows, *, recorded=False):
        if not isinstance(meta,dict) or not isinstance(rows,list) or len(rows)>400000:
            raise ValueError('Estrutura de volta inválida')
        if any(meta.get(k) for k in ('in_pits','out_lap','in_lap','invalid')) or not meta.get('valid',True):
            raise ValueError('Volta inválida ou com boxes')
        self.meta = meta.copy()
        self.length = float(meta['length'])
        self.duration = float(meta['duration'])
        self.meta.update(length=self.length,duration=self.duration)
        if not 300 <= self.length <= 100000 or not 5 <= self.duration <= 3600:
            raise ValueError('Comprimento ou tempo inválido')
        if not all(isinstance(meta.get(k),str) and meta[k].strip() for k in ('track','car')):
            raise ValueError('Informe pista, layout e carro')
        self.rows = []
        self.gaps=[]
        self.meta.pop('telemetry_gap',None)
        for raw in rows:
            if raw.get('pit') or raw.get('in_pits') or raw.get('invalid'):
                raise ValueError('Volta com boxes ou inválida')
            p = {k:raw.get(k) for k in LIMITS}
            for k,(lo,hi) in LIMITS.items():
                x = p[k]
                if x is None and k not in ('d','t','v'):
                    continue
                if type(x) not in (float,int) or not lo<=x<=hi or (k in DISCRETE and x!=int(x)):
                    raise ValueError('Canal inválido ou ausente · '+k)
            if self.rows:
                last = self.rows[-1]
                dt,dd = p['t']-last['t'],p['d']-last['d']
                if dt<0 or dd < -2 or dd>max(35,dt*160+12):
                    raise ValueError('Tempo ou posição voltou atrás ou saltou na gravação')
                if dt>1.25:
                    # Average endpoint speed (km/h) converted to distance in metres.
                    expected=dt*(last['v']+p['v'])/7.2
                    if not recorded or self.gaps or dt>2.5 or not 0<dd<=self.length*.02 or abs(dd-expected)>=12:
                        raise ValueError(f'Telemetria insuficiente aos {last["d"]:.0f} m (intervalo de {dt:.2f} s)')
                    self.gaps.append((last['d'],p['d']))
                    self.meta['telemetry_gap']=f"{dt:.2f} s entre {last['d']:.0f} e {p['d']:.0f} m"
                if dd>0 and dt==0:
                    raise ValueError('Tempo duplicado em posições distintas')
                if dd<=0:
                    continue
            self.rows.append(p)
        a = self.rows
        if (len(a)<20 or a[0]['d']>35 or a[0]['t']>1 or
                not 0<=self.length-a[-1]['d']<=35 or abs(self.duration-a[-1]['t'])>1):
            raise ValueError('Volta incompleta ou tempo incompatível')
        if a[-2]['t']>=self.duration:
            raise ValueError('Tempo de chegada incoerente')
        self.step = statistics.median(y['d']-x['d'] for x,y in zip(a,a[1:]))
        if a[0]['d']>0:
            a.insert(0,dict(a[0],d=0,t=0))
        if a[-1]['d']<self.length:
            a.append(dict(a[-1],d=self.length,t=self.duration))
        a[0]['t'],a[-1]['t']=0,self.duration
        if meta.get('interpolated') and isinstance(meta.get('scoring_step'),(int,float)):
            self.step=max(self.step,meta['scoring_step'])
        self.distances = [p['d'] for p in a]
        self.missing = [k for k in CHANNELS if all(p[k] is None for p in a)]

    def at(self,d):
        cycles,d = divmod(d,self.length)
        i = bisect.bisect_right(self.distances,d)
        a,b = self.rows[i-1:i+1]
        u = (d-a['d'])/(b['d']-a['d'])
        out = a.copy()
        for k,x in a.items():
            if k not in DISCRETE and u:
                out[k] = x+(b[k]-x)*u if x is not None and b[k] is not None else None
        out['t'] += cycles*self.duration
        out['d'] += cycles*self.length
        return out

    def window(self,start,end):
        for cycle in range(math.floor(start/self.length),math.floor(end/self.length)+1):
            base=cycle*self.length
            i=bisect.bisect_left(self.distances,start-base)
            j=bisect.bisect_left(self.distances,end-base)
            for p in self.rows[i:min(j,len(self.rows)-1)]:
                yield dict(p,d=p['d']+base,t=p['t']+cycle*self.duration)


def segments(rows,key,on,off,minimum):
    start=None
    for i,p in enumerate(rows):
        v=abs(p.get(key) or 0)
        if start is None and v>=on:
            start=i
        elif start is not None and v<=off:
            if p['t']-rows[start]['t']>=minimum:
                yield start,i
            start=None


def event(rows,i,j):
    a,b=rows[i],rows[j]
    r=rows[i:j]
    peak=max(r,key=lambda p:p['brake'] or 0)
    turn=next((p for p in r if abs(p.get('angle') or 0)>=8 or abs(p.get('lat') or 0)>=.3),None)
    gas=next((p for p in rows[j:] if (p['gas'] or 0)>.1 or (p['brake'] or 0)>.08),None)
    if gas and (gas['gas'] or 0)<=.1:
        gas=None
    def integral(fn):
        return sum((y['t']-x['t'])*fn(x) for x,y in zip(r,rows[i+1:j+1]))
    def trail(p):
        return turn is not None and p['t']>=turn['t']
    duration=b['t']-a['t']
    trail_time=integral(trail)
    has_abs=all(p['abs'] is not None for p in r)
    active=integral(lambda p:p['abs']) if has_abs else None
    g=[-p['long'] for p in r if p['long'] is not None]
    return dict(at=a['t'],start=a['d'],end=b['d'],entry=a['v'],final=b['v'],distance=b['d']-a['d'],
        duration=duration,peak=peak['brake'],rise=peak['t']-a['t'],map=peak['map'],
        decel=max(g,default=None),mean=(a['v']-b['v'])/(3.6*9.80665*duration),
        turn=turn['brake'] if turn else None,trail=trail_time,
        intensity=integral(lambda p:(p['brake'] or 0)*trail(p))/trail_time if trail_time else None,
        abs=active,percent=100*active/duration if has_abs else None,
        turning_abs=integral(lambda p:p['abs']*trail(p)) if has_abs else None,
        lock=integral(lambda p:p['lock']) if all(p['lock'] is not None for p in r) else None,
        delay=gas['t']-b['t'] if gas else None,gas=gas['d'] if gas else None,
        low=min(p['v'] for p in rows[i:j+1]),yaw=a['yaw'],
        rotation=max((abs(p['yaw']) for p in r if p['yaw'] is not None),default=None))


def analyze(lap,opt):
    length=lap.length
    pad=min(500,length*.45)
    rows=list(lap.window(-pad,length+pad))
    brakes=[event(rows,i,j) for i,j in segments(rows,'brake',opt['on']/100,opt['off']/100,opt['ms']/1000)]
    def complete(start,end):
        return all(end<a+shift or start>b+shift for a,b in lap.gaps for shift in (-length,0,length))
    brakes=[b for b in brakes if complete(b['start'],b['end'])]
    turns=[]
    for i,j in segments(rows,'lat',opt['lat']/100,opt['lat']/200,.35):
        if rows[j]['d']-rows[i]['d']<12 or not complete(rows[i]['d'],rows[j]['d']):
            continue
        # Max lateral curvature proxy. Not a geometric apex.
        p=max(rows[i:j],key=lambda x:abs(x['lat'])/max(30,x['v'])**2)
        turns.append((rows[i]['d'],p['d'],rows[j]['d']))
    zones=[]
    used=set()
    for entry,apex,end in turns:
        e=next((x for x in reversed(brakes) if x['start']<=apex and entry-100<=x['end'] and x['start'] not in used),None)
        if e:
            used.add(e['start'])
        zones.append((e,entry,apex,end))
    for e in brakes:
        if e['start'] not in used:
            zones.append((e,e['start'],None,e['end']+35))
    result=[]
    for e,entry,apex,end in zones:
        start=e['start'] if e else entry
        if not 0<=start<length:
            continue
        r=list(lap.window(start,end+1))
        low=min(r,key=lambda p:p['v'])
        gas=next((p for p in lap.window(e['end'] if e else low['d'],end+80) if (p['gas'] or 0)>.1),None)
        result.append(dict(start=start,apex=apex,end=end,brake=e,entry=r[0]['v'],low=low['v'],
            exit=lap.at(end)['v'],gear=low['gear'],gas=gas['d'] if gas else None,
            yaw=max((abs(p['yaw']) for p in r if p['yaw'] is not None),default=None)))
    return sorted(result,key=lambda z:z['start']),[b for b in brakes if 0<=b['start']<length]

RANGES={'on':(2,90,8),'off':(0,89,3),'ms':(40,1000,120),'lat':(15,200,55),
        'tol':(0,50,3),'ahead':(25,400,120),'behind':(50,600,240),
        'volume':(0,100,35),'hz':(200,2000,750),'gap':(150,5000,750),
        'meters':(5,300,100),'tenths':(1,50,10),'excess':(1,50,8)}
ALARMS=('approach','mark','fast','early','late','slowgas')


def options(data):
    r={k:max(lo,min(hi,int(data.get(k,default)))) for k,(lo,hi,default) in RANGES.items()}
    r['off']=min(r['off'],r['on']-1)
    r['untimed']=bool(data.get('untimed',True))
    r.update({k:bool(data.get(k)) for k in (*ALARMS,'bytime')})
    return r


def diff(a,b):
    return a-b if a is not None and b is not None else None


def report(lap,ref,opt,cross=False):
    if not compatible(lap.meta,ref.meta,cross):
        raise ValueError('Carro ou traçado incompatível')
    current,events=analyze(lap,opt)
    zones,base=analyze(ref,opt)
    out=[]
    for i,z in enumerate(zones):
        prev=zones[i-1]['start']-(ref.length if not i else 0)
        nxt=zones[(i+1)%len(zones)]['start']+(ref.length if i==len(zones)-1 else 0)
        a=max(z['start']-80,(prev+z['start'])/2)
        b=max(nxt-80,(nxt+z['start'])/2)
        b=min(b,z['end']+60)
        loss=lap.at(b)['t']-lap.at(a)['t']-(ref.at(b)['t']-ref.at(a)['t'])
        choices=[(abs(v['start']+shift-z['start']),v,shift) for v in current
                 for shift in (-lap.length,0,lap.length) if a<=v['start']+shift<min(b,z['start']+100)]
        distance,cur,shift=min(choices,key=lambda x:x[0],default=(None,{},0))
        facts=[]
        def note(name,value,unit,threshold):
            if value is not None and abs(value)>threshold:
                facts.append(f'{name} {value:+.2f} {unit}')
        e,r=cur.get('brake'),z['brake']
        if e and r:
            d=e['start']+shift-r['start']
            if abs(d)<=opt['tol']:
                facts.append('Freio no ponto')
            else:
                facts.append(f"Freio {abs(d):.1f} m {'antes' if d<0 else 'depois'}")
            for k,title,u,tol in [('mean','Desaceleração','g',.05),('peak','Pico','p.p.',3),
                    ('trail','Trail','s',.1),('abs','ABS','s',.08),('duration','Frenagem','s',.1)]:
                x=diff(e[k],r[k])
                if x is not None:
                    note(title,x*100 if k=='peak' else x,u,tol)
        if cur:
            note('Mínima',cur['low']-z['low'],'km/h',1)
            note('Yaw no contorno',diff(cur['yaw'],z['yaw']),'°/s',3)
            if e and r:
                note('Liberação do freio',e['end']+shift-r['end'],'m',opt['tol'])
            if cur['gas'] is not None and z['gas'] is not None:
                d=cur['gas']+shift
                note('Acelerador',d-z['gas'],'m',opt['tol'])
                note('Retomada',lap.at(d)['t']-lap.at(a)['t']-ref.at(z['gas'])['t']+ref.at(a)['t'],'s',.05)
        def stats(l):
            rows=[l.at(a),*l.window(a,b),l.at(b)]
            def seconds(key):
                if any(p[key] is None for p in rows):
                    return None
                return sum((y['t']-x['t'])*x[key] for x,y in zip(rows,rows[1:]))
            for p in rows:
                p['coast']=None if None in (p['gas'],p['brake']) else int(max(p['gas'],p['brake'])<.05)
            return seconds('coast'),seconds('tc'),max((abs(p['angle']) for p in rows if p['angle'] is not None),default=None)
        for title,u,x,y in zip(('Rolagem','TC','Esterço máximo'),('s','s','°'),stats(lap),stats(ref)):
            note(title,diff(x,y),u,3 if u=='°' else .08)
        hint=''
        if loss>.04:
            hint='Compare a liberação e a retomada.' if any('Retomada +' in f or 'Rolagem +' in f for f in facts) else 'Revise entrada, linha e estabilidade com condições semelhantes.'
        out.append(dict(number=i+1,a=a,b=b,loss=loss,facts=facts,hint=hint))
    return dict(zones=sorted(out,key=lambda z:-z['loss']),events=events,base=base,
                delta=lap.duration-ref.duration,step=lap.step,refstep=ref.step)

