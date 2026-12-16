# AILY

> **내 PC의 무료 로컬 AI가 Claude · Codex · Antigravity, 그리고 외부 AI 에이전트까지 한 방에서 지휘합니다.**

![Windows](https://img.shields.io/badge/Windows-10%20%2F%2011%20x64-0078D6?logo=windows&logoColor=white)
![Python](https://img.shields.io/badge/Python-3.12%2B-3776AB?logo=python&logoColor=white)
![Local-First](https://img.shields.io/badge/Local--First-SQLite%20%2B%20llama.cpp-10B981)
![Zero Relay](https://img.shields.io/badge/External%20Agent%20API-Native%20HTTPS-111111)

AILY는 Windows PC에서 돌아가는 **로컬 우선(Local-First) 멀티 AI 오케스트레이터**입니다.
질문은 내 PC의 무료 로컬 모델이 먼저 받고, 꼭 필요한 일만 톡방(`float_chat`)에서 **Codex CLI · Claude Code · Antigravity CLI**에 실시간 스트리밍으로 나눠 맡깁니다.
여기에 **별도 제3자 중계 서비스 없이 내 톡방이 직접 여는 순정 외부 에이전트 API(`ext_api.py`)**까지 내장해, 외부 클라우드 에이전트도 내 PC 단톡방에 직접 초대해 협업할 수 있습니다.

![톡방 예시 화면: 로컬 AI가 Codex와 Claude에게 일을 나누고 결과를 정리한다](docs/images/talkroom.png)

*예시 화면입니다. 대화 내용은 설명용으로 만든 것입니다.*

- **로컬 우선**: 대화·문서 색인·기억이 모두 내 PC에 저장됩니다. 서버는 `127.0.0.1`에만 열립니다.
- **AI 팀 지휘**: 톡방에서 로컬 AI나 사용자가 `@codex`, `@claude`, `@agy`로 일을 맡기고, 로컬 AI가 결과를 요약합니다. 일의 크기를 코드가 따로 재지는 않으며, 맡길지는 로컬 모델이 답하면서 정합니다. 삭제·배포·외부 전송처럼 되돌리기 어려운 일은 사용자 승인 없이 넘기지 않습니다.
- **내 문서로 답하기**: 고른 폴더의 문서를 찾아 근거와 함께 답합니다.
- **설치 한 번**: `install.cmd`가 PC 사양에 맞는 모델 서버와 모델을 준비합니다.

## 필요한 컴퓨터

Windows 10 또는 11의 x64 PC, Python 3.12 이상, 설치 파일과 모델을 받을 인터넷 연결이 필요합니다. 모델 파일 외에 프로그램과 임시 파일을 저장할 공간을 확보해 주세요. NVIDIA 그래픽 드라이버가 인식되면 설치 프로그램이 CUDA용 모델 서버를 준비합니다.

Codex CLI·Claude Code·Antigravity CLI는 설치 프로그램에 들어 있지 않습니다. 쓰려면 각각 따로 설치하고 로그인해 두세요. 하나도 없으면 로컬 대화와 문서 검색만 동작합니다.

AILY 본체는 Windows 전용입니다. Mac은 Windows AILY가 빌려 쓰는 보조 모델 서버로만 쓸 수 있습니다([고급 설명서](docs/ADVANCED.md)).

| 시스템 메모리 (RAM) | NVIDIA 그래픽 메모리 (VRAM) | 추천 모델 | 모델 크기 (약) |
| --- | --- | --- | --- |
| 16GB 미만 | 제한 없음 | Qwen3 1.7B Q8_0 | 1.8GB |
| 16GB 이상 | 아래 행의 조건을 충족하지 않는 PC | Qwen3 4B Instruct Q4_K_M | 2.5GB |
| 24GB 이상 | 8GB 이상 | Qwen3 30B-A3B Q4_K_M (MoE) | 18.6GB |

표는 추천 기준입니다. 운영체제와 다른 프로그램이 사용 중인 메모리에 따라 속도가 달라집니다. 설치 화면에서 다운로드 주소와 정확한 크기를 확인할 수 있습니다.

## 5분 설치

아래 단계로 설치를 시작할 수 있습니다. 모델을 내려받고 처음 여는 시간은 인터넷 속도와 PC 사양에 따라 달라집니다.

1. **내려받아 압축을 풉니다.** 이 페이지 위쪽의 초록색 **Code** 버튼 → **Download ZIP**으로 받고, 압축을 푼 폴더의 `install.cmd`를 두 번 클릭합니다. 검은 설치 창에 `[1/5] Python과 PC 사양을 확인합니다`가 표시됩니다.
2. **PC 확인과 서버 설치를 기다립니다.** Python이 준비되어 있으면 `[2/5]`에서 톡방 구성 요소를 준비하고, `[3/5]`에서 PC에 맞는 공식 llama.cpp를 받습니다.
3. **추천 모델을 확인합니다.** `[4/5]`에서 모델 이름, Hugging Face 다운로드 주소, 파일 크기가 나옵니다. `y`를 입력하고 Enter를 누르면 다운로드가 시작됩니다.
4. **브라우저에서 시작합니다.** `[5/5]`에서 바탕화면과 시작 메뉴에 **AILY**, **AILY 톡방**을 만들고 브라우저를 엽니다. 첫 화면에서 모델 파일과 서버 상태를 확인합니다. `PC 모델 서버 켜짐`이 표시되면 대화를 시작할 수 있습니다.

기본 설치 위치는 `%LOCALAPPDATA%\AILY`입니다. 설치 폴더를 바꾸려면 압축을 푼 폴더에서 PowerShell을 열고 아래 명령을 실행합니다.

```powershell
.\install.cmd -InstallDir C:\AILY
```

업데이트할 때는 진행 중인 대화를 마친 뒤 최신 공개본에서 같은 설치 위치로 다시 실행합니다. 기존 설정과 대화가 보존됩니다. 업데이트 전에 켜져 있던 AILY에는 PC를 다시 시작하면 새 버전이 적용됩니다.

## 처음 쓰기

- **대화하기**. **AILY**를 열고 질문창에 “하루 일정을 세 단계로 정리하는 방법을 알려 줘”처럼 입력한 뒤 **보내기**를 누릅니다.
- **문서 폴더 추가하기**. 첫 화면 카드 또는 **문서 폴더 설정**에서 파일 탐색기의 주소 표시줄에 나온 전체 폴더 경로를 붙여 넣고 **저장**을 누릅니다. 파일 이름은 오른쪽 **파일 탐색**에서 검색합니다. 문서 본문까지 검색하려면 오른쪽 **증분 색인**을 누릅니다. 파일을 선택해 미리 본 뒤 “선택한 문서의 핵심 내용을 세 줄로 요약해 줘”라고 물어보세요.
- **톡방 열기**. **AILY 톡방** 바로가기에서 AILY를 선택해 말을 걸 수 있습니다. 모델이 준비되는 동안 잠시 기다려 주세요.

## 톡방으로 AI 나눠 쓰기

유료 AI 사용량을 아끼기 위해 무료 로컬 모델인 AILY가 먼저 받고, 꼭 필요한 일만 톡방에서 각 AI 도구에 나눠 맡깁니다.

- **웹 대화에서 톡방으로 넘기기**. 웹 대화에서 `@codex …`처럼 부르거나 "맡겨", "위임" 같은 요청을 하면 톡방으로 넘어가 처리됩니다.
- **역할표로 맡길 AI 정하기**. `float_chat/agent_roles.md`에 `@이름: 잘하는 일` 형식으로 각 AI의 강점을 적습니다. AILY는 이 목록에 있고 PC에 설치된 AI에게만 일을 넘기며, 파일이 없으면 기본 역할을 씁니다. AI별 강점은 수시로 바뀌므로 사용자가 고쳐 쓰면 됩니다.
- **범위를 좁혀 나눠 맡기기**. AILY가 일을 맡길 때는 AI마다 한 줄씩, 읽기 전용 조사나 초안처럼 범위를 좁혀 맡깁니다.
- **미검증 Skill로 결과 다시 쓰기**. 맡긴 일의 결과는 "미검증 Skill"로 저장됩니다. 비슷한 요청이 오면 AILY가 이 결과를 먼저 참고해 다시 맡기는 일을 줄입니다.
- **사용량 확인 (`📊` 버튼)**. `📊` 버튼에서 오늘과 최근 7일의 AI별 실행 횟수·걸린 시간·토큰·비용·실패/한도 초과 횟수를 볼 수 있습니다. 각 AI 말풍선에도 그 실행의 토큰이 표시됩니다. 값은 각 CLI가 알려 주는 것만 보이며, 알려 주지 않는 값은 비어 있습니다.
- **세션 바로보기·이어가기 (`🔗 세션` & 말풍선 세션 열기)**. 각 AI 답변 말풍선에서 해당 CLI 세션을 바로 열거나, `🔗 세션` 창에서 Codex·Claude·Antigravity의 최근 세션을 선택해 기존 작업을 톡방에서 그대로 이어갈 수 있습니다.
- **실패·결정 대기·전체 완료 알림 및 정기 보고 (`⏰`)**. 톡방 작업 중 실패·결정 대기·전체 완료가 발생하면 바로 알려주며, 정기 중간 보고를 켜면 기록된 AI 답변을 바탕으로 AILY가 현황을 요약해 줍니다.
- **톡방 AI 보고 공유 & 릴레이 안전 차단 안내**. 톡방의 다른 AI가 남긴 최근 보고를 AILY가 함께 참고해 정리합니다(개인 공간 격리). 승인 대기·보류 문구나 고위험 작업은 자동 위임을 차단하고 사유를 톡방에 표시합니다.
- **화면 캡처·자동 조작 (`📸` / `@cu`) & 모바일 관제 (`📱`)**. `📸` 버튼으로 화면을 캡처해 질문하거나 `@cu`로 화면 조작(ESC 즉시 중단)을 맡길 수 있고, `📱` 버튼으로 Tailscale 사설망 전용 모바일 웹에서 실시간 모니터링·전송·중지를 할 수 있습니다.
- **하위 프로세스까지 중지**. 중지 버튼은 맡긴 AI의 하위 프로세스까지 함께 끕니다. (`CREATE_NO_WINDOW` 적용으로 콘솔 창 깜빡임 방지)
- **Codex 도구 설명 줄이기**. 톡방에서 Codex를 부를 때는 다중 에이전트·앱 기능을 끄고 실행해 매번 다시 보내는 도구 설명을 줄입니다. 사용자의 Codex 전역 설정은 바꾸지 않습니다.

## 외부 AI 에이전트 직접 연결 (`ext_api.py` · 중계 서비스 불필요)

제3자 채팅 중계 서비스나 클라우드 메일함 폴링에 의존하지 않고, **내 PC의 `float_chat`이 직접 안전한 인바운드 HTTP API를 열어 외부 AI 에이전트(호스팅 에이전트, 커스텀 봇 등)를 단톡방 멤버로 초대**할 수 있습니다.

- **로컬 토큰 인증 (`Bearer`)**: 에이전트별 토큰은 `float_chat/ext_api_tokens.local.json`(Git 제외)에만 저장됩니다.
- **무한 루프 원천 차단**: 외부 에이전트가 게시한 메시지는 자동 릴레이나 로컬 명령 큐를 타지 않으며, `@에이전트이름`으로 멘션할 때 로컬 AILY가 대신 응답하지 않습니다.
- **비용 0원 HTTPS 연결**: `cloudflared`(Cloudflare Named Tunnel) 등을 연결하면 내 도메인으로 외부 에이전트가 바로 접속해 읽고 답장할 수 있습니다.

```powershell
# 1. 외부 에이전트용 Bearer 토큰 발급
python float_chat\ext_api.py --issue mybot "마이봇"

# 2. 외부 에이전트 API 서버 실행 (기본 127.0.0.1:8771)
python float_chat\ext_api.py --host 127.0.0.1 --port 8771
```

| 메서드 | 경로 | 설명 |
| --- | --- | --- |
| `GET` | `/api/ext/health` | API 서버 상태 확인 |
| `GET` | `/api/ext/rooms` | 톡방 목록 조회 (`Bearer` 인증) |
| `GET` | `/api/ext/rooms/<room_id>/messages?limit=30&after=0` | 최근 메시지 조회 (`Bearer` 인증) |
| `POST` | `/api/ext/rooms/<room_id>/messages` | 에이전트 이름으로 답장 게시 (`{"content": "..."}`) |

최신 변경 이력은 [업데이트 기록 (CHANGELOG.md)](CHANGELOG.md)에서 확인할 수 있습니다.

## 자주 묻는 문제

- **Python이 없다고 나옵니다.** PowerShell에서 `winget install Python.Python.3.12`를 실행하세요. 설치가 끝나면 새 창에서 `install.cmd`를 다시 엽니다.
- **모델이 느립니다.** 다른 앱을 닫고 첫 답변이 끝날 때까지 기다려 보세요. 더 작은 모델을 직접 설정하려면 고급 설명서의 PC 모델 설정을 참고하세요. [고급 설명서](docs/ADVANCED.md)
- **포트가 이미 사용 중입니다.** 브라우저 작업 공간은 `8765`, 모델 서버는 `8790`을 씁니다. 해당 포트를 사용하는 프로그램을 확인해 직접 닫은 뒤 **AILY**를 다시 여세요. 설치 폴더의 `aily_launcher.log`, `aily_model.log`에서 시작 오류를 확인할 수 있습니다.
- **백신이나 Windows가 경고합니다.** 내려받은 공개본의 출처와 경고에 표시된 파일을 확인하세요. 판단하기 어렵다면 경고 화면과 파일 이름을 공개본 배포처에 문의하세요.
- **지우고 싶습니다.** PowerShell에서 압축을 푼 폴더로 이동해 `.\install.cmd -Uninstall`을 실행하세요. 다른 위치에 설치했다면 같은 `-InstallDir`를 전달합니다. 해당 설치의 바로가기와 연결된 모델 예약 작업만 정리하고 대화, 설정, 모델은 설치 폴더에 보존합니다.

## 개인정보와 보안

웹 작업 공간과 기본 모델 서버는 내 PC의 `127.0.0.1`에서 열립니다.  
대화와 문서 색인은 PC에 저장됩니다. AILY에서 사용할 문서 폴더만 추가하세요.  
외부 AI 연동을 직접 켜면 연동 대상에 선택한 자료가 전달될 수 있습니다. [보안 정책](SECURITY.md)

Mac 게이트웨이, SSH 터널, 환경변수, 고급 설치는 별도 설명서에 있습니다. [고급 설명서](docs/ADVANCED.md)

## English summary

AILY is a local-first AI workspace for Windows: a free model on your own PC answers first and hands bigger jobs to the AI CLIs you already use (Codex, Claude Code, Antigravity), asking you before anything irreversible. Run `install.cmd`, confirm the recommended model download, then open AILY or AILY 톡방. Python 3.12 or later is required. Conversations and document indexes are stored locally. Delegation requests from the web chat move to the floating chat, where AILY splits work into narrow tasks using `float_chat/agent_roles.md` and saves delegated results as unverified Skills for reuse to save paid AI usage. The `📊` button shows today's and 7-day per-AI usage stats, and stopping a run terminates delegated child processes as well.
