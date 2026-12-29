"""Wolf Telemetry desktop window for Windows."""
from __future__ import annotations

import ctypes
import json
import os
import subprocess
import sys
import threading
from http.server import ThreadingHTTPServer
from pathlib import Path

import webview

import dashboard
import overlays
from gpu_sensors import gpu_temperatures

try:
    import psutil
except ImportError:
    psutil = None


DESKTOP_UI = r"""
<style>
.desktop-recorder{margin:18px 0;padding:13px 10px;border-block:1px solid #393e48}
.desktop-recorder h2{margin:0 0 9px;font-size:13px;color:#dcebf6}
.desktop-recorder-status{display:flex;align-items:center;gap:8px;min-height:34px;margin-bottom:8px;color:#a8c0d2;font-size:12px;line-height:1.45}
.desktop-recorder-status i{width:9px;height:9px;flex:0 0 9px;border-radius:50%;background:#f5bf62;box-shadow:0 0 8px currentColor}
.desktop-recorder-status.connected i{background:#36dcb6}.desktop-recorder-status.closed i{background:#fd7ea8}
.desktop-recorder-actions{display:flex;gap:7px}
.desktop-recorder-actions button{flex:1;padding:7px 5px!important;font-size:11px!important}
.desktop-recorder-auto{display:flex;gap:7px;align-items:flex-start;margin-top:11px;color:#adc2d1;font-size:11px;line-height:1.45}
.desktop-recorder-auto input{flex:0 0 15px;margin-top:1px}
.desktop-system{width:420px;max-width:48vw;margin:0;padding:10px 12px;border:1px solid #393e48;border-radius:8px;background:rgba(13,28,44,.96)}
.desktop-system h2{margin:0 0 7px;font-size:12px;color:#dcebf6}.desktop-system-status{display:flex;align-items:center;gap:8px;margin-bottom:7px;font-size:11px;color:#a8c0d2}.desktop-system-status i{width:8px;height:8px;border-radius:50%;background:#f5bf62;box-shadow:0 0 8px currentColor}.desktop-system-status.connected i{background:#36dcb6}.desktop-system-status.closed i{background:#fd7ea8}.desktop-system-grid{display:grid;grid-template-columns:repeat(4,minmax(0,1fr));gap:6px}.desktop-metric{min-width:0;padding:7px 7px;background:#22262e;border:1px solid #393e48;border-radius:6px}.desktop-metric span{display:block;color:#91aabd;font-size:9px}.desktop-metric strong{display:block;margin-top:3px;font-size:12px;color:#eff8ff}.desktop-metric.wide{grid-column:auto}
@media(max-width:1050px){.desktop-system{width:360px;max-width:55vw}}
.desktop-metric strong{white-space:nowrap;font-variant-numeric:tabular-nums}
@media(max-width:1050px){.desktop-system{max-width:100%;width:420px}}
@media(max-width:495px){.desktop-system-grid{grid-template-columns:repeat(2,1fr)}}
</style>
<script>
function initializeDesktop(){
 if(window._wolfDesktopInitialized)return;
 window._wolfDesktopInitialized=true;
 const side=document.querySelector('.side');
 if(!side)return;
 const panel=document.createElement('section');
 panel.className='desktop-recorder';
 panel.innerHTML='<h2>Gravação LMU</h2><div class="desktop-recorder-status" aria-live="polite"><i></i><output>Verificando gravador…</output></div><div class="desktop-recorder-actions"><button type="button" data-action="start">▶ Iniciar</button><button type="button" data-action="stop">■ Parar</button></div><label class="desktop-recorder-auto"><input type="checkbox"><span>Iniciar gravação ao abrir o Wolf Telemetry</span></label>';
 side.insertBefore(panel,side.querySelector('small'));
 const system=document.createElement('section');
 system.className='desktop-system';
 system.innerHTML='<h2>Status do sistema</h2><div class="desktop-system-status"><i></i><span>Verificando LMU…</span></div><div class="desktop-system-grid"><div class="desktop-metric"><span>CPU total</span><strong data-metric="cpu">—</strong></div><div class="desktop-metric"><span>Memória RAM</span><strong data-metric="ram">—</strong></div><div class="desktop-metric"><span>LMU CPU</span><strong data-metric="lmu_cpu">—</strong></div><div class="desktop-metric"><span>LMU RAM</span><strong data-metric="lmu_ram">—</strong></div><div class="desktop-metric"><span>Wolf CPU</span><strong data-metric="wolf_cpu">—</strong></div><div class="desktop-metric"><span>Wolf RAM</span><strong data-metric="wolf_ram">—</strong></div><div class="desktop-metric"><span>GPU uso</span><strong data-metric="gpu_percent">—</strong></div><div class="desktop-metric"><span>GPU VRAM</span><strong data-metric="gpu_vram">—</strong></div><div class="desktop-metric"><span>Temp. CPU</span><strong data-metric="cpu_temperature">—</strong></div><div class="desktop-metric"><span>Temp. GPU</span><strong data-metric="gpu_temperature">—</strong></div></div>';
 const top=document.querySelector('.main .top');
 if(top)top.appendChild(system);else side.insertBefore(system,panel);
 const api=window.pywebview.api;
 const systemStatus=system.querySelector('.desktop-system-status');
 async function refreshSystem(){
  try{
   const state=await api.system_status();
   systemStatus.className='desktop-system-status '+(state.connected?'connected':state.game_running?'':'closed');
   systemStatus.querySelector('span').textContent=state.message;
   system.querySelector('[data-metric="cpu"]').textContent=state.cpu_percent===null?'—':state.cpu_percent.toFixed(1)+'%';
   system.querySelector('[data-metric="ram"]').textContent=state.ram_percent===null?'—':state.ram_percent.toFixed(1)+'%';
   system.querySelector('[data-metric="lmu_cpu"]').textContent=state.lmu_cpu_percent===null?'—':state.lmu_cpu_percent.toFixed(1)+'%';
   system.querySelector('[data-metric="lmu_ram"]').textContent=state.lmu_ram_mb===null?'—':state.lmu_ram_mb.toFixed(0)+' MB';
   system.querySelector('[data-metric="gpu_percent"]').textContent=state.gpu_percent===null?'—':state.gpu_percent.toFixed(1)+'%';
   system.querySelector('[data-metric="gpu_vram"]').textContent=state.gpu_vram_mb===null?'—':state.gpu_vram_mb.toFixed(0)+' MB';
   system.querySelector('[data-metric="cpu_temperature"]').textContent=state.cpu_temperature_c===null?'—':Wolf.temp(state.cpu_temperature_c).toFixed(1)+' °C';
   for(const key of ['wolf_cpu','wolf_ram']){
    const field=system.querySelector('[data-metric="'+key+'"]')
    field.textContent=state[key]==null?'—':state[key].toFixed(2)+'%'
    field.title='Aplicativo e subprocessos'+(key==='wolf_ram'?' · memória privada / RAM física':' · capacidade total da CPU')
   }
   const gpu=system.querySelector('[data-metric="gpu_temperature"]');
   const readings=state.gpu_temperatures;
   gpu.previousElementSibling.textContent=readings.length>1?'GPU mais quente':'Temp. GPU';
   gpu.textContent=state.gpu_temperature_c===null?'—':Wolf.temp(state.gpu_temperature_c).toFixed(1)+' °C';
   gpu.title=readings.length?readings.map(t=>Wolf.temp(t).toFixed(1)+' '+(Wolf.prefs.temp||'°C')).join(' / '):state.gpu_temperature_c===null?'Sensor indisponível no driver ou monitor de hardware':'Temperatura da GPU';
  }catch(error){systemStatus.className='desktop-system-status closed';systemStatus.querySelector('span').textContent='Não foi possível consultar o sistema.'}
 }
 async function pollSystem(){await refreshSystem();setTimeout(pollSystem,3000)}
 pollSystem();
 const status=panel.querySelector('output');
 const statusContainer=panel.querySelector('.desktop-recorder-status');
 const start=panel.querySelector('[data-action="start"]');
 const stop=panel.querySelector('[data-action="stop"]');
 const auto=panel.querySelector('input');
 function setRecorderStatus(message,connected){if(status.textContent!==message)status.textContent=message;statusContainer.classList.toggle('connected',connected===true);statusContainer.classList.toggle('closed',connected!==true);}
 async function refresh(){
  try{const state=await api.recording_status();setRecorderStatus(state.message,state.connected);start.disabled=state.running;stop.disabled=!state.running||state.external;}
  catch(error){setRecorderStatus('Não foi possível consultar o gravador.',false);}
 }
 refresh();setInterval(refresh,3000);
 start.addEventListener('click',async()=>{start.disabled=true;const result=await api.start_recording();setRecorderStatus(result.message,false);await refresh();});
 stop.addEventListener('click',async()=>{stop.disabled=true;const result=await api.stop_recording();setRecorderStatus(result.message,false);await refresh();});
 auto.addEventListener('change',async()=>{const result=await api.set_start_on_open(auto.checked);status.textContent=result.message;});
 api.recording_status().then(state=>{auto.checked=state.start_on_open;});
}
if(window.pywebview)initializeDesktop();else window.addEventListener('pywebviewready',initializeDesktop,{once:true});
setTimeout(initializeDesktop,500);
</script>
"""


