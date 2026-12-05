# -*- coding: utf-8 -*-
"""Start the AILY web application without a console."""
import ctypes
from pathlib import Path
import re
import socket
import subprocess
import sys
import time
import urllib.request
import urllib.error
import webbrowser

BASE = Path(__file__).resolve().parent
APP = BASE / 'aily_local_ai_v04.py'
URL = 'http://127.0.0.1:8765/'
LOG = BASE / 'aily_launcher.log'
MODEL_PORT = 8790


def start_model():
    pointer = BASE / 'llama-runtime.txt'
    if not pointer.is_file():
        return
    from aily_config import CONFIG, configured_path

    if CONFIG['pc_server_url'].rstrip('/') != f'http://127.0.0.1:{MODEL_PORT}':
        return
    runtime = pointer.read_text(encoding='ascii').strip()
    if not re.fullmatch(r'llama-b[0-9]+-bin-win-(?:cpu|cuda-[0-9.]+)-x64', runtime):
        raise ValueError('모델 서버 경로가 올바르지 않습니다. 설치 프로그램을 다시 실행하세요.')
    server = BASE / runtime / 'llama-server.exe'
    if not server.is_file():
        raise ValueError('모델 서버 파일이 없습니다. 설치 프로그램을 다시 실행하세요.')

    model_dir = configured_path(CONFIG['pc_model_dir'])
    choice = configured_path(CONFIG['pc_choice_file'])
    selected = choice.read_text(encoding='ascii').strip() if choice.is_file() else ''
    candidates = ([selected] if selected in CONFIG['pc_models'] else []) + list(CONFIG['pc_models'])
    model = next((model_dir / name for name in candidates if (model_dir / name).is_file()), None)
    if model is None:
        return  # The workspace explains how to download the model.
    with socket.socket() as probe:
        probe.settimeout(.5)
        if probe.connect_ex(('127.0.0.1', MODEL_PORT)) == 0:
            return
    args = [str(server), '-m', str(model), '--host', '127.0.0.1', '--port', str(MODEL_PORT),
            '--slots', '-c', '4096']
    if '-cuda-' in runtime:
        args += ['--n-gpu-layers', 'auto']
    with (BASE / 'aily_model.log').open('ab') as log:
        subprocess.Popen(args, cwd=server.parent, stdin=subprocess.DEVNULL, stdout=log,
                         stderr=log, creationflags=subprocess.CREATE_NO_WINDOW)


def status():
    try:
        with urllib.request.build_opener(urllib.request.ProxyHandler({})).open(URL, timeout=1) as r:
            return 'aily' if b'AILY Local AI v0.' in r.read(65536) else 'other'
    except urllib.error.HTTPError:
        return 'other'
    except OSError:
        return 'offline'


def main():
    background = '--background' in sys.argv
    chat = '--chat' in sys.argv
    if not APP.is_file():
        raise RuntimeError(f'기존 프로그램 파일이 없습니다:\n{APP}')
    current = status()
    if current == 'other':
        raise RuntimeError('포트 8765를 다른 프로그램이 사용 중입니다.')
    start_model()
    if current == 'offline':
        python = Path(sys.executable).with_name('pythonw.exe')
        if not python.is_file():
            raise RuntimeError('pythonw.exe를 찾을 수 없습니다.')
        with LOG.open('ab') as log:
            log.write(('\n--- '+time.strftime('%Y-%m-%d %H:%M:%S')+' ---\n').encode())
            subprocess.Popen([str(python), str(APP), '--no-browser'], cwd=BASE,
                             stdin=subprocess.DEVNULL, stdout=log, stderr=log,
                             creationflags=subprocess.CREATE_NO_WINDOW)
        for _ in range(40):
            current = status()
            if current == 'aily':
                break
            if current == 'other':
                raise RuntimeError('포트 8765 충돌이 발생했습니다.')
            time.sleep(.25)
        else:
            raise RuntimeError(f'Windows 웹 프로그램 시작 실패. 로그 확인:\n{LOG}')
    if chat:
        with LOG.open('ab') as log:
            subprocess.Popen([sys.executable, str(BASE / 'float_chat' / 'run_float_chat.pyw')],
                             cwd=BASE, stdin=subprocess.DEVNULL, stdout=log, stderr=log,
                             creationflags=subprocess.CREATE_NO_WINDOW)
    elif not background:
        webbrowser.open(URL)


if __name__ == '__main__':
    try:
        main()
    except Exception as exc:
        with LOG.open('a', encoding='utf-8') as f:
            f.write(str(exc)+'\n')
        if '--background' not in sys.argv:
            ctypes.windll.user32.MessageBoxW(None, str(exc), 'AILY Local AI', 0x10)
