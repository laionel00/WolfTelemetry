"""Read references away from Tk. No disk writes during driving."""
import io
import math
import sqlite3
import struct
import wave
from collections import deque
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from functools import lru_cache
from coach import analyze, compatible, point
from coach_store import identity, prefs, select

PANELS={'analyzer':(434,314),'corner':(402,172),'live':(484,390)}
GREEN,RED,GRAY,AMBER,WHITE='#47dfad','#ff6179','#98b6cb','#ffc35a','#eef7ff'


def fetch(db,target,previous=None):
    with closing(sqlite3.connect(db.as_uri()+'?mode=ro',uri=True,timeout=2)) as c:
        c.row_factory=sqlite3.Row
        p=prefs(c)
        token=(p,c.execute('SELECT max(id),count(*),max(captured_at) FROM lap_times WHERE valid=1').fetchone()[:],
               c.execute('SELECT max(id) FROM sessions').fetchone()[0],
               c.execute('SELECT count(*),sum(hidden) FROM coach_library').fetchone()[:])
        if token==previous:
            return None
        key,lap=select(c,p,target)
        return key,lap,analyze(lap,p['opt'])[0],p,token


@lru_cache(maxsize=16)
def sound(hz,volume):
    stream=io.BytesIO()
    with wave.open(stream,'wb') as f:
        f.setparams((1,2,16000,0,'NONE',''))
        f.writeframes(b''.join(struct.pack('<h',round(volume*250*math.sin(i*hz*math.pi/8000)*min(1,i/80,(1600-i)/100))) for i in range(1600)))
    return stream.getvalue()


def play(hz,volume):
    import winsound
    winsound.PlaySound(sound(hz,volume),winsound.SND_MEMORY)