def app_root() -> Path:
    if getattr(sys, "frozen", False):
        executable_dir = Path(sys.executable).resolve().parent
        if (executable_dir / "data" / "wolf_telemetry.db").exists():
            return executable_dir
        installation_dir = executable_dir.parent
        if (executable_dir.name.lower() == "dist"
                and (installation_dir / "desktop_app.py").is_file()
                and (installation_dir / "data" / "wolf_telemetry.db").exists()):
            return installation_dir
        return executable_dir
    return Path(__file__).resolve().parent


def background_supervisor_running() -> bool:
    if os.name != "nt":
        return False
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel.OpenMutexW.argtypes = [ctypes.c_ulong, ctypes.c_int, ctypes.c_wchar_p]
    kernel.OpenMutexW.restype = ctypes.c_void_p
    handle = kernel.OpenMutexW(0x00100000, False, "Local\\WolfTelemetryBackgroundV05")
    if not handle:
        return False
    kernel.CloseHandle(ctypes.c_void_p(handle))
    return True


class DesktopController:
    def close_dynamics(self):
        overlay = getattr(self, '_overlay', None)
        if overlay:
            overlay.destroy()

    def open_dynamics(self, width, height, x, y):
        if getattr(self, '_overlay', None):
            self._overlay.destroy()
        self._overlay = webview.create_window(
            'Wolf • Dinâmica', self._url+'/dynamics?live=1',
            width=max(240,min(1000,int(width))), height=max(120,min(900,int(height))),
            x=int(x), y=int(y), min_size=(220,90), frameless=True, on_top=True,
            transparent=True, easy_drag=True)
        self._overlay.events.closed += self._forget_overlay

    def _forget_overlay(self):
        self._overlay = None

    def __init__(self, root: Path, db_path: Path):
        self._hud = overlays.Manager(root / "data")
        self._usage = overlays.Usage()
        self.root = root
        self.db_path = db_path
        self.data_dir = root / "data"
        self.settings_path = self.data_dir / "desktop_settings.json"
        self.stop_file = self.data_dir / ".desktop-recorder.stop"
        self.log_path = self.data_dir / "logs" / "recorder-desktop.log"
        self.process: subprocess.Popen | None = None
        self.log_handle = None
        self.lock = threading.Lock()
        self.start_on_open = self._read_preference()

    def hud_vehicle(self, fuel=False):
        if not self._lmU_connection_status()[0]:
            return None
        import wolf
        try:
            reader = wolf.LiveReader()
            try:
                sample = reader.read(hud=('fuel' if fuel else 'gear',))
            finally:
                reader.close()
        except (ValueError, OSError):
            return None
        if sample:
            sc = sample['game']['scoring']
            if fuel:
                from fuel_strategy import fuel_preview
                return fuel_preview(self.data_dir/'fuel_strategy.jsonl',sample)
            return dict(model=sc['model'], limit=round(sc['limit'] or 0),
                        gears=sc['max_gears'], entry=sample['car'], capacity=sc.get('capacity'))
        return None

    def hud_settings(self, settings=None):
        return self._hud.configure(settings)

    def _read_preference(self) -> bool:
        try:
            settings = json.loads(self.settings_path.read_text(encoding="utf-8"))
            return bool(settings.get("start_on_open", False))
        except (OSError, ValueError, TypeError):
            return False

    def _write_preference(self) -> None:
        self.data_dir.mkdir(parents=True, exist_ok=True)
        temporary = self.settings_path.with_suffix(".tmp")
        temporary.write_text(
            json.dumps({"start_on_open": self.start_on_open}, ensure_ascii=True),
            encoding="utf-8",
        )
        temporary.replace(self.settings_path)

    def recording_status(self) -> dict:
        game_running, connected = self._lmU_connection_status()
        if background_supervisor_running():
            return {
                "running": True,
                "external": True,
                "start_on_open": self.start_on_open,
                "message": "Gravador gerenciado pela inicialização automática do Windows.",
                "connected": connected,
                "game_running": game_running,
            }
        running = self.process is not None and self.process.poll() is None
        if running:
            if connected:
                message = "Gravador ativo; conectado ao LMU."
            elif game_running:
                message = "Gravador ativo; LMU aberto; telemetria indisponível."
            else:
                message = "Gravador ativo; aguardando o LMU."
        elif self.process is not None:
            message = f"Gravador encerrado (código {self.process.returncode}). Confira os logs."
        else:
            message = "Gravador parado."
        return {
            "running": running,
            "external": False,
            "start_on_open": self.start_on_open,
            "message": message,
            "connected": connected,
            "game_running": game_running,
        }

    def _lmU_connection_status(self) -> tuple[bool, bool]:
        game_running = False
        if psutil is not None:
            for process in psutil.process_iter(["name"]):
                try:
                    name = (process.info.get("name") or "").lower()
                    if "le mans ultimate" in name:
                        game_running = True
                        break
                except (psutil.NoSuchProcess, psutil.AccessDenied, psutil.ZombieProcess):
                    continue
        elif os.name == "nt":
            try:
                result = subprocess.run(
                    ["tasklist", "/FI", "IMAGENAME eq Le Mans Ultimate.exe", "/FO", "CSV", "/NH"],
                    capture_output=True,
                    text=True,
                    errors="replace",
                    timeout=4,
                    creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
                )
                game_running = "Le Mans Ultimate.exe" in result.stdout
            except (OSError, subprocess.TimeoutExpired):
                game_running = False

        if not game_running:
            return False, False
        try:
            import wolf
            wolf.LiveReader().close()
            return True, True
        except (OSError, ImportError, AttributeError, TypeError, ValueError):
            return True, False

    def system_status(self) -> dict:
        game_running = False
        lmu_cpu = None
        lmu_ram_mb = None
        cpu_percent = None
        ram_percent = None
        cpu_temperature = None
        temperatures = gpu_temperatures()
        gpu_temperature = max(temperatures, default=None)
        gpu_percent = None
        gpu_vram_mb = None

        if psutil is not None:
            cpu_percent = float(psutil.cpu_percent(interval=0.2))
            ram_percent = float(psutil.virtual_memory().percent)
            for process in psutil.process_iter(["name", "cpu_percent", "memory_info"]):
                try:
                    name = (process.info.get("name") or "").lower()
                    if "le mans ultimate" in name:
                        game_running = True
                        logical_cpus = psutil.cpu_count(logical=True) or 1
                        lmu_cpu = float(process.cpu_percent(interval=0.1)) / logical_cpus
                        memory_info = process.info.get("memory_info")
                        if memory_info:
                            lmu_ram_mb = float(memory_info.rss) / 1024 / 1024
                        break
                except (psutil.NoSuchProcess, psutil.AccessDenied, psutil.ZombieProcess):
                    continue
            try:
                readings = []
                sensors = psutil.sensors_temperatures() or {}
                for entries in sensors.values():
                    readings.extend(entry.current for entry in entries if entry.current is not None)
                if readings:
                    cpu_temperature = float(max(readings))
            except (AttributeError, NotImplementedError, OSError):
                cpu_temperature = None

            if os.name == "nt":
                nvidia_smi = None
                for candidate in (
                    Path(os.environ.get("WINDIR", r"C:\Windows")) / "System32" / "nvidia-smi.exe",
                    Path(os.environ.get("ProgramFiles", r"C:\Program Files")) / "NVIDIA Corporation" / "NVSMI" / "nvidia-smi.exe",
                    Path(os.environ.get("ProgramFiles(x86)", r"C:\Program Files (x86)")) / "NVIDIA Corporation" / "NVSMI" / "nvidia-smi.exe",
                ):
                    if candidate.is_file():
                        nvidia_smi = str(candidate)
                        break
                try:
                    if nvidia_smi:
                        result = subprocess.run(
                        [
                            nvidia_smi,
                            "--query-gpu=temperature.gpu,utilization.gpu,memory.used",
                            "--format=csv,noheader,nounits",
                        ],
                        capture_output=True,
                        text=True,
                        timeout=4,
                        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
                    )
                        if result.returncode == 0:
                            values = [part.strip() for part in result.stdout.strip().splitlines()[0].split(",")]
                            if len(values) == 3:
                                gpu_temperature_candidate = float(values[0])
                                if gpu_temperature is None and 1 < gpu_temperature_candidate < 150:
                                    gpu_temperature = gpu_temperature_candidate
                                gpu_percent = float(values[1])
                                gpu_vram_mb = float(values[2])
                except (OSError, ValueError, IndexError, subprocess.TimeoutExpired):
                    pass

                try:
                    result = subprocess.run(
                        [
                            "powershell.exe",
                            "-NoProfile",
                            "-Command",
                            "$gpu=@(Get-CimInstance Win32_PerfFormattedData_GPUPerformanceCounters_GPUEngine -ErrorAction SilentlyContinue | Where-Object { $_.Name -match 'engtype_(3D|Compute)' } | Measure-Object -Property UtilizationPercentage -Sum); "
                            "$mem=@(Get-CimInstance Win32_PerfFormattedData_GPUPerformanceCounters_GPUAdapterMemory -ErrorAction SilentlyContinue | Sort-Object DedicatedUsage -Descending | Select-Object -First 1); "
                            "[PSCustomObject]@{ usage = if ($gpu.Count -and $gpu[0].Count) { [Math]::Round([double]$gpu.Sum, 1) } else { $null }; vram = if ($mem.Count) { [Math]::Round([double]$mem[0].DedicatedUsage / 1048576, 1) } else { $null } } | ConvertTo-Json -Compress",
                        ],
                        capture_output=True,
                        text=True,
                        timeout=6,
                        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
                    )
                    if result.returncode == 0:
                        data = json.loads(result.stdout.strip())
                        if gpu_percent is None and data.get("usage") is not None:
                            gpu_percent = max(0.0, min(100.0, float(data.get("usage") or 0)))
                        if gpu_vram_mb is None and data.get("vram") is not None:
                            gpu_vram_mb = max(0.0, float(data.get("vram") or 0))
                except (OSError, ValueError, json.JSONDecodeError, subprocess.TimeoutExpired):
                    pass

                try:
                    sensor_script = (
                        "$namespaces=@('root/LibreHardwareMonitor','root/OpenHardwareMonitor');"
                        "$sensorRows=@();"
                        "foreach($namespace in $namespaces){"
                        " try{$sensorRows += Get-CimInstance -Namespace $namespace -ClassName Sensor -ErrorAction Stop | Where-Object {$_.SensorType -eq 'Temperature'} }catch{}"
                        "};"
                        "$cpu=@($sensorRows | Where-Object { $_.Parent -match 'cpu' -and [double]$_.Value -gt 1 -and [double]$_.Value -lt 150 } | Sort-Object Value -Descending | Select-Object -First 1);"
                        "$gpu=@($sensorRows | Where-Object { $_.Parent -match 'gpu' -and $_.Name -notmatch 'Memory|Hot Spot|Junction' -and [double]$_.Value -gt 1 -and [double]$_.Value -lt 150 } | Sort-Object Value -Descending | Select-Object -First 1);"
                        "[PSCustomObject]@{cpu=if($cpu.Count){[double]$cpu[0].Value}else{$null};gpu=if($gpu.Count){[double]$gpu[0].Value}else{$null}} | ConvertTo-Json -Compress"
                    )
                    result = subprocess.run(
                        ["powershell.exe", "-NoProfile", "-Command", sensor_script],
                        capture_output=True,
                        text=True,
                        timeout=6,
                        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
                    )
                    if result.returncode == 0:
                        data = json.loads(result.stdout.strip())
                        if data.get("cpu") is not None:
                            cpu_temperature = float(data["cpu"])
                        if gpu_temperature is None and data.get("gpu") is not None:
                            gpu_temperature = float(data["gpu"])
                except (OSError, ValueError, json.JSONDecodeError, subprocess.TimeoutExpired):
                    pass

        elif os.name == "nt":
            result = subprocess.run(
                ["tasklist", "/FI", "IMAGENAME eq Le Mans Ultimate.exe", "/FO", "CSV", "/NH"],
                capture_output=True,
                text=True,
                errors="replace",
                timeout=4,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )
            game_running = "Le Mans Ultimate.exe" in result.stdout

        connected = False
        if game_running:
            try:
                import wolf
                wolf.LiveReader().close()
                connected = True
            except (OSError, ImportError, AttributeError, TypeError, ValueError):
                connected = False

        if connected:
            message = "Conectado ao LMU"
        elif game_running:
            message = "LMU aberto; telemetria indisponível"
        else:
            message = "LMU não está aberto"

        status = {
            "connected": connected,
            "game_running": game_running,
            "message": message,
            "cpu_percent": cpu_percent,
            "ram_percent": ram_percent,
            **self._usage.sample(psutil),
            "lmu_cpu_percent": lmu_cpu,
            "lmu_ram_mb": lmu_ram_mb,
            "gpu_percent": gpu_percent,
            "gpu_vram_mb": gpu_vram_mb,
            "cpu_temperature_c": cpu_temperature,
            "gpu_temperature_c": gpu_temperature,
            "gpu_temperatures": temperatures,
        }
        self._hud.publish_metrics(status)
        return status

    def set_start_on_open(self, enabled: bool) -> dict:
        self.start_on_open = bool(enabled)
        self._write_preference()
        message = "Gravação automática ativada." if self.start_on_open else "Gravação automática desativada."
        return {"ok": True, "message": message}

    def start_recording(self) -> dict:
        with self.lock:
            if getattr(self,"_closing",False):
                return {"ok":False,"message":"Encerrando"}
            if background_supervisor_running():
                return {"ok": False, "message": "O gravador já é controlado pela inicialização automática do Windows."}
            if self.process is not None and self.process.poll() is None:
                return {"ok": True, "message": "O gravador já está ativo."}

            self.data_dir.mkdir(parents=True, exist_ok=True)
            self.log_path.parent.mkdir(parents=True, exist_ok=True)
            self.stop_file.unlink(missing_ok=True)
            if getattr(sys, "frozen", False):
                command = [sys.executable, "--record"]
            else:
                command = [sys.executable, "-u", str(Path(__file__).resolve()), "--record"]
            command.extend(("--db", str(self.db_path), "--stop-file", str(self.stop_file), "--log-file", str(self.log_path)))
            self.log_handle = self.log_path.open("a", encoding="utf-8")
            self.log_handle.write("\n--- Gravador iniciado pelo aplicativo desktop ---\n")
            self.log_handle.flush()
            flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
            try:
                self.process = subprocess.Popen(
                    command,
                    cwd=str(self.root),
                    stdin=subprocess.DEVNULL,
                    stdout=self.log_handle,
                    stderr=subprocess.STDOUT,
                    creationflags=flags,
                )
            except OSError as error:
                self.log_handle.close()
                self.log_handle = None
                return {"ok": False, "message": f"Não foi possível iniciar o gravador: {error}"}
        return {"ok": True, "message": "Gravador ativo; aguardando o LMU ou telemetria disponível."}

    def _request_shutdown(self, *args):
        self._closing = True
        try:
            if self.process and self.process.poll() is None:
                self.stop_file.write_text("stop", encoding="utf-8")
        except OSError:
            pass

    def stop_recording(self) -> dict:
        with self.lock:
            if not getattr(self,"_closing",False) and background_supervisor_running():
                return {"ok": False, "message": "Pare o supervisor do Windows pelo comando PARAR_WOLF.bat."}
            process = self.process
            if process is None or process.poll() is not None:
                self._close_log()
                return {"ok": True, "message": "O gravador já está parado."}
            self.stop_file.write_text("stop", encoding="utf-8")
        try:
            process.wait(timeout=3 if getattr(self,"_closing",False) else 15)
        except subprocess.TimeoutExpired:
            process.terminate()
            try:
                process.wait(timeout=3)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait()
        finally:
            self.stop_file.unlink(missing_ok=True)
            self._close_log()
        return {"ok": True, "message": "Gravação encerrada e dados pendentes salvos."}

    def _close_log(self) -> None:
        if self.log_handle is not None:
            self.log_handle.close()
            self.log_handle = None


