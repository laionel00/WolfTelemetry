"""Nearby LMU cars in a player-centred, forward-up view."""
import math
import re
import time

COLORS = dict(hyper="#ff5269", lmp2="#51baff", lmp3="#b28aff",
              gt3="#5ceda2", gte="#ffbf52", other="#b8cadf")


def options(raw):
    raw = raw if isinstance(raw, dict) else {}
    try:
        radius = int(raw.get("radius", 20))
    except (ValueError, TypeError, OverflowError):
        radius = 20
    result = dict(radius=max(8, min(60, radius)), nearby_only=bool(raw.get("nearby_only",False)))
    for key, default in COLORS.items():
        color = str(raw.get(key, ""))
        result[key] = color if re.fullmatch("#[0-9a-fA-F]{6}", color) else default
    return result


def category(name):
    token = re.sub("[^A-Z0-9]", "", name.upper())
    if "HYPER" in token or token.startswith(("LMH", "LMDH")):
        return "hyper"
    for key in ("lmp2", "lmp3", "gt3", "gte"):
        if key.upper() in token:
            return key
    return "other"


def heading(car):
    # LMU stores the local rear axis in column Z. Ignore pitch and banking.
    x, z = -car.mOri[0].z, -car.mOri[2].z
    length = math.hypot(x, z)
    if math.isfinite(length) and length > .1:
        return x/length, z/length


def contacts(player, cars, radius, telemetry=()):
    """Pair positions from the same feed, keeping class and status from scoring."""
    live = {v.mID:v for v in telemetry}
    me = live.get(player.mID)
    fast = heading(me) if me is not None else None
    slow = heading(player)
    nearby = []
    for other in cars:
        if other.mID == player.mID or other.mIsPlayer or other.mInGarageStall:
            continue
        rival = live.get(other.mID)
        use_live = fast and rival is not None and heading(rival)
        forward = fast if use_live else slow
        if not forward:
            continue
        fx, fz = forward
        origin = (me if use_live else player).mPos
        p = (rival if use_live else other).mPos
        dx, dz = p.x-origin.x, p.z-origin.z
        distance2 = dx*dx+dz*dz
        if not (0 < distance2 <= radius*radius and abs(p.y-origin.y) < 4.5):
            continue
        right, ahead = fz*dx-fx*dz, fx*dx+fz*dz
        ox, oz = use_live or heading(other) or forward
        name = other.mVehicleClass.split(bytes(1))[0].decode("utf8", "replace")
        nearby.append(dict(id=int(other.mID), vehicle_class=name, x=round(right, 3),
                           ahead=round(ahead, 3), angle=round(math.atan2(fz*ox-fx*oz, fx*ox+fz*oz), 4)))
    return nearby


def draw(canvas, scale, opt, cars, label, clear):
    radius = opt["radius"]
    center, ring = 118, 104
    unit = 91/radius
    def coords(*points):
        return tuple(v*scale for v in points)
    def circle(r, **style):
        canvas.create_oval(*coords(center-r,center-r,center+r,center+r), **style)
    circle(ring, fill="" if clear else "#17191f", outline="#65788e", width=max(1,scale))
    circle(ring/2, outline="#40556c", dash=(3,4))
    if not clear:
        for index in range(1,24):
            if index % 6:
                angle = math.pi*index/12
                dx, dy = math.cos(angle), math.sin(angle)
                canvas.create_line(*coords(center+98*dx,center+98*dy,
                                           center+ring*dx,center+ring*dy),
                                   fill="#707988",width=max(1,scale))
    for side in (-1,1):
        canvas.create_line(*coords(center+side*14,center,center+side*ring,center), fill="#43576e")
        canvas.create_line(*coords(center,center+side*26,center,center+side*ring), fill="#43576e")
    canvas.create_polygon(*coords(118,17,113,24,123,24),fill="#ff902f")

    half_w, half_h = max(4, unit*.98), max(8, unit*2.35)
    def car(cx,cy,angle,color):
        sn,cs = math.sin(angle),math.cos(angle)
        def point(x,y):
            return coords(cx+cs*x-sn*y,cy+sn*x+cs*y)
        hull = [point(x*half_w,y*half_h) for x,y in
                ((-.68,-1),(.68,-1),(1,-.66),(1,.92),(-1,.92),(-1,-.66))]
        canvas.create_polygon(*sum(hull,()),fill=color,outline="#081421",width=max(1,scale))
        canvas.create_line(*point(-half_w*.63,-half_h*.4),*point(half_w*.63,-half_h*.4),
                           fill="#162637",width=max(1,half_h*.24*scale))
    # Smooth discrete scoring updates. Drop departed cars immediately.
    now = time.monotonic()
    last,previous = canvas.__dict__.get("radar_state",(0,{}))
    blend = 1-math.exp(-max(0,now-last)/.055)
    positions = {}
    alerts = {}
    for obj in cars:
        x,a = obj["x"],obj["ahead"]
        old = previous.get(obj["id"])
        angle = obj["angle"]
        raw = (x,a)
        stamp,vx,va = now,0,0
        if old and now-last<.3 and math.hypot(old[0]-x,old[1]-a)<5:
            stamp,vx,va = old[4:]
            dt = now-stamp
            if raw != old[3]:
                stamp,vx,va = now,0,0
                if .04 <= dt <= .3 and math.dist(raw,old[3]) <= 30*dt:
                    vx,va = (x-old[3][0])/dt,(a-old[3][1])/dt
            lead = min(.12,now-stamp)
            x,a = x+vx*lead,a+va*lead
            angle = old[2]+blend*math.remainder(angle-old[2],math.tau)
            x,a = old[0]+blend*(x-old[0]),old[1]+blend*(a-old[1])
        positions[obj["id"]] = x,a,angle,raw,stamp,vx,va
        car(center+x*unit,center-a*unit,angle,opt[category(obj["vehicle_class"])])
        if abs(obj["ahead"])<5 and 1<abs(obj["x"])<6:
            side = 1 if obj["x"]>0 else -1
            alerts[side] = min(alerts.get(side,6),abs(obj["x"]))
    canvas.radar_state = now,positions
    for side,distance in alerts.items():
        tint = "#ff425c" if distance<3.2 else "#ffc159"
        points=[]
        for i in range(-6,7):
            points.extend(coords(center+side*ring*math.cos(i*.095),center+ring*math.sin(i*.095)))
        canvas.create_line(*points,fill=tint,width=5*scale,capstyle="round")
    car(center,center,0,"#ffffff")
    label(118,228,f"{radius} m",11,"#c2d5e8")
