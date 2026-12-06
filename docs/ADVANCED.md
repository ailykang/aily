# AILY 고급 설명서

AILY는 로컬 언어 모델과 문서 검색, 대화 기록, 작업 인계 기능을 한곳에서 사용하는 개인 작업 공간입니다. 웹 작업 공간과 Windows 플로팅 톡방을 제공하며, 선택적으로 다른 AI의 로컬 CLI에 작업을 위임하거나 Mac에서 모델을 실행할 수 있습니다.

## 구성

- `aily_local_ai_v04.py`는 웹 작업 공간을 시작합니다. 검색·증분 색인·SQLite 대화 기록·승인 기반 작업 위임을 제공합니다.
- `float_chat/run_float_chat.pyw`는 Windows 플로팅 톡방을 시작합니다. AILY와 설치된 AI CLI를 사용할 수 있습니다.
- `mac_gateway_v04.py`는 Mac의 `llama-server`를 실행하고 인증된 로컬 요청을 처리합니다.
- `aily_config.example.json`에는 공개용 설정 예시가 들어 있습니다.

## 요구사항

- Python 3.12 이상
- Windows 플로팅 톡방에는 PySide6
- 모델 추론에는 llama.cpp의 `llama-server`와 GGUF 모델 파일
- Mac 게이트웨이와 톡방 SSH를 사용할 때는 인증이 설정된 OpenSSH

## 설치 및 실행

1. 저장소를 내려받고 작업 폴더에서 `aily_config.example.json`을 `aily_config.json`으로 복사합니다. 문서 기능을 사용하려면 `search_roots` 또는 `index_roots`에 접근을 허용할 폴더를 지정합니다.
2. llama.cpp를 설치한 뒤 PC에서 모델 서버를 실행합니다. 아래 모델 경로는 실제 파일에 맞게 바꿉니다.

   ```powershell
   llama-server -m .\models\Qwen3-4B-Instruct-2507-Q4_K_M.gguf --host 127.0.0.1 --port 8790 --slots -c 4096
   ```

3. `python aily_local_ai_v04.py`를 실행한 뒤 브라우저에서 `http://127.0.0.1:8765`를 엽니다.
4. 톡방을 사용하려면 `python -m pip install PySide6`로 의존성을 설치한 뒤 `python float_chat/run_float_chat.pyw`를 실행합니다. Windows에서 `.\INSTALL_V04.ps1 -NoAutoStart`를 실행하면 웹 시작 바로가기를 만들고 톡방의 로컬 백엔드 호출용 키를 생성합니다. 별도 설치 폴더는 `-InstallDir`로 지정할 수 있습니다.

PC 모델을 바꾸는 기능은 사용자가 만든 Windows 예약 작업을 호출합니다. 예약 작업이 `pc_choice_file`의 파일명을 읽어 `pc_model_dir`의 모델을 띄우도록 구성하고, 해당 이름을 `pc_task_name`에 저장합니다. 예약 작업을 사용하지 않으면 `pc_task_name`을 빈 문자열로 지정할 수 있습니다.

### Mac에서 추론하는 경우

Mac 로그인 계정의 `~/local-ai/llama.cpp/build/bin/llama-server`에 실행 파일을 두고, `~/local-ai/models/`에 `Qwen3-0.6B-Q8_0.gguf`, `Qwen3-1.7B-Q8_0.gguf`, `Qwen3-4B-Instruct-2507-Q4_K_M.gguf`를 둡니다. Mac 데스크톱에 로그인한 상태에서 Windows 설치 스크립트에 `-MacTarget demo-user@demo-host`를 전달하면 해당 계정에 게이트웨이와 인증 키가 설치됩니다. SSH에 등록한 호스트 별칭도 쓸 수 있습니다. Mac에서 직접 설치할 때는 `~/local-ai/v04-runtime-<구분값>/`에 게이트웨이, 설치 스크립트, 일치하는 `api.key`를 두고 `bash install_mac_v04.sh --account demo-user`를 실행합니다.

다른 장치에서 Mac의 로컬 게이트웨이를 사용하려면 SSH 터널을 열고 클라이언트의 `mac_gateway_url`을 `http://127.0.0.1:8080`으로 설정합니다.

```powershell
ssh -N -L 127.0.0.1:8080:127.0.0.1:8080 demo-user@demo-host
```

## 설정

환경변수가 JSON 파일보다 우선하며, JSON 파일에 없는 항목에는 기본값을 사용합니다. 환경변수 이름은 설정 키를 대문자로 바꿔 `AILY_`를 붙입니다. 배열과 객체는 JSON으로, 불리언은 `true` 또는 `false`로 입력합니다. 상대 경로는 프로그램 폴더 기준입니다. 설정 변경 뒤 프로그램을 다시 실행합니다.