def main() -> None:
    if "--record" in sys.argv:
        arguments = sys.argv[1:]
        arguments.remove("--record")
        if "--log-file" in arguments:
            log_index = arguments.index("--log-file")
            log_path = Path(arguments[log_index + 1])
            del arguments[log_index:log_index + 2]
            log_path.parent.mkdir(parents=True, exist_ok=True)
            sys.stdout = log_path.open("a", encoding="utf-8", buffering=1)
            sys.stderr = sys.stdout
        sys.argv = [sys.argv[0], *arguments]
        import wolf

        wolf.main()
        return

    root = app_root()
    db_path = root / "data" / "wolf_telemetry.db"
    dashboard.ensure_db(db_path)
    controller = DesktopController(root, db_path)
    controller._hud.configure()
    if controller.start_on_open:
        controller.start_recording()
    dashboard.HTML = dashboard.HTML.replace("</body>", DESKTOP_UI + "</body>")
    server = ThreadingHTTPServer(("127.0.0.1", 0), dashboard.Handler)
    server.db = db_path.resolve()
    def recording_active():
        if controller.recording_status()["running"]:
            return True
        # Another Wolf version may be recording into the same database.
        if psutil:
            for proc in psutil.process_iter(["name"]):
                if not (proc.info["name"] or "").lower().startswith(("wolftelemetry","python")):
                    continue
                try:
                    args=proc.cmdline()
                    if "--db" in args and ("--record" in args or any(Path(a).name=="wolf.py" for a in args)):
                        if Path(args[args.index("--db")+1]).resolve()==server.db:
                            return True
                except (psutil.Error,OSError,IndexError):
                    continue
        return False
    server.recording_active = recording_active
    server_thread = threading.Thread(target=server.serve_forever, daemon=True)
    server_thread.start()
    stop_history = threading.Event()
    history_thread = threading.Thread(target=dashboard.maintain_history,args=(db_path,stop_history),daemon=True)
    history_thread.start()

    controller._url = f"http://127.0.0.1:{server.server_port}"
    webview.settings['ALLOW_DOWNLOADS'] = True
    window = webview.create_window(
        "Wolf Telemetry v4.3 · Racing Coach",
        f"http://127.0.0.1:{server.server_port}",
        width=1440,
        height=920,
        min_size=(640, 480),
        background_color="#15171c",
        js_api=controller,
    )
    try:
        def session_hook():
            if os.name=="nt" and not getattr(controller,"_hooked",False):
                from Microsoft.Win32 import SystemEvents
                SystemEvents.SessionEnding += controller._request_shutdown
                controller._hooked=True
        window.events.loaded += session_hook

        def close_overlay():
            if getattr(controller,'_overlay',None):
                try:
                    controller._overlay.destroy()
                except (RuntimeError, OSError, AttributeError):
                    pass
        window.events.closing += controller._request_shutdown
        window.events.closed += close_overlay
        webview.start()
    finally:
        controller._request_shutdown()
        for cleanup in (controller._hud.close, controller.stop_recording):
            try:
                cleanup()
            except (OSError, ValueError, subprocess.SubprocessError):
                import logging
                logging.exception("Wolf shutdown")
        stop_history.set()
        history_thread.join(timeout=3)
        server.shutdown()
        server.server_close()
        server_thread.join(timeout=3)


if __name__ == "__main__":
    import multiprocessing
    multiprocessing.freeze_support()
    main()
