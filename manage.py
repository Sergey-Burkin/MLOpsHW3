"""Start and stop the two local Python services owned by this project."""
import os
import signal
import subprocess
import sys
from pathlib import Path
from time import monotonic, sleep

import httpx

from settings import ROOT

RUNTIME = ROOT / '.nimbusdesk'
SERVICES = {
    'domain': ['-m', 'nimbusdesk_service'],
    'agent': ['-m', 'uvicorn', 'app:app', '--host', '127.0.0.1', '--port', '8082'],
}


def alive(name):
    file = RUNTIME / f'{name}.pid'
    if not file.exists():
        return None
    pid = int(file.read_text())
    command = subprocess.run(['ps', '-p', str(pid), '-o', 'command='], capture_output=True, text=True)
    if ' '.join(SERVICES[name]) in command.stdout:
        return pid


def stop(name):
    pid = alive(name)
    if pid:
        os.kill(pid, signal.SIGTERM)
        deadline = monotonic() + 30
        while alive(name):
            if monotonic() > deadline:
                raise RuntimeError(f'{name} is still running')
            sleep(0.2)
    (RUNTIME / f'{name}.pid').unlink(missing_ok=True)


def start(name):
    if alive(name):
        return
    with (RUNTIME / f'{name}.log').open('a') as log:
        process = subprocess.Popen([sys.executable, *SERVICES[name]], stdout=log, stderr=log,
                                   start_new_session=True, stdin=subprocess.DEVNULL)
    (RUNTIME / f'{name}.pid').write_text(str(process.pid))


if __name__ == '__main__':
    RUNTIME.mkdir(exist_ok=True)
    if sys.argv[1] == 'down':
        for name in reversed(SERVICES):
            stop(name)
    else:
        stop('agent')
        for name in SERVICES:
            start(name)
        for _ in range(600):
            if not all(alive(name) for name in SERVICES):
                raise SystemExit('Startup failed. See .nimbusdesk/*.log')
            try:
                response = httpx.get('http://127.0.0.1:8082/health')
                if response.is_success:
                    print(response.json())
                    break
            except httpx.HTTPError:
                pass
            sleep(1)
        else:
            raise SystemExit('Startup timeout')
