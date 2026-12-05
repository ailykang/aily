# -*- coding: utf-8 -*-
"""Start the AILY web application without a console."""
import ctypes
import os
from pathlib import Path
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
    if not APP.is_file():
        raise RuntimeError(f'기존 프로그램 파일이 없습니다:\n{APP}')
    current = status()
    if current == 'other':
        raise RuntimeError('포트 8765를 다른 프로그램이 사용 중입니다.')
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
    if not background:
        webbrowser.open(URL)


if __name__ == '__main__':
    try:
        main()
    except Exception as exc:
        with LOG.open('a', encoding='utf-8') as f:
            f.write(str(exc)+'\n')
        if '--background' not in sys.argv:
            ctypes.windll.user32.MessageBoxW(None, str(exc), 'AILY Local AI', 0x10)
