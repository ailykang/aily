# -*- coding: utf-8 -*-
"""Windows Computer Use primitives for Multi-AI Floating Chat Room (stdlib + PySide6).

- DPI-independent normalized coordinates (0..1000 -> Win32 MOUSEEVENTF_ABSOLUTE 0..65535)
- Full Unicode (Korean + English) typing via Win32 SendInput KEYEVENTF_UNICODE
- Hardware-level ESC key & top-left corner (0..4, 0..4) failsafe abort
- Sensitive window title guard (banking, payment, NPKI/certificates)
- Strict JSON action parser for vision-capable CLIs (Codex -i, AGY, Claude)
"""
import ctypes
from ctypes import wintypes
import datetime
import json
import re
import time
from pathlib import Path

from aily_config import CONFIG

BASE_DIR = Path(__file__).resolve().parent
SCREENSHOT_DIR = BASE_DIR / 'screenshots'
MAX_SCREENSHOTS = 30
MAX_CU_STEPS = 10

SENSITIVE_WINDOW_KEYWORDS = (
    '은행', '계좌이체', '공동인증', '금융인증', '공인인증', 'npki', 'xecure',
    '카드결제', '결제하기', 'inicis', 'kcp', 'toss payments', 'nicepay',
    '인터넷뱅킹', '기업뱅킹',
)

# Win32 SendInput constants
INPUT_MOUSE = 0
INPUT_KEYBOARD = 1

MOUSEEVENTF_MOVE = 0x0001
MOUSEEVENTF_LEFTDOWN = 0x0002
MOUSEEVENTF_LEFTUP = 0x0004
MOUSEEVENTF_RIGHTDOWN = 0x0008
MOUSEEVENTF_RIGHTUP = 0x0010
MOUSEEVENTF_WHEEL = 0x0800
MOUSEEVENTF_ABSOLUTE = 0x8000

KEYEVENTF_KEYUP = 0x0002
KEYEVENTF_UNICODE = 0x0004

VK_ESCAPE = 0x1B

VK_MAP = {
    'enter': 0x0D, 'return': 0x0D,
    'tab': 0x09, 'esc': 0x1B, 'escape': 0x1B,
    'space': 0x20, 'backspace': 0x08, 'delete': 0x2E, 'del': 0x2E,
    'home': 0x24, 'end': 0x23, 'pageup': 0x21, 'pagedown': 0x22,
    'up': 0x26, 'down': 0x28, 'left': 0x25, 'right': 0x27,
    'ctrl': 0x11, 'control': 0x11, 'alt': 0x12, 'shift': 0x10,
    'win': 0x5B, 'cmd': 0x5B, 'meta': 0x5B,
    'f1': 0x70, 'f2': 0x71, 'f3': 0x72, 'f4': 0x73,
    'f5': 0x74, 'f6': 0x75, 'f7': 0x76, 'f8': 0x77,
    'f9': 0x78, 'f10': 0x79, 'f11': 0x7A, 'f12': 0x7B,
}

ULONG_PTR = ctypes.c_uint64 if ctypes.sizeof(ctypes.c_void_p) == 8 else ctypes.c_uint32


class MOUSEINPUT(ctypes.Structure):
    _fields_ = [
        ('dx', wintypes.LONG),
        ('dy', wintypes.LONG),
        ('mouseData', wintypes.DWORD),
        ('dwFlags', wintypes.DWORD),
        ('time', wintypes.DWORD),
        ('dwExtraInfo', ULONG_PTR),
    ]


class KEYBDINPUT(ctypes.Structure):
    _fields_ = [
        ('wVk', wintypes.WORD),
        ('wScan', wintypes.WORD),
        ('dwFlags', wintypes.DWORD),
        ('time', wintypes.DWORD),
        ('dwExtraInfo', ULONG_PTR),
    ]


class HARDWAREINPUT(ctypes.Structure):
    _fields_ = [
        ('uMsg', wintypes.DWORD),
        ('wParamL', wintypes.WORD),
        ('wParamH', wintypes.WORD),
    ]


class _INPUT_UNION(ctypes.Union):
    _fields_ = [('mi', MOUSEINPUT), ('ki', KEYBDINPUT), ('hi', HARDWAREINPUT)]


