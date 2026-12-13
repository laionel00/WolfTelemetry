"""Read-only LMU fuel and virtual energy projections."""
from collections import deque
from math import ceil, isfinite


def positive(value, maximum):
    return value if isinstance(value, (float,int)) and isfinite(value) and 0<value<=maximum else None


def energy_level(game):
    category = game['scoring'].get('vehicle_class','').upper().replace(' ','').replace('-','')
    if category.startswith(('LMP2','LMP3','LMGTE','GTE')):
        return None
    ve = game.get('virtual_energy')
    return ve*100 if ve is not None and 0<=ve<=1 else None


def projection(sample, pace, use_leader=True):
    """Clock laps are fractional. Fuel covers our crossing after the leader finishes."""
    game = sample['game']
    sc = game['scoring']
    length = game.get('track_length_m')
    def progress(distance):
        if game.get('game_phase') in (0,1,2,3,4) or not length or length<=0 or distance is None:
            return 0
        return min(1,max(0,distance/length))

    if game.get('game_phase')==8 or sc.get('finished'):
        return 0,0,0,False
    own = progress(sc.get('lap_distance_m'))
    end = positive(sc.get('session_end'),172800)
    elapsed = sc.get('session_elapsed')
    seconds = max(0,end-max(0,elapsed)) if end and elapsed is not None else None
    max_laps = positive(sc.get('max_laps'),10000)
    leading = sc.get('position')==1
    leader = positive(sc.get('leader_pace'),3600) if use_leader and not leading else None
    if leading and not pace:
        pace = positive(sc.get('leader_pace'),3600)
    reference = leader or pace
    leader_pos = progress(sc.get('leader_distance')) if leader else own
    completed = sc.get('leader_completed') if leader else None
    if completed is None:
        completed = sc.get('completed_laps',0)
    by_laps = max(0,max_laps-completed-leader_pos) if max_laps else None
    clock_laps = seconds/reference if seconds is not None and reference else None
    estimated = clock_laps
    if by_laps is not None:
        estimated = min(by_laps,clock_laps) if clock_laps is not None else by_laps
    racing = game.get('session',0)>=10
    if racing and not leading and sc.get('leader_finished'):
        return 1-own,seconds,0,bool(leader)
    if estimated is None:
        return None,seconds,None,bool(leader)
    if racing and leader:
        to_flag = max(0,ceil(estimated+leader_pos-1e-8)-leader_pos)
        # Once the leader takes the flag, the player finishes at the next line.
        distance = to_flag*leader/(pace or leader)
        own_laps = max(0,ceil(distance+own-1e-8)-own)
    elif clock_laps is None:
        own_laps = max(0,max_laps-sc.get('completed_laps',0)-own)
    else:
        own_laps = max(0,ceil(seconds/(pace or reference)+own-1e-8)-own)
        if max_laps:
            own_laps = min(own_laps,max(0,max_laps-sc.get('completed_laps',0)-own))
    return own_laps,seconds,estimated,bool(leader)


def show_fuel(plan,opt):
    if not opt.get('near_end') and not opt.get('low_tank'):
        return True
    return any(opt.get(toggle) and plan[metric] is not None and plan[metric]<=opt[limit]
               for toggle,metric,limit in [('near_end','session_laps','end_at'),
                                           ('low_tank','autonomy','tank_at')])