class Live:
    def __init__(self,db):
        self.db=db.resolve()
        self.worker=ThreadPoolExecutor(max_workers=1)
        self.audio=ThreadPoolExecutor(max_workers=1)
        self.last_audio=-10
        self.token=None
        self.pending=None
        self.context=None
        self.reason="Carregando referência…"
        self.lap=None
        self.history=deque(maxlen=2400)
        self.reset()

    def reset(self):
        self.history.clear()
        self.candidate=self.braked=self.gas=self.zone=self.low=None
        self.alerts=set()
        self.current=None
        self.active=None
        self.previous_elapsed=None

    def alert(self,name,now):
        if name in self.alerts or not self.opt[name]:
            return
        self.alerts.add(name)
        if now-self.last_audio>=self.opt['gap']/1000:
            hz=self.opt['hz']
            self.audio.submit(play,int(hz*{'mark':1.5,'fast':.65,'early':.8,'late':1.25,'slowgas':.7}.get(name,1)),self.opt['volume'])
            self.last_audio=now

    def update(self,s,now,audible):
        sc=s['game']['scoring']
        target=identity(s)
        p=point(s)
        d=p['d']
        self.blocked=None
        untimed=sc.get('count_lap_flag')!=2 or p['t'] is None or p['t']<0
        if untimed:
            p['t']=s.get('elapsed')
        if (sc.get('in_pits') or sc.get('in_garage')
                or None in (d,p['t'],p['v'],p['brake'],p['gas'],target['length'])
                or not 0<=d<=target['length'] or p['t']<0):
            if sc.get('in_pits') or sc.get('in_garage'):
                self.blocked='Aguardando saída dos boxes'
            else:
                self.blocked='Aguardando posição e tempo do LMU'
            self.reset()
            return
        if self.previous_elapsed is not None and s['elapsed']<self.previous_elapsed:
            self.context=None
        self.previous_elapsed=s['elapsed']
        ctx=(target,s['game'].get('session'))
        if ctx!=self.context:
            self.context=ctx
            self.lap=None
            self.reason="Carregando referência…"
            self.next_read=0
            self.token=None
            self.reset()
        if self.pending and self.pending.done():
            if self.pending_ctx==ctx:
                try:
                    result=self.pending.result()
                    if result is not None:
                        key,lap,zones,pref,self.token=result
                        if not self.lap or (key,pref)!=(self.key,self.pref):
                            self.reset()
                        self.key,self.lap,self.zones,self.pref,self.opt=key,lap,zones,pref,pref['opt']
                except (ValueError,KeyError,TypeError,sqlite3.Error,IndexError,OverflowError) as exc:
                    self.reason=str(exc)[:44] if isinstance(exc,ValueError) else 'Falha ao ler a referência local' 
                    self.token=None
                    self.lap=None
                    self.reset()
            self.pending=None
        if not self.pending and (now>=self.next_read or getattr(self,'lap_no',None)!=s['lap']):
            self.lap_no=s['lap']
            self.pending_ctx=ctx
            self.pending=self.worker.submit(fetch,self.db,target,self.token)
            self.next_read=now+5
        if not self.lap:
            return
        if untimed and not self.opt['untimed']:
            self.blocked='Volta de saída ou sem tempo válido'
            self.reset()
            return
        if self.current and self.untimed!=untimed:
            self.reset()
        self.untimed=untimed
        prev=self.current
        if self.current:
            if (s['lap']!=self.counter or d<prev['d']-2 or p['t']<prev['t'] or
                    d-prev['d']>max(35,160*(p['t']-prev['t'])+12)):
                self.reset()
                prev=None
        self.previous_elapsed=s['elapsed']
        self.current=p
        self.counter=s['lap']
        self.ref=self.lap.at(d)
        self.delta=p['t']-self.ref['t']
        if not self.history or d>self.history[-1]['d']:
            self.history.append(p)
        while self.history and self.history[0]['d']<d-700:
            self.history.popleft()
        if not self.zones:
            return
        length=self.lap.length
        choices=[(i,z,offset) for offset in (-length,0,length) for i,z in enumerate(self.zones)
                 if z['end']+offset+35>=d]
        # A long corner can overlap the approach to the next braking point.
        braking=[item for item in choices if item[1]['brake']]
        i,z,shift=braking[0] if self.lap.meta.get('ideal') and braking else choices[0]
        lead=p['v']/3.6*self.opt['tenths']/10 if self.opt['bytime'] else self.opt['meters']
        for idx,zone,offset in braking:
            point_d=zone['start']+offset
            if point_d <= z['start']+shift:
                continue
            if point_d > d+max(80,lead) or (z['brake'] and d < z['brake']['end']+shift):
                break
            i,z,shift=idx,zone,offset
        if self.zone!=(i,shift):
            self.zone=(i,shift)
            self.candidate=self.braked=self.gas=self.low=None
            self.alerts.clear()
        self.active=z
        start=z['start']+shift
        self.distance=start-d
        self.apex=z['apex']+shift-d if z['apex'] is not None else None
        anchor=next((h for h in self.history if h['d']>=start-60),None)
        self.local=self.delta-anchor['t']+self.lap.at(anchor['d'])['t'] if anchor and d>=start else None
        opt=self.opt
        if self.distance<=80:
            self.low=min(self.low if self.low is not None else p['v'],p['v'])
            if z['brake'] and self.braked is None:
                if p['brake']>=opt['on']/100 and not self.candidate:
                    self.candidate=p
                if p['brake']<=opt['off']/100:
                    self.candidate=None
                if self.candidate and p['t']-self.candidate['t']>=opt['ms']/1000:
                    self.braked=self.candidate['d']-start
            if z['gas'] is not None and self.gas is None and p['gas']>.1 and len(self.history)>1 and self.history[-2]['gas']<=.1 and d>=start:
                self.gas=d-shift-z['gas']
        if not audible:
            return
        if z['brake']:
            if 0<self.distance<=lead and self.braked is None:
                self.alert('approach',now)
            if prev and prev['d']<start<=d:
                self.alert('mark',now)
                if p['v']-z['entry']>opt['excess']:
                    self.alert('fast',now)
            if self.braked is not None and abs(self.braked)>opt['tol']:
                self.alert('early' if self.braked<0 else 'late',now)
        if z['gas'] is not None and self.gas is None and d-shift-z['gas']>opt['tol'] and p['gas']<=.1:
            self.alert('slowgas',now)
        if self.gas is not None and self.gas>opt['tol']:
            self.alert('slowgas',now)


def fmt(x,n=0):
    return '—' if x is None else f'{x:.{n}f}'


