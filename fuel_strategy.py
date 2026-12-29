"""Read-only LMU fuel and virtual energy projections."""
import json
from statistics import mean, median
from collections import deque
from math import ceil, isfinite


def positive(value, maximum):
    return value if isinstance(value, (float,int)) and isfinite(value) and 0<value<=maximum else None


def no_ev(game):
    category = game['scoring'].get('vehicle_class','').upper().replace(' ','').replace('-','')
    return category.startswith(('LMP2','LMP3','LMGTE','GTE'))


def energy_level(game):
    if no_ev(game):
        return None
    ve = game.get('virtual_energy')
    return ve*100 if ve is not None and 0<=ve<=1 else None


def stint_capacity(game, liters, cost):
    capacity = positive(game['scoring'].get('capacity'),500)
    if not capacity:
        return None
    if no_ev(game):
        return capacity
    if liters and cost:
        return min(capacity,100*liters/cost)
    return None


def fuel_preview(path, sample):
    """Use the HUD's measured rates, or LMU estimates before the first laps."""
    game = sample['game']
    rates = None
    valid_laps = 0
    try:
        with path.open('rb') as stream:
            stream.seek(max(0,path.stat().st_size-16384))
            row = json.loads(stream.read().splitlines()[-1])
        if (row['track']==sample['track'] and row['car']==sample['car']
                and row['session']==game['session'] and row['lap']==sample['lap']
                and abs(row['elapsed']-sample['elapsed'])<5):
            rates = row['stint_rates']
            valid_laps = row.get('valid_laps',0)
    except (OSError,ValueError,IndexError,KeyError,TypeError):
        pass
    if not rates:
        import os
        from urllib.request import urlopen
        try:
            port = int(os.environ.get('WOLF_LMU_REST_PORT','6397'))
            with urlopen(f'http://127.0.0.1:{port}/rest/garage/UIScreen/TireManagement',timeout=.55) as res:
                raw = json.load(res)
            rates = Strategy().calculate(sample,raw,dict(last=False,safety=0))['stint_rates']
        except (OSError,ValueError,TypeError,AttributeError):
            rates = [(None,None)]*2
    return [dict(full=stint_capacity(game,f,e),liters=f,energy=None if no_ev(game) else e,valid_laps=valid_laps)
            for f,e in rates]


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
    racing = 10<=game.get('session',0)<=13
    if racing and not leading and sc.get('leader_finished'):
        return 1-own,seconds,0,bool(leader)
    if estimated is None:
        return None,seconds,None,bool(leader)
    if racing and leader:
        to_flag = max(0,ceil(estimated+leader_pos-1e-8)-leader_pos)
        if seconds == 0 and not to_flag and by_laps != 0:
            to_flag = 1
        # Once the leader takes the flag, the player finishes at the next line.
        distance = to_flag*leader/(pace or leader)
        own_laps = max(0,ceil(distance+own-1e-8)-own)
    elif clock_laps is None:
        own_laps = max(0,max_laps-sc.get('completed_laps',0)-own)
    else:
        own_laps = max(0,ceil(seconds/(pace or reference)+own-1e-8)-own)
        if max_laps:
            own_laps = min(own_laps,max(0,max_laps-sc.get('completed_laps',0)-own))
    if racing and own_laps == 0:
        own_laps = 1-own
    return own_laps,seconds,estimated,bool(leader)


def show_fuel(plan,opt):
    if plan.get('state','NORMAL') != 'NORMAL':
        return True
    if not opt.get('near_end') and not opt.get('low_tank'):
        return True
    return any(opt.get(toggle) and plan[metric] is not None and plan[metric]<=opt[limit]
               for toggle,metric,limit in [('near_end','session_laps','end_at'),
                                           ('low_tank','range' if 'range' in plan else 'autonomy','tank_at')])