| 설정 | 기본값 | 용도 |
| --- | --- | --- |
| `control_dir` | 빈 문자열 | 관제 폴더. 비워 두면 관제 조회와 연동을 끕니다. |
| `search_roots` | `[]` | 파일 탐색과 작업 대상 선택을 허용할 폴더 목록 |
| `index_roots` | `[]` | 색인이 비어 있을 때 초기 색인할 폴더 목록. 설정된 관제 폴더도 검색과 초기 색인 대상에 포함됩니다. |
| `forbidden_roots` | `[]` | 승인 기반 실행과 톡방 CLI 작업에서 제외할 보호 폴더 목록 |
| `pc_model_dir` | `models` | PC 모델 파일 폴더 |
| `pc_models` | Qwen3 4B 예시 1개 | GGUF 파일명과 메뉴에 표시할 이름 |
| `pc_choice_file` | `pc_model.txt` | 예약 작업이 읽는 모델 선택 파일 |
| `pc_server_url` | `http://127.0.0.1:8790` | PC llama-server 주소 |
| `pc_task_name` | `AILY PC Model` | PC 모델 전환용 Windows 예약 작업 이름 |
| `mac_gateway_url` | 빈 문자열 | Mac 게이트웨이 주소. 비워 두면 Mac 추론을 사용하지 않습니다. |
| `ssh_host` | 빈 문자열 | 톡방에서 사용할 SSH 호스트 또는 별칭. 비워 두면 SSH 실행을 끕니다. |
| `ssh_user` | 빈 문자열 | 톡방 SSH 로그인 사용자. 비워 두면 SSH 설정의 기본 사용자를 따릅니다. |
| `enable_mobile` | `false` | 토큰을 요구하는 루프백 전용 모바일 웹 서버 |
| `enable_computer_use` | `false` | Windows 화면을 읽고 입력을 수행하는 Computer Use |

관제 폴더의 `RULES.md`에는 공통 규칙을, `RESUME.md`에는 `프로젝트 | 인계 문서의 절대 경로 | 설명` 형식의 마크다운 표를 둡니다. `PROJECTS.md`, `BACKLOG.md`, `mailbox/DECISIONS.md`도 선택적으로 연결할 수 있습니다. 인계 문서가 관제 폴더 밖에 있으면 해당 문서의 상위 폴더를 검색 허용 목록에 추가합니다.

### 톡방 역할표와 사용량 기록

회의 릴레이의 기본 한도는 8회입니다. 회의 답변은 마지막 줄에 `@다음담당 요청내용`을 쓰고, 사용자 결정이 필요한 경우 `⏸ 대표님 결정 대기`로 끝냅니다. 두 형식이 빠지거나 한도에 닿으면 톡방에 안내가 남습니다.

톡방에 작업판을 연결하려면 공유할 마크다운 파일을 설치 폴더의 `exports` 아래에 둔 뒤, 설치 폴더에서 아래 명령을 실행합니다. 파일명과 방 식별자는 실제 값에 맞춥니다.

```powershell
python -c "from float_chat.engine import FloatChatEngine; FloatChatEngine().set_setting('main', 'meeting_workboard', 'meeting.md')"
```

회의 호출 시 등록한 파일 내용이 참가 에이전트의 맥락에 들어갑니다. 개인 공간이나 원격 명령에는 작업판을 첨부하지 않습니다.

톡방에서 AILY가 일을 나눠 맡길 때 참고하는 역할표는 `float_chat/agent_roles.md`에 `@이름: 잘하는 일` 형식으로 적습니다. AILY는 이 목록에 있고 PC에 설치된 AI에게만 일을 넘기며, 파일이 없으면 기본 역할을 씁니다. AI별 강점은 수시로 바뀌므로 사용자가 고쳐 쓸 수 있습니다.

```
@codex: 코드·데이터·기존 폴더 조사와 구현
@claude: 기획·비교 분석·교차 검증
@agy: 화면·디자인 시안과 웹 조사
```

톡방의 AI별 실행 횟수·걸린 시간·토큰·비용·실패/한도 초과 등 사용량 기록은 톡방 DB의 `usage_log` 표에 남습니다. 값은 각 CLI가 알려 주는 것만 기록되며, 알려 주지 않는 값은 비어 있습니다.

## 보안

서버는 `127.0.0.1`에서 시작합니다. 대화와 색인은 로컬 SQLite에 저장됩니다. 모델 게이트웨이와 외부 CLI를 사용하면 선택한 파일·색인 발췌·대화 맥락이 해당 대상으로 전달될 수 있습니다. 개인 문서가 있는 상위 폴더 전체를 검색 대상으로 지정하지 말고, SSH나 Computer Use를 켜기 전에 실행 권한을 확인하세요. 토큰 보관과 취약점 제보 방법은 [보안 정책](../SECURITY.md)을 참고하세요.

## English summary

AILY is a local AI workspace with a browser interface, document indexing, SQLite conversation history, and a Windows floating chat. Run `python aily_local_ai_v04.py` with Python 3.12+ and a local llama.cpp server. The floating chat requires PySide6. Optional SSH execution, mobile access, and Computer Use are disabled by default.