def analyzer(s,label,box,factor=1):
    sc=s['game']['scoring']
    g=s['game']
    label(217,37,f"{fmt(s['speed_kmh']*factor)} km/h   Pedal {fmt(100*s['brake'])}%   Bias D {fmt(100*s['brake_bias_front'])}%",13)
    box(187,67,60,155,'#244259')
    box(196,90,42,49,'#0c1d2e')
    box(196,171,42,34,'#0c1d2e')
    label(217,103,'ABS',13)
    label(217,122,'ATIVO' if s['abs_active'] else 'OFF',13,RED if s['abs_active'] else GREEN)
    label(217,157,'Mapa',12,GRAY)
    label(217,187,fmt(sc.get('abs_map')),18)
    for i,(name,w) in enumerate(s['wheels'].items()):
        x,y=92+250*(i%2),57+92*(i//2)
        slip=w.get('slip')
        status,color='S/ SLIP',GRAY
        if slip is not None:
            status,color=('TRAVA?',RED) if slip<=-.85 and s['brake']>.08 else ('SLIP ALTO',RED) if abs(slip)>.25 else ('ATENÇÃO',AMBER) if abs(slip)>.12 else ('OK',GREEN)
        box(169 if i%2==0 else 250,y+10,15,52,color)
        label(x,y+5,f'{name} · {status}',13,color)
        pressure=w.get('applied')
        label(x,y+23,'Pressão '+(fmt(100*pressure)+'%' if pressure is not None else '—'),13)
        label(x,y+40,f"F {fmt(w['brake_c']-273.15 if w['brake_c'] is not None else None)}°  P {fmt(w['carcass_c'])}°",12)
        label(x,y+57,fmt(w.get('omega'))+' rad/s',12,GRAY)
        label(x,y+73,'Slip est. '+(fmt(100*slip)+'%' if slip is not None else '—'),12,color)
    label(217,242,f"Desac. {fmt(-g['g_longitudinal'] if g.get('g_longitudinal') is not None else None,2)} g    Lateral {fmt(g.get('g_lateral'),2)} g",13)
    label(217,263,f"Yaw {fmt(sc.get('yaw'),1)}°/s   Volante {fmt(sc.get('angle'))}°",13)
    label(217,285,'ABS por roda e redução · Indisponíveis',12,GRAY)
    label(217,301,'F disco · P carcaça · Trava? estimativa',11,GRAY)


CORNER_FIELDS=('title','lap_time','number','cue','entry','low','exit','apex','gear','peak',
               'brake_time','min_delta','gas_delta','samples','notice')


def lap_time(seconds):
    ticks=math.floor(seconds*100+.500000001)
    return f'{ticks//6000}:{ticks//100%60:02}.{ticks%100:02}'


def corner_options(item):
    opts={k:bool(item.get(k,True)) for k in CORNER_FIELDS}
    opts['yellow']=str(item.get('yellow','50'))
    if opts['yellow'] not in ('0','20','30','50'):
        opts['yellow']='50'
    if not any(opts[k] for k in CORNER_FIELDS):
        opts['cue']=True
    return opts


def corner_rows(opt):
    groups=(('title','lap_time'),('number','cue'),('entry','low','exit'),
            ('apex','gear','peak'),('brake_time',),('min_delta','gas_delta'),('samples',),('notice',))
    return [g for g in groups if any(opt[k] for k in g)]


def corner_height(opt):
    return 26+sum(32 if 'cue' in group else 22 for group in corner_rows(opt))


def corner_panel(live,opt,label,box,cross,factor=1):
    x=201
    groups=corner_rows(opt)
    height=corner_height(opt)
    zone=live.active
    if not zone:
        label(x,height/2,'Sem curva detectada')
        return
    e=zone['brake']
    near=e and live.braked is None and 0<live.distance<=int(opt['yellow'])
    if near:
        box(0,0,402,4,AMBER)
        box(0,height-4,402,4,AMBER)
    msg='Sem freio na referência'
    if e:
        msg=f'Freio em {live.distance:.0f} m' if live.distance>0 else 'Zona de frenagem'
        if live.braked is not None:
            msg='No ponto' if abs(live.braked)<=live.opt['tol'] else f"{abs(live.braked):.0f} m "+('antes' if live.braked<0 else 'depois')
    values=dict(title='Treino · sem tempo' if getattr(live,'untimed',False) else 'Wolf Corner Coach',lap_time=('Ideal ' if live.lap.meta.get('ideal') else 'Ref. ')+lap_time(live.lap.duration),
        brake_time=(f"Frear em {lap_time(live.lap.at(e['start'])['t'])}  ·  Duração {e['duration']:.2f} s" if e else ''),
        number=f'C{live.zone[0]+1}',cue=msg,entry=f"Entrada {fmt(zone['entry']*factor if zone['entry'] is not None else None)}",
        low=f"Mín {fmt(zone['low']*factor if zone['low'] is not None else None)}",exit=f"Saída {fmt(zone['exit']*factor if zone['exit'] is not None else None)}",
        apex=f"Ápice est. {fmt(live.apex)} m",gear=f"Marcha {fmt(zone['gear'])}",
        peak=f"Freio {fmt(e['peak']*100)}%" if e else '',
        min_delta='',gas_delta='',samples=f'Amostras ref. ≈ {live.lap.step:.1f} m · ordem estimada',
        notice='A referência não garante aderência.')
    if live.low is not None and live.distance<0:
        values['min_delta']=f"Mín Δ {(live.low-zone['low'])*factor:+.1f} km/h"
        if live.gas is not None:
            values['gas_delta']=f'Acel. Δ {live.gas:+.0f} m'
    y=14
    for group in groups:
        cue='cue' in group
        h=32 if cue else 22
        text='   '.join(values[k] for k in group if opt[k] and values[k])
        if text:
            if 'entry' in group:
                text+=' km/h'
            color=WHITE if group[0] in ('entry','min_delta','title') else GRAY
            if cue:
                color=AMBER if near else GREEN
                if near:
                    box(9,y,384,h,'#493812')
            if 'notice' in group:
                color=AMBER
            label(x,y+h/2,text,19 if cue else 11 if len(group)==1 else 13,color)
        y+=h
    if cross:
        label(x,9,'OUTRO CARRO · mesma classe',10,AMBER)


def render(c,key,s,label,box,z,options=None):
    factor=1/1.609344 if getattr(c,"display",{}).get("speed")=="mph" else 1
    if key=='analyzer':
        return analyzer(s,label,box,factor)
    live=c.coach
    x=PANELS[key][0]/2
    opt=corner_options(options or {}) if key=='corner' else None
    if not isinstance(live,Live) or not live.current:
        blocked=getattr(live,'blocked',None) if isinstance(live,Live) else None
        reason=blocked or (live.reason if isinstance(live,Live) else 'Carregando referência…')
        h=corner_height(opt) if opt else 170
        label(x,h/2,reason,13,AMBER)
        if h>=96:
            label(x,h/2-24,str(identity(s)['car'])[:42],13,WHITE)
            hint='Inicie uma volta válida na pista' if blocked else 'Confira a seleção em Voltas de Referência'
            label(x,h/2+24,hint,12,GRAY)
        return
    p,r=live.current,live.ref
    cross=not compatible(identity(s),live.lap.meta)
    if key=='corner':
        return corner_panel(live,opt,label,box,cross,factor)
    label(x,23,('OUTRO CARRO · ' if cross else '')+('Ideal ' if live.lap.meta.get('ideal') else 'Ref. ')+lap_time(live.lap.duration),11,AMBER if cross else GRAY)
    d=p['d']
    dv=p['v']-r['v']
    label(x,43,f"{p['v']*factor:.0f} / {r['v']*factor:.0f} km/h  {dv*factor:+.1f}   M {fmt(p['gear'])}/{fmt(r['gear'])}",16,GREEN if dv>0 else RED if dv<0 else GRAY)
    nxt=min(((a['start']-d)%live.lap.length for a in live.zones if a['brake']),default=None)
    timing='Treino · sem tempo' if live.untimed else f"Δ {live.delta:+.3f}s  Curva {fmt(live.local,3)}s"
    label(x,65,f"{timing}  Freio {fmt(nxt)}m",13)
    start=d-live.opt['behind']
    end=d+live.opt['ahead']
    def px(m):
        return 79+393*(m-start)/(end-start)
    box(px(d),85,2,277,'#ff902f')
    ref=[live.lap.at(start+(end-start)*i/120) for i in range(121)]
    actual=[a for a in live.history if start<=a['d']<=d]
    for i,(name,ch,lo,hi,color) in enumerate([
        ('km/h','v',0,350,'#4eacff'),('Freio','brake',0,1,RED),('Acel','gas',0,1,GREEN),
        ('Volante','angle',-180,180,AMBER),('Marcha','gear',-1,9,GREEN),('G long','long',-4,4,RED),
        ('G lat','lat',-4,4,'#4eacff'),('Yaw','yaw',-90,90,AMBER),('ABS','abs',0,1,RED),('TC','tc',0,1,GREEN)]):
        y=84+28*i
        label(38,y+11,name,12,color)
        box(79,y+24,393,1,'#343b46')
        for rows,stroke,dash in ((ref,'#bfcad9',(4,4)),(actual,color,None)):
            pts=[]
            for a in rows:
                v=a[ch]
                if v is None:
                    if len(pts)>=4:
                        c.create_line(*pts,fill=stroke,dash=dash,width=max(1,z*1.6))
                    pts=[]
                    continue
                xx=px(a['d'])*z
                if ch in ('gear','abs','tc') and pts:
                    pts.extend((xx,pts[-1]))
                pts.extend((xx,(y+21-19*max(0,min(1,(v-lo)/(hi-lo))))*z))
            if len(pts)>=4:
                c.create_line(*pts,fill=stroke,dash=dash,width=max(1,z*1.6))
    label(x,375,f"−{live.opt['behind']} m    ┄ Referência    +{live.opt['ahead']} m",12,GRAY)