class Strategy:
    def __init__(self):
        self.identity = self.lap = self.previous = self.start = None
        self.clean = False
        self.laps = deque(maxlen=10)

        self.stats = [[0,0] for _ in range(2)]
        self.consumed = [0.,0.]
        self.added = [0.,0.]
        self.window = None
        self.window_settings = None
        self.state = 'NORMAL'
        self.logged = None

    def observe(self,s):
        game = s['game']
        sc = game['scoring']
        identity = s['track'],s['car'],game['session']
        lap,stamp,fuel = s['lap'],s['elapsed'],s['fuel_l']
        energy = energy_level(game)
        if fuel is None or fuel<0 or stamp is None:
            self.clean = False
            return
        if self.identity!=identity or self.previous is None or stamp<self.previous[0] or lap<self.lap:
            self.__init__()
            self.identity,self.lap = identity,lap
            distance = sc.get('lap_distance_m')
            if distance is not None and 0 <= distance <= 10:
                self.start = stamp,fuel,energy
                self.clean = True
        if self.previous:
            t,f,e = self.previous
            for i,(before,after) in enumerate(((f,fuel),(e,energy))):
                if before is not None and after is not None:
                    self.consumed[i] += max(0,before-after)
                    self.added[i] += max(0,after-before)
            if (stamp-t>2 or fuel>f+.05 or
                (e is not None and energy is not None and energy>e+.5)):
                self.clean = False
        if lap!=self.lap:
            if self.start and self.clean and lap==self.lap+1:
                t,f,e = self.start
                used = f-fuel
                cost = e-energy if e is not None and energy is not None else None
                if 5<stamp-t<3600 and used>.001:
                    row = [used,positive(cost,100),stamp-t]
                    # Reject isolated extremes against established green laps.
                    for i in range(3):
                        values = [r[i] for r in self.laps if r[i]]
                        if len(values)>=4 and row[i]:
                            center = median(values)
                            if abs(row[i]-center)>max(center*.35,5*median(abs(x-center) for x in values)):
                                row[i] = None
                    if row[2] and row[0] and (no_ev(game) or row[1]):
                        self.laps.append(row)
                        for i,value in enumerate(row[:2]):
                            if value:
                                self.stats[i][0] += value
                                self.stats[i][1] += 1
            self.start = (stamp,fuel,energy)
            self.lap = lap
            self.clean = True
        if (sc.get('in_pits') or sc.get('under_yellow') or game.get('game_phase') != 5
                or sc.get('count_lap_flag') in (0,1) or (not no_ev(game) and energy is None)):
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
        series = [[r[i] for r in self.laps if r[i]] for i in range(3)]
        valid_laps = min(5,len(self.laps))
        strategic = opt.get('early',False)
        def estimate(values,fallback):
            if len(values)<5 and fallback:
                return fallback
            return mean(values[-5:]) if values else fallback
        avg_f = estimate(series[0],avg_f)
        avg_e = estimate(series[1],avg_e)
        last_f,last_e,last_time = self.laps[-1] if self.laps else (None,None,None)
        level = energy_level(game)
        use_last = bool(opt['last'] and not strategic and last_f)
        liters = last_f if use_last else avg_f
        cost = (last_e or avg_e) if use_last else avg_e
        if series[2] and (valid_laps==5 or use_last or not pace):
            pace = last_time if use_last else mean(series[2][-5:])
        laps,seconds,session_laps,leader = projection(s,pace,opt.get('use_leader',True))
        safety = float(opt['safety']) if laps is None or laps>0 else 0.0
        total = laps+safety if laps is not None else None
        need = total*liters if total is not None and liters else None
        fuel = s.get('fuel_l')
        left = level if cost else None
        refill = max(0,need-fuel) if need is not None and fuel is not None else None
        energy_need = total*cost if total is not None and left is not None else None
        energy_add = max(0,energy_need-left) if energy_need is not None else None
        capacity = positive(sc.get('capacity'),500)
        autonomy = fuel/liters if liters and fuel is not None and fuel>=0 else None
        ve = left/cost if left is not None else None
        reach = min((v for v in (autonomy,ve) if v is not None),default=None)
        length = positive(game.get('track_length_m'),100000)
        distance = sc.get('lap_distance_m')
        pit = positive(sc.get('pit_distance'),length or 0)
        valid = length and distance is not None and 0<=distance<length
        # Next lap's pit entry is near its end. A stall just after the
        # timing line belongs to the same stop as one just before it.
        to_pit = (1-distance/length + (pit/length if pit else 1)) if valid else None
        if pit and to_pit is not None and pit<length/2:
            to_pit += 1
        rates = (liters,cost if level is not None else None)
        trip = [to_pit*r if r and to_pit is not None else None for r in rates]
        arrival = [v-d if v is not None and d is not None else None for v,d in zip((fuel,level),trip)]
        after = [max(0,total-to_pit)*r if total and r and to_pit is not None else None for r in rates]
        multi = bool((capacity and need and need>capacity) or (not opt.get("fuel_only") and energy_need and energy_need>100))
        percent = opt.get('tank_percent',100)
        settings = (percent,safety,opt.get('early'))
        if settings != self.window_settings:
            self.window_settings = settings
            self.window = None
        full = stint_capacity(game,liters,cost)
        target = full*percent/100 if full else 0
        # Fuel on board leaving the pits, including what remains on arrival.
        can_finish = (target > 0 and after[0] is not None and after[0] <= target + 1e-6
                      and (ve is None or after[1] <= percent + 1e-6))
        done = sc.get('finished') or game.get('game_phase')==8
        critical = (not done and opt.get('critical',True) and reach is not None and
                    reach < opt.get('critical_at',1) + (.02 if self.state=='CRITICAL' else 0))
        eligible = (strategic and valid_laps==5 and 10<=game.get('session',0)<=13 and game.get('game_phase')==5
                    and not sc.get('in_pits') and not sc.get('under_yellow') and not done and valid and capacity and autonomy is not None
                    and fuel<=capacity and (no_ev(game) or ve is not None)
                    and laps and laps>to_pit and to_pit<=reach<laps
                    and can_finish
                    and (not positive(sc.get('max_laps'),10000) or sc.get('completed_laps') is not None)
                    and sc.get('position') and (not opt.get('use_leader',True) or sc['position']==1
                        or (leader and pace and sc.get('leader_distance') is not None
                            and (not positive(sc.get('max_laps'),10000) or sc.get('leader_completed') is not None))))
        if critical:
            self.state = 'CRITICAL'
        elif eligible and (self.window is None or
                           (self.window == s['lap'] and self.state == 'ESTRATÉGICO')):
            self.window = s['lap']
            self.state = 'ESTRATÉGICO'
        else:
            self.state = 'NORMAL'
        hidden = opt.get('fuel_only') or level is None
        return dict(collecting=strategic and valid_laps<5,valid_laps=valid_laps,
                    stint_rates=((avg_f,avg_e),(last_f or avg_f,last_e or avg_e)),
                    strategic_full=full,strategic_target=target if full else None,
                    average=(avg_f,None if hidden else avg_e), last=(last_f,None if hidden else last_e),
                    session_mean=[v/n if n else None for v,n in self.stats],
                    trend=[mean(v[-2:])-mean(v[:-2]) if len(v)>=4 else None for v in series[:2]],
                    selected_last=use_last,ratio=liters/cost if not hidden and cost and liters else None,
                    left=None if hidden else left,seconds=seconds,laps=laps,session_laps=session_laps,
                    leader=leader,need=need,refill=refill,energy_add=None if hidden else energy_add,
                    energy_need=None if hidden else energy_need,
                    safety=safety,multi=multi,pace=pace,autonomy=autonomy,ve_laps=None if hidden else ve,
                    range=reach,state=self.state,capacity=capacity,percent=percent,reserve=opt['safety'],
                    pit_m=pit,trip=trip,arrival=arrival,after=after,window=self.window,finished=bool(done),
                    rates=rates,ev_add=energy_add,ev_range=ve)

    def record(self,path,s,plan):
        marker = (int(s['elapsed'] or 0),s['lap'],self.state,plan['finished'],tuple(round(v,2) for v in self.added))
        if marker == self.logged:
            return
        self.logged = marker
        row = dict(plan,at=s.get('at'),session=s['game']['session'],track=s['track'],car=s['car'],elapsed=s['elapsed'],lap=s['lap'],
                   fuel=s['fuel_l'],ev=energy_level(s['game']),added=self.added,consumed=self.consumed,
                   measured_last=self.laps[-1][:2] if self.laps else None,
                   moving=[mean(v[-5:]) if v else None for v in
                           ([r[i] for r in self.laps if r[i]] for i in (0,1))])
        try:
            if path.exists() and path.stat().st_size>20_000_000:
                path.replace(path.with_suffix('.previous.jsonl'))
            with path.open('a',encoding='utf8') as stream:
                print(json.dumps(row,ensure_ascii=False),file=stream)
        except OSError:
            pass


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
        label(264,204,'EV ATÉ O FIM',12,mint)
        label(264,222,fmt(up(plan['energy_need']),'%',1),20,white)
    if plan.get('collecting') and not plan['finished']:
        note = f"Estratégia · {plan['valid_laps']}/5 voltas válidas"
    elif plan['refill'] is None:
        note = 'Aguardando consumo, ritmo ou duração'
    elif show_ev and plan['state']=='ESTRATÉGICO':
        note = 'Parando na próxima · sair com '+fmt(up(plan['after'][1]),'% EV',1)
    elif plan['multi']:
        note = 'EV total inclui a carga atual' if show_ev else 'Total acima da capacidade do tanque'
    else:
        note = 'Estimativa pela '+('última volta' if plan['selected_last'] else 'média por volta')
    label(182,248,note,13,'#ffc56c' if plan['multi'] else dim)
