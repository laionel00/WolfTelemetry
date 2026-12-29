"""Shared display preferences and optional HUD telemetry."""
import ctypes
import json
import re
import struct
import ipaddress
from pathlib import Path
import threading
import time

ICONS = dict(brakes="◉", damage="🛡", engine="🌡", gear="⚙", lift="↗",
             pedals="▥", delta="Δ", wheel="☸", trace="📈", tyres="◎",
             weather="☀", fuel="⛽", analyzer="🔍", corner="↱", live="⏱", network="📶", radar="◉")
EN = dict(zip(ICONS, ("Brakes", "Damage", "Engine", "Gear", "Lift & coast",
    "Pedals", "Speed delta", "Steering", "History", "Tyres", "Weather", "Fuel",
    "Brake analyzer", "Corner coach", "Live reference", "Connection", "Proximity radar")))
LOCK = threading.Lock()


def cg_profiles(folder, update=None):
    """Per-model calibration, independent of the local server port."""
    path = folder / 'cg_profiles.json'
    with LOCK:
        try:
            profiles = json.loads(path.read_text(encoding='utf8'))
        except FileNotFoundError:
            profiles = {}
        if not isinstance(profiles, dict):
            raise ValueError('Perfis inválidos')
        if update is not None:
            model, values = update['model'], update['values']
            if not isinstance(model, str) or not 0 < len(model.strip()) <= 180:
                raise ValueError('Modelo inválido')
            fields = {'mass','front','base','radius','lift','raised','known','frontRef','rearRef','tilt'}
            if not isinstance(values, dict) or not values.keys() <= fields or any(
                type(v) not in (int, float) or not 0 <= v <= 100000 for v in values.values()
            ):
                raise ValueError('Calibração inválida')
            if values:
                profiles[model] = values
            else:
                profiles.pop(model, None)
            temp = path.with_suffix('.tmp')
            temp.write_text(json.dumps(profiles, allow_nan=False), encoding='utf8')
            temp.replace(path)
        return profiles


def settings(folder, update=None):
    path = folder / "display.json"
    with LOCK:
        try:
            data = json.loads(path.read_text(encoding="utf8"))
            if not isinstance(data, dict):
                data = {}
        except (OSError, ValueError):
            data = {}
        data.pop("background",None)
        if update is not None:
            if not isinstance(update, dict):
                raise ValueError("settings")
            for key, choices in dict(lang=("pt","en"), speed=("km/h","mph"),
                                     temp=("°C","°F"), icons=("both","only"),
                                     font=("Consolas","Segoe UI","Arial","Tahoma"), outline=("1","2","0")).items():
                if key in update:
                    if update[key] not in choices:
                        raise ValueError(key)
                    data[key] = update[key]
            if "capture" in update:
                if not isinstance(update["capture"], list):
                    raise ValueError("capture")
                data["capture"] = [k for k in ICONS if k in update["capture"]]
            folder.mkdir(parents=True, exist_ok=True)
            tmp = path.with_suffix(".tmp")
            tmp.write_text(json.dumps(data), encoding="utf8")
            tmp.replace(path)
        if not isinstance(data.get("capture",[]),list):
            data["capture"]=[]
        if "capture" in data:
            data["capture"]=[k for k in ICONS if k in data["capture"]]
        return data


def game_fps():
    # RTSS v2 application entries. Never create a mapping if RTSS is absent.
    if not hasattr(ctypes, "windll"):
        return
    api = ctypes.WinDLL("kernel32")
    api.OpenFileMappingW.restype = ctypes.c_void_p
    name = "RTSSSharedMemoryV2"
    handle = api.OpenFileMappingW(4, False, name)
    if not handle:
        return
    try:
        api.MapViewOfFile.restype = ctypes.c_void_p
        def read(size):
            address = api.MapViewOfFile(ctypes.c_void_p(handle),4,0,0,ctypes.c_size_t(size))
            if not address:
                raise OSError("RTSS mapping")
            try:
                return ctypes.string_at(address,size)
            finally:
                api.UnmapViewOfFile(ctypes.c_void_p(address))
        sig, version, size, offset, count = struct.unpack("<5I",read(20))
        if sig != 0x52545353 or version >> 16 != 2 or size < 280:
            return
        length = offset + size * count
        if not 20 <= length <= 128*1024*1024:
            return
        view = read(length)
        for i in range(min(count,1024)):
            pid,exe,flags,start,end,frames = struct.unpack_from("<I260s4I",view,offset+i*size)
            if pid and exe.split(bytes(1))[0].lower().endswith(b"le mans ultimate.exe"):
                span = (end-start) & 0xffffffff
                if span and ((api.GetTickCount()-end) & 0xffffffff) < 5000:
                    return round(1000*frames/span)
    except (ValueError, OSError, struct.error):
        return
    finally:
        api.CloseHandle(ctypes.c_void_p(handle))


