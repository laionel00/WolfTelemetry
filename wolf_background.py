"""Wolf Telemetry: supervisor silencioso para gravação e painel no Windows.

Iniciado por pythonw.exe na pasta Inicializar do usuário. Sem bibliotecas extras.
"""
from __future__ import annotations
import argparse
import ctypes
import os
from pathlib import Path
import subprocess
import sys
import time
from datetime import datetime

ROOT = Path(__file__).resolve().parent
DATA = ROOT / 'data'
LOGDIR = DATA / 'logs'
STOP = DATA / '.wolf_background.stop'
MUTEX_NAME = 'Local\\WolfTelemetryBackgroundV05'
ERROR_ALREADY_EXISTS = 183


def write_log(message):
    LOGDIR.mkdir(parents=True, exist_ok=True)
    with (LOGDIR / 'background.log').open('a', encoding='utf-8') as log:
        log.write(f'[{datetime.now().isoformat(timespec="seconds")}] {message}\n')


def stop_request():
    DATA.mkdir(parents=True, exist_ok=True)
    STOP.write_text('parar', encoding='utf-8')
    print('Solicitação de parada enviada. Aguarde alguns segundos.')


def mutex_lock():
    if os.name != 'nt':
        return None
    kernel = ctypes.WinDLL('kernel32', use_last_error=True)
    kernel.CreateMutexW.argtypes = [ctypes.c_void_p, ctypes.c_int, ctypes.c_wchar_p]
    kernel.CreateMutexW.restype = ctypes.c_void_p
    handle = kernel.CreateMutexW(None, False, MUTEX_NAME)
    if not handle:
        raise OSError(ctypes.get_last_error(), 'Falha ao obter trava de instância')
    if ctypes.get_last_error() == ERROR_ALREADY_EXISTS:
        kernel.CloseHandle(ctypes.c_void_p(handle))
        return False
    return handle


def run():
    DATA.mkdir(parents=True, exist_ok=True)
    LOGDIR.mkdir(parents=True, exist_ok=True)
    lock = mutex_lock()
    if lock is False:
        write_log('Já existe um Wolf Telemetry em segundo plano. Não duplicado.')
        return
    # Sinal antigo não pode interromper uma nova inicialização.
    STOP.unlink(missing_ok=True)
    children = {}
    commands = {
        'gravador': [sys.executable, '-u', str(ROOT / 'wolf.py')],
        'painel': [sys.executable, '-u', str(ROOT / 'dashboard.py'), '--no-browser'],
    }
    restart_after = {'gravador': 0., 'painel': 0.}
    write_log('Supervisor iniciado. Aguardando LMU. Painel em http://127.0.0.1:8765')
    flags = getattr(subprocess, 'CREATE_NO_WINDOW', 0)
    try:
        while not STOP.exists():
            for name, args in commands.items():
                proc = children.get(name)
                if proc is not None and proc.poll() is None:
                    continue
                if proc is not None:
                    write_log(f'{name} encerrou (código {proc.returncode}); tentando reiniciar.')
                if time.monotonic() < restart_after[name]:
                    continue
                restart_after[name] = time.monotonic() + 5
                out = LOGDIR / f'{name}.log'
                try:
                    with out.open('a', encoding='utf-8') as log:
                        log.write(f'\n--- {datetime.now().isoformat(timespec="seconds")} ---\n')
                        log.flush()
                        children[name] = subprocess.Popen(
                            args, cwd=str(ROOT), stdin=subprocess.DEVNULL,
                            stdout=log, stderr=subprocess.STDOUT, creationflags=flags)
                    write_log(f'{name} ativo (PID {children[name].pid})')
                except OSError as e:
                    write_log(f'Falha ao iniciar {name}: {e}')
            time.sleep(1)
    except Exception as e:
        write_log(f'Erro inesperado: {e}')
        raise
    finally:
        for name, proc in children.items():
            if proc.poll() is None:
                proc.terminate()
                try: proc.wait(timeout=5)
                except subprocess.TimeoutExpired:proc.kill();proc.wait()
            write_log(f'{name} finalizado.')
        STOP.unlink(missing_ok=True)
        write_log('Supervisor encerrado.')
        if lock and os.name == 'nt':
            ctypes.WinDLL('kernel32').CloseHandle(ctypes.c_void_p(lock))


if __name__ == '__main__':
    p = argparse.ArgumentParser()
    p.add_argument('--stop', action='store_true')
    a = p.parse_args()
    if a.stop: stop_request()
    else: run()