class Strategy:
    def __init__(self):
        self.identity = self.lap = self.previous = self.start = None
        self.clean = False
        self.laps = deque(maxlen=10)

    def observe(self,s):
        game = s['game']
        sc = game['scoring']
        identity = s['track'],s['car'],game['session']
        lap,stamp,fuel = s['lap'],s['elapsed'],s['fuel_l']
        energy = energy_level(game)
        if fuel is None or fuel<0 or stamp is None:
            self.clean = False
            return
        if self.identity!=identity or stamp<self.previous[0] or lap<self.lap:
            self.__init__()
            self.identity,self.lap = identity,lap
        if self.previous:
            t,f,e = self.previous
            if (stamp-t>2 or fuel>f+.05 or
                (e is not None and energy is not None and energy>e+.5)):
                self.clean = False
        if lap!=self.lap:
            if self.start and self.clean and lap==self.lap+1:
                t,f,e = self.start
                used = f-fuel
                cost = e-energy if e is not None and energy is not None else None
                if 5<stamp-t<3600 and used>.001:
                    self.laps.append((used,positive(cost,100),stamp-t))
            self.start = (stamp,fuel,energy)
            self.lap = lap
            self.clean = True
        if sc.get('in_pits') or game.get('game_phase') in (0,1,2,3,4,7):
            self.clean = False
        self.previous = stamp,fuel,energy

    def calculate(self,s,raw,opt):
        game = s['game']
        sc = game['scoring']
        usage = (raw or {}).get('expectedUsage') or {}
        avg_f = positive(usage.get('fuelConsumption'),500)
        avg_e = positive(usage.get('virtualEnergyFractionPerLap'),1)
        avg_e = avg_e*100 if avg_e else None
        pace = positive(sc.get('estimated_lap'),3600) or positive(sc.get('best_lap'),3600)
        if self.laps:
            avg_f = avg_f or sum(r[0] for r in self.laps)/len(self.laps)
            energy = [r[1] for r in self.laps if r[1]]
            if not avg_e and energy:
                avg_e = sum(energy)/len(energy)
            pace = sum(r[2] for r in self.laps)/len(self.laps)
        last_f,last_e,last_time = self.laps[-1] if self.laps else (None,None,None)
        level = None if opt.get('fuel_only') else energy_level(game)
        if level is None:
            avg_e = last_e = None
        use_last = bool(opt['last'] and last_f)
        liters = last_f if use_last else avg_f
        cost = (last_e or avg_e) if use_last else avg_e
        if use_last:
            pace = last_time
        laps,seconds,session_laps,leader = projection(s,pace,opt.get('use_leader',True))
        safety = float(opt['safety']) if laps is None or laps>0 else 0.0
        total = laps+safety if laps is not None else None
        need = total*liters if total is not None and liters else None
        fuel = s.get('fuel_l')
        left = level if cost else None
        refill = max(0,need-fuel) if need is not None and fuel is not None else None
        energy_add = max(0,total*cost-left) if total is not None and left is not None else None
        capacity = positive(sc.get('capacity'),500)
        multi = bool((capacity and need and need>capacity) or (total and cost and total*cost>100))
        return dict(average=(avg_f,avg_e), last=(last_f,last_e), selected_last=use_last,
                    ratio=liters/cost if cost and liters else None, left=left,
                    seconds=seconds,laps=laps,session_laps=session_laps,leader=leader,need=need,refill=refill,energy_add=energy_add,
                    safety=safety,multi=multi,pace=pace,autonomy=fuel/liters if liters and fuel is not None else None,
                    ve_laps=left/cost if left is not None else None)


def draw_fuel(plan,s,label,box):
    dim,mint,white = '#a6bbce','#49e4bd','#eff8ff'
    def fmt(value,unit='',decimals=2):
        return '—' if value is None else f'{value:.{decimals}f}{unit}'
    def up(value):
        return max(0,ceil(value*10-1e-8)/10) if value is not None else None
    def ratio(row):
        return fmt(row[0]/row[1]) if all(row) else '—'
    box(7,7,350,42,'#163349')
    show_ev = plan['left'] is not None
    x_fuel = 83 if show_ev else 182
    label(x_fuel,21,'COMBUSTÍVEL',12,dim)
    label(x_fuel,38,fmt(s['fuel_l'],' L'),18,white)
    if show_ev:
        label(263,21,'ENERGIA VIRTUAL',12,dim)
        label(263,38,fmt(plan['left'],'%',1),18,white)
    columns = (53,147,231,316) if show_ev else (95,260)
    for x,name in zip(columns,('Consumo','L/volta','EV/volta','L/% EV')):
        label(x,64,name,12,dim)
    for i,(name,row) in enumerate([('Média',plan['average']),('Última',plan['last'])]):
        y=85+i*24
        tint=mint if bool(i)==plan['selected_last'] else white
        if tint==mint:
            box(7,y-10,350,21,'#123a39')
        for x,text in zip(columns,(name,fmt(row[0]),fmt(row[1],'%'),ratio(row))):
            label(x,y,text,15,tint)
    autonomy = fmt(plan['autonomy'],' v (L)' if show_ev else ' voltas',1)
    if show_ev:
        autonomy+='   '+fmt(plan['ve_laps'],' v',1)+' (EV)'
    label(182,133,'Autonomia   '+autonomy,13,dim)
    seconds = plan['seconds']
    clock = '—' if seconds is None else f'{int(seconds)//60}:{int(seconds)%60:02}'
    mode = 'Corrida' if s['game']['session']>=10 else 'Sessão'
    margin = (f" + {plan['safety']:g} reserva".replace('.',',') if plan['safety'] else '')
    source = 'ritmo líder' if plan['leader'] else 'tempo de prova'
    if s['game']['scoring'].get('position')==1:
        source = 'P1 · seu ritmo'
    estimate = fmt(plan['session_laps'],' voltas',2).replace('.',',')
    label(182,155,f'{mode} {clock} · {estimate} · {source}',12,white)
    label(182,177,fmt(plan['laps'],' v',2).replace('.',',')+margin+' · '+fmt(up(plan['need']),' L',1)+' até o fim',13,dim)
    box(7,191,350,43,'#113b39')
    label(x_fuel,204,'ABASTECER',12,mint)
    label(x_fuel,222,fmt(up(plan['refill']),' L',1),20,white)
    if show_ev:
        label(264,204,'ADICIONAR EV',12,mint)
        label(264,222,fmt(up(plan['energy_add']),'%',1),20,white)
    if plan['refill'] is None:
        note = 'Aguardando consumo, ritmo ou duração'
    elif plan['multi']:
        note = 'Total restante · dividir entre paradas'
    else:
        note = 'Estimativa pela '+('última volta' if plan['selected_last'] else 'média por volta')
    label(182,248,note,13,'#ffc56c' if plan['multi'] else dim)