class INPUT(ctypes.Structure):
    _fields_ = [('type', wintypes.DWORD), ('union', _INPUT_UNION)]


def _user32():
    return ctypes.windll.user32


def get_screen_size():
    u = _user32()
    return int(u.GetSystemMetrics(0)), int(u.GetSystemMetrics(1))


def get_foreground_window_title():
    u = _user32()
    hwnd = u.GetForegroundWindow()
    if not hwnd:
        return ''
    length = u.GetWindowTextLengthW(hwnd)
    if length <= 0:
        return ''
    buf = ctypes.create_unicode_buffer(length + 1)
    u.GetWindowTextW(hwnd, buf, length + 1)
    return buf.value


def check_sensitive_window(title=None):
    """Return matched sensitive keyword if active window is banking/payment/certificate, else None."""
    t = (title if title is not None else get_foreground_window_title()).casefold()
    if not t:
        return None
    for kw in SENSITIVE_WINDOW_KEYWORDS:
        if kw in t:
            return kw
    return None


def check_emergency_stop(stop_event=None):
    """Return abort reason string if ESC pressed, mouse in top-left corner, or stop_event set."""
    if stop_event is not None and stop_event.is_set():
        return '사용자가 [전체 중지]를 눌렀습니다.'
    try:
        u = _user32()
        if u.GetAsyncKeyState(VK_ESCAPE) & 0x8000:
            return 'ESC 키가 눌려 즉시 중단했습니다.'
        pt = wintypes.POINT()
        if u.GetCursorPos(ctypes.byref(pt)):
            if pt.x <= 4 and pt.y <= 4:
                return '마우스가 화면 좌상단 안전 모서리(0,0)로 이동해 즉시 중단했습니다.'
    except Exception:
        pass
    return None


def _send_inputs(*inputs):
    arr = (INPUT * len(inputs))(*inputs)
    _user32().SendInput(len(inputs), ctypes.byref(arr), ctypes.sizeof(INPUT))


def _norm_to_abs(x_norm, y_norm):
    xn = max(0.0, min(1000.0, float(x_norm)))
    yn = max(0.0, min(1000.0, float(y_norm)))
    return int(round(xn * 65535.0 / 1000.0)), int(round(yn * 65535.0 / 1000.0))


def mouse_move(x_norm, y_norm):
    ax, ay = _norm_to_abs(x_norm, y_norm)
    inp = INPUT(type=INPUT_MOUSE, union=_INPUT_UNION(mi=MOUSEINPUT(
        dx=ax, dy=ay, mouseData=0, dwFlags=MOUSEEVENTF_MOVE | MOUSEEVENTF_ABSOLUTE, time=0, dwExtraInfo=0
    )))
    _send_inputs(inp)


def mouse_click(x_norm, y_norm, button='left', clicks=1):
    ax, ay = _norm_to_abs(x_norm, y_norm)
    down = MOUSEEVENTF_RIGHTDOWN if button == 'right' else MOUSEEVENTF_LEFTDOWN
    up = MOUSEEVENTF_RIGHTUP if button == 'right' else MOUSEEVENTF_LEFTUP
    mouse_move(x_norm, y_norm)
    time.sleep(0.05)
    for _ in range(max(1, int(clicks))):
        d = INPUT(type=INPUT_MOUSE, union=_INPUT_UNION(mi=MOUSEINPUT(
            dx=ax, dy=ay, mouseData=0, dwFlags=down | MOUSEEVENTF_ABSOLUTE, time=0, dwExtraInfo=0
        )))
        u = INPUT(type=INPUT_MOUSE, union=_INPUT_UNION(mi=MOUSEINPUT(
            dx=ax, dy=ay, mouseData=0, dwFlags=up | MOUSEEVENTF_ABSOLUTE, time=0, dwExtraInfo=0
        )))
        _send_inputs(d, u)
        time.sleep(0.06)


def mouse_scroll(x_norm, y_norm, delta=-360):
    ax, ay = _norm_to_abs(x_norm, y_norm)
    mouse_move(x_norm, y_norm)
    time.sleep(0.04)
    val = int(delta) & 0xFFFFFFFF
    inp = INPUT(type=INPUT_MOUSE, union=_INPUT_UNION(mi=MOUSEINPUT(
        dx=ax, dy=ay, mouseData=val, dwFlags=MOUSEEVENTF_WHEEL, time=0, dwExtraInfo=0
    )))
    _send_inputs(inp)


def type_unicode_text(text):
    """Type arbitrary Korean/English/symbol text reliably using Win32 KEYEVENTF_UNICODE."""
    if not text:
        return
    raw = str(text).encode('utf-16-le', 'surrogatepass')  # wScan is 16-bit: emoji go as two units
    for i in range(0, len(raw), 2):
        code = int.from_bytes(raw[i:i + 2], 'little')
        if code == 10:
            press_hotkey(['enter'])
            continue
        d = INPUT(type=INPUT_KEYBOARD, union=_INPUT_UNION(ki=KEYBDINPUT(
            wVk=0, wScan=code, dwFlags=KEYEVENTF_UNICODE, time=0, dwExtraInfo=0
        )))
        u = INPUT(type=INPUT_KEYBOARD, union=_INPUT_UNION(ki=KEYBDINPUT(
            wVk=0, wScan=code, dwFlags=KEYEVENTF_UNICODE | KEYEVENTF_KEYUP, time=0, dwExtraInfo=0
        )))
        _send_inputs(d, u)
        time.sleep(0.012)


def _key_to_vk(key_name):
    k = str(key_name or '').strip().lower()
    if k in VK_MAP:
        return VK_MAP[k]
    if len(k) == 1:
        vk = _user32().VkKeyScanW(ord(k)) & 0xFF
        if vk != 0xFF:
            return vk
    raise ValueError(f'지원하지 않는 키입니다: {key_name}')


def press_hotkey(keys):
    if isinstance(keys, str):
        keys = [p.strip() for p in keys.split('+') if p.strip()]
    vks = [_key_to_vk(k) for k in keys]
    if not vks:
        return
    downs = [
        INPUT(type=INPUT_KEYBOARD, union=_INPUT_UNION(ki=KEYBDINPUT(
            wVk=vk, wScan=0, dwFlags=0, time=0, dwExtraInfo=0
        )))
        for vk in vks
    ]
    ups = [
        INPUT(type=INPUT_KEYBOARD, union=_INPUT_UNION(ki=KEYBDINPUT(
            wVk=vk, wScan=0, dwFlags=KEYEVENTF_KEYUP, time=0, dwExtraInfo=0
        )))
        for vk in reversed(vks)
    ]
    _send_inputs(*downs)
    time.sleep(0.04)
    _send_inputs(*ups)


def prune_screenshots(directory=None, keep=MAX_SCREENSHOTS):
    d = Path(directory) if directory else SCREENSHOT_DIR
    if not d.is_dir():
        return
    files = sorted(d.glob('screen_*.png'), key=lambda p: p.stat().st_mtime, reverse=True)
    for old in files[keep:]:
        try:
            old.unlink()
        except OSError:
            pass


def make_screenshot_path(directory=None):
    d = Path(directory) if directory else SCREENSHOT_DIR
    d.mkdir(parents=True, exist_ok=True)
    prune_screenshots(d)
    ts = datetime.datetime.now().strftime('%Y%m%d_%H%M%S_%f')[:-3]
    return d / f'screen_{ts}.png'


def parse_cu_action(raw_text):
    """Extract a single JSON action dict from AI response text."""
    txt = (raw_text or '').strip()
    if not txt:
        return None
    # Try fenced ```json ... ``` first
    m = re.search(r'```(?:json)?\s*(\{[\s\S]*?\})\s*```', txt, re.I)
    candidates = [m.group(1)] if m else []
    # Also try locating outermost {...}
    first = txt.find('{')
    last = txt.rfind('}')
    if first >= 0 and last > first:
        candidates.append(txt[first:last + 1])
    for cand in candidates:
        try:
            obj = json.loads(cand)
            if isinstance(obj, dict) and isinstance(obj.get('action'), str):
                obj['action'] = obj['action'].strip().lower()
                return obj
        except ValueError:
            continue
    return None


