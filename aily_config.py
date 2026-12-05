"""Settings shared by the workspace and floating chat."""
import json
import os
import re
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent
LOCAL_KEYFILE = Path(os.environ.get('LOCALAPPDATA', str(Path.home()))) / 'AILYLocalAI' / 'api.key'
DEFAULTS = {
    'control_dir': '',
    'search_roots': [],
    'index_roots': [],
    'forbidden_roots': [],
    'pc_model_dir': 'models',
    'pc_models': {'Qwen3-4B-Instruct-2507-Q4_K_M.gguf': 'Qwen3 4B Instruct'},
    'pc_choice_file': 'pc_model.txt',
    'pc_server_url': 'http://127.0.0.1:8790',
    'pc_task_name': 'AILY PC Model',
    'mac_gateway_url': '',
    'ssh_host': '',
    'ssh_user': '',
    'enable_mobile': False,
    'enable_computer_use': False,
}


def load_config(path=BASE_DIR / 'aily_config.json', environ=None):
    environ = os.environ if environ is None else environ
    try:
        values = json.loads(path.read_text(encoding='utf-8-sig'))
    except FileNotFoundError:
        values = {}
    if not isinstance(values, dict):
        raise ValueError('aily_config.json에는 JSON 객체를 입력하세요.')
    settings = {}
    for name, default in DEFAULTS.items():
        env_key = 'AILY_' + name.upper()
        value = values.get(name, default)
        if env_key in environ:
            value = environ[env_key] if isinstance(default, str) else json.loads(environ[env_key])
        if type(value) is not type(default):
            raise ValueError(f'{name} 설정의 자료형이 올바르지 않습니다.')
        if isinstance(value, list) and not all(isinstance(item, str) and item.strip() for item in value):
            raise ValueError(f'{name} 설정에는 비어 있지 않은 경로만 입력하세요.')
        settings[name] = value.strip() if isinstance(value, str) else value
    if not all(re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9_.-]*\.gguf', name, re.I)
               and isinstance(label, str) and label.strip() for name, label in settings['pc_models'].items()):
        raise ValueError('pc_models에는 GGUF 파일명과 표시 이름을 입력하세요.')
    for name in ('ssh_host', 'ssh_user'):
        value = settings[name]
        if value and not re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9_.-]*', value):
            raise ValueError(f'{name} 설정이 올바르지 않습니다.')
    return settings


def configured_path(value):
    return (BASE_DIR / Path(value).expanduser()).resolve()


CONFIG = load_config()
CONTROL_DIR = configured_path(CONFIG['control_dir']) if CONFIG['control_dir'] else None
INDEX_ROOTS = [configured_path(path) for path in CONFIG['index_roots']]
SEARCH_ROOTS = list(dict.fromkeys([*(configured_path(path) for path in CONFIG['search_roots']),
                                  *INDEX_ROOTS, *([CONTROL_DIR] if CONTROL_DIR else [])]))
FORBIDDEN_PREFIXES = tuple(os.path.normcase(str(configured_path(path))) for path in CONFIG['forbidden_roots'])