class SessionPing:
    """Read only LMU client sync measurements for the current server."""
    join = re.compile(rb'\[NETLOG\] Joining ([0-9.]+):(\d+)')
    sync = re.compile(rb'\[NETLOG\].*?\bet=([\d.]+).*?\bping:\s*([\d.]+)')

    def __init__(self):
        self.protected = False
        self.path = None
        self.process = None
        self.offset = 0
        self.server = self.last = self.file_id = None

    def update(self, path, server, elapsed):
        with path.open("rb") as stream:
            stat = path.stat()
            identity = path,stat.st_ino,stat.st_ctime_ns
            if self.file_id != identity or stat.st_size < self.offset:
                self.protected = False
                self.file_id = identity
                self.offset = 0
                self.last = self.server = None
            stream.seek(self.offset)
            for line in stream:
                if not line.endswith(b"\n"):
                    break
                self.offset += len(line)
                if b"NetCommClien" not in line:
                    continue
                if b"[NETLOG] Calling Shutdown" in line:
                    self.server = self.last = None
                    self.protected = False
                    continue
                if b"[NETLOG] Joining a protected server" in line:
                    self.protected = self.server is not None
                    continue
                match = self.join.search(line)
                if match:
                    self.protected = False
                    self.server = (match[1].decode(),int(match[2]))
                    self.last = None
                elif b"ping:" in line and (match := self.sync.search(line)):
                    try:
                        stamp,seconds = map(float,match.groups())
                        if 0 < seconds < 60:
                            self.last = stamp,round(seconds*1000)
                    except ValueError:
                        continue
        # Protected sessions can use a relay distinct from the scoring IP.
        if not self.server or (not self.protected and self.server[0] != server[0]) or not self.last or elapsed is None:
            return None,None
        stamp,ms = self.last
        age = elapsed-stamp
        if not -3 <= age < 900:
            return None,None
        return ms,max(0,round(age))

    def read(self, server, elapsed):
        import psutil
        if not server:
            return None,None
        if self.process is None or not self.process.is_running():
            self.process = next((p for p in psutil.process_iter(['name'])
                                 if (p.info['name'] or '').lower() == 'le mans ultimate.exe'), None)
            self.path = None
        if self.process is None:
            return None,None
        try:
            folder = Path(self.process.exe()).parent/'UserData'/'Log'
            started = self.process.create_time()
        except psutil.Error:
            self.process = None
            return None,None
        # LMU can rotate timestamped traces while an old trace.txt remains.
        latest = 0
        self.path = None
        for path in folder.glob('trace*.txt'):
            if not re.fullmatch(r'trace(?:_[0-9_-]+)?\.txt',path.name,re.I):
                continue
            try:
                modified = path.stat().st_mtime_ns
            except FileNotFoundError:
                continue
            if modified >= started*1e9 and modified > latest:
                latest,self.path = modified,path
        if not self.path:
            return None,None
        address,port=server
        return self.update(self.path,(str(ipaddress.IPv4Address(address)),port),elapsed)


class Connection:
    def __init__(self):
        self.values = dict(ping_ms=None, ping_age_s=None, fps=None)
        self.next = 0
        self.reader = SessionPing()
        self.worker = None
        self.server = None

    def sample(self, sample):
        now = time.monotonic()
        server = sample.get('_server')
        if self.server != server:
            self.server = server
            self.values=dict(ping_ms=None,ping_age_s=None,fps=self.values.get("fps"))
            self.next=0
        if now >= self.next and not (self.worker and self.worker.is_alive()):
            self.next = now + 1
            elapsed = sample['game']['scoring'].get('session_elapsed')
            self.worker=threading.Thread(target=self._probe,args=(server,elapsed),daemon=True)
            self.worker.start()
        return self.values

    def _probe(self, server, elapsed):
        try:
            ping,age=self.reader.read(server,elapsed)
        except (OSError,ValueError):
            ping,age=None,None
        if self.server==server:
            self.values=dict(ping_ms=ping,ping_age_s=age,fps=game_fps())


# Store raw channels once even when panels share inputs.
GROUPS = {
    "brakes":"wheels brake abs_active brake_bias_front",
    "damage":"scoring wheels", "engine":"water_temp_c oil_temp_c scoring",
    "gear":"gear speed_kmh scoring", "lift":"speed_kmh throttle brake abs_active tc_active",
    "pedals":"throttle brake abs_active tc_active scoring",
    "delta":"speed_kmh scoring", "wheel":"steering scoring abs_active tc_active",
    "trace":"throttle brake steering abs_active tc_active scoring speed_kmh",
    "tyres":"wheels scoring", "weather":"ambient_temp_c track_temp_c rain_intensity track_wetness track_grip_level cloud_coverage",
    "fuel":"fuel_l virtual_energy scoring", "network":"connection", "radar":"nearby",
}


def snapshot(s, panels, connection, labels=None):
    fields = set()
    for panel in panels:
        if panel not in GROUPS:
            fields.update(s.keys() - {"frame","game","_server"})
            fields.update(s["game"])
        else:
            fields.update(GROUPS[panel].split())
    values = {k:s.get(k,s["game"].get(k)) for k in sorted(fields)}
    if "network" in panels:
        values["connection"] = connection.sample(s)
    return json.dumps(dict(panels=panels, values=values, labels=labels), separators=(",",":"))