def execute_cu_action(act, dry_run=False):
    """Execute one validated Computer Use action dict. Returns human-readable Korean summary."""
    if not dry_run and not CONFIG['enable_computer_use']:
        raise ValueError('Computer Use 설정 안 됨')
    if not isinstance(act, dict) or not act.get('action'):
        raise ValueError('유효한 액션 JSON이 아닙니다.')
    kind = act['action'].lower()
    if kind == 'done':
        return f"완료: {act.get('summary') or '목표를 달성했습니다.'}"
    if kind == 'abort':
        return f"중단: {act.get('reason') or 'AI가 진행 불가로 판단했습니다.'}"
    if kind == 'wait':
        sec = max(0.2, min(5.0, float(act.get('seconds', 1.0))))
        if not dry_run:
            time.sleep(sec)
        return f'대기 {sec:.1f}초'
    if kind == 'click':
        x, y = float(act['x']), float(act['y'])
        btn = 'right' if str(act.get('button', 'left')).lower() == 'right' else 'left'
        if not dry_run:
            mouse_click(x, y, button=btn, clicks=1)
        return f'{"우" if btn == "right" else "좌"}클릭 ({int(x)}, {int(y)})'
    if kind == 'double_click':
        x, y = float(act['x']), float(act['y'])
        if not dry_run:
            mouse_click(x, y, button='left', clicks=2)
        return f'더블클릭 ({int(x)}, {int(y)})'
    if kind == 'move':
        x, y = float(act['x']), float(act['y'])
        if not dry_run:
            mouse_move(x, y)
        return f'마우스 이동 ({int(x)}, {int(y)})'
    if kind == 'scroll':
        x, y = float(act.get('x', 500)), float(act.get('y', 500))
        delta = int(act.get('delta', -360))
        if not dry_run:
            mouse_scroll(x, y, delta=delta)
        return f'스크롤 ({int(x)}, {int(y)}, delta={delta})'
    if kind == 'type':
        text = str(act.get('text') or '')
        if not dry_run:
            type_unicode_text(text)
        preview = text[:40] + ('...' if len(text) > 40 else '')
        return f'텍스트 입력: "{preview}"'
    if kind == 'hotkey':
        keys = act.get('keys') or []
        if not dry_run:
            press_hotkey(keys)
        k_str = '+'.join(keys) if isinstance(keys, list) else str(keys)
        return f'단축키: {k_str}'
    raise ValueError(f'알 수 없는 Computer Use 액션입니다: {kind}')


def build_cu_step_prompt(goal, step_num, max_steps, screenshot_path, screen_w, screen_h, active_title, history_lines):
    hist = '\n'.join(history_lines[-6:]) if history_lines else '(아직 수행한 동작 없음)'
    return (
        f'[Windows Computer Use · 스텝 {step_num}/{max_steps}]\n'
        f'- 사용자 목표: {goal}\n'
        f'- 현재 스크린샷 파일: {screenshot_path} (해상도 {screen_w}x{screen_h}, 활성 창: "{active_title}")\n'
        f'- 이전 실행 내역:\n{hist}\n\n'
        f'반드시 위 스크린샷 이미지를 확인한 뒤, 다음 한 스텝만 **순수 JSON 객체 하나**로 답하세요.\n'
        f'좌표 x, y는 화면 전체 기준 0~1000 정규화 좌표입니다 (좌상단 0,0 / 우하단 1000,1000).\n'
        f'허용 action:\n'
        f'- {{"thought":"이유","action":"click","x":500,"y":300,"button":"left"}}\n'
        f'- {{"thought":"이유","action":"double_click","x":500,"y":300}}\n'
        f'- {{"thought":"이유","action":"type","text":"입력할 문자열"}}\n'
        f'- {{"thought":"이유","action":"hotkey","keys":["ctrl","l"]}}\n'
        f'- {{"thought":"이유","action":"scroll","x":500,"y":500,"delta":-360}}\n'
        f'- {{"thought":"이유","action":"wait","seconds":1.5}}\n'
        f'- {{"thought":"이유","action":"done","summary":"완료 결과 요약"}}\n'
        f'- {{"thought":"이유","action":"abort","reason":"중단 사유"}}\n'
        f'주의: 금융/결제/비밀번호/삭제/외부발송 화면이면 즉시 abort 하세요. JSON 외 다른 설명은 최소화하세요.'
    )
