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


DESKTOP_UI = r"""
<style>
.desktop-recorder{margin:18px 0;padding:13px 10px;border-block:1px solid #263d52}
.desktop-recorder h2{margin:0 0 9px;font-size:13px;color:#dcebf6}
.desktop-recorder-status{display:block;min-height:34px;margin-bottom:8px;color:#a8c0d2;font-size:12px;line-height:1.45}
.desktop-recorder-actions{display:flex;gap:7px}
.desktop-recorder-actions button{flex:1;padding:7px 5px!important;font-size:11px!important}
.desktop-recorder-auto{display:flex;gap:7px;align-items:flex-start;margin-top:11px;color:#adc2d1;font-size:11px;line-height:1.45}
.desktop-recorder-auto input{flex:0 0 15px;margin-top:1px}
</style>
<script>
window.addEventListener('pywebviewready',()=>{
 const side=document.querySelector('.side');
 const panel=document.createElement('section');
 panel.className='desktop-recorder';
 panel.innerHTML='<h2>Gravação LMU</h2><output class="desktop-recorder-status" aria-live="polite">Verificando gravador…</output><div class="desktop-recorder-actions"><button type="button" data-action="start">▶ Iniciar</button><button type="button" data-action="stop">■ Parar</button></div><label class="desktop-recorder-auto"><input type="checkbox"><span>Iniciar gravação ao abrir o Wolf Telemetry</span></label>';
 side.insertBefore(panel,side.querySelector('small'));
 const status=panel.querySelector('output');
 const start=panel.querySelector('[data-action="start"]');
 const stop=panel.querySelector('[data-action="stop"]');
 const auto=panel.querySelector('input');
 const api=window.pywebview.api;
 async function refresh(){
  try{const state=await api.recording_status();status.textContent=state.message;start.disabled=state.running;stop.disabled=!state.running||state.external;}
  catch(error){status.textContent='Não foi possível consultar o gravador.';}
 }
 start.addEventListener('click',async()=>{start.disabled=true;const result=await api.start_recording();status.textContent=result.message;await refresh();});
 stop.addEventListener('click',async()=>{stop.disabled=true;const result=await api.stop_recording();status.textContent=result.message;await refresh();});
 auto.addEventListener('change',async()=>{const result=await api.set_start_on_open(auto.checked);status.textContent=result.message;});
 api.recording_status().then(state=>{auto.checked=state.start_on_open;status.textContent=state.message;start.disabled=state.running;stop.disabled=!state.running||state.external;});
});
</script>
"""


def app_root() -> Path:
    if getattr(sys, "frozen", False):
        executable_dir = Path(sys.executable).resolve().parent
        if (executable_dir / "data" / "wolf_telemetry.db").exists():
            return executable_dir
        installation_dir = executable_dir.parent
        if (installation_dir / "data" / "wolf_telemetry.db").exists():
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
    def __init__(self, root: Path, db_path: Path):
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
        if background_supervisor_running():
            return {
                "running": True,
                "external": True,
                "start_on_open": self.start_on_open,
                "message": "Gravador gerenciado pela inicialização automática do Windows.",
            }
        running = self.process is not None and self.process.poll() is None
        if running:
            message = "Gravador ativo; aguardando o LMU ou telemetria disponível."
        elif self.process is not None:
            message = f"Gravador encerrado (código {self.process.returncode}). Confira os logs."
        else:
            message = "Gravador parado."
        return {
            "running": running,
            "external": False,
            "start_on_open": self.start_on_open,
            "message": message,
        }

    def set_start_on_open(self, enabled: bool) -> dict:
        self.start_on_open = bool(enabled)
        self._write_preference()
        message = "Gravação automática ativada." if self.start_on_open else "Gravação automática desativada."
        return {"ok": True, "message": message}

    def start_recording(self) -> dict:
        with self.lock:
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

    def stop_recording(self) -> dict:
        with self.lock:
            if background_supervisor_running():
                return {"ok": False, "message": "Pare o supervisor do Windows pelo comando PARAR_WOLF.bat."}
            process = self.process
            if process is None or process.poll() is not None:
                self._close_log()
                return {"ok": True, "message": "O gravador já está parado."}
            self.stop_file.write_text("stop", encoding="utf-8")
        try:
            process.wait(timeout=15)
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
    if controller.start_on_open:
        controller.start_recording()
    dashboard.HTML = dashboard.HTML.replace("</body>", DESKTOP_UI + "</body>")
    server = ThreadingHTTPServer(("127.0.0.1", 0), dashboard.Handler)
    server.db = db_path.resolve()
    server_thread = threading.Thread(target=server.serve_forever, daemon=True)
    server_thread.start()

    window = webview.create_window(
        "Wolf Telemetry",
        f"http://127.0.0.1:{server.server_port}",
        width=1440,
        height=920,
        min_size=(960, 640),
        background_color="#0b1523",
        js_api=controller,
    )
    try:
        webview.start()
    finally:
        controller.stop_recording()
        server.shutdown()
        server.server_close()
        server_thread.join(timeout=3)


if __name__ == "__main__":
    main()