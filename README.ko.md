# AILY

> **내 PC의 무료 로컬 AI가 Claude · Codex · Antigravity, 그리고 외부 AI 에이전트까지 한 방에서 지휘합니다.**

[English](README.md) | **한국어**

![Windows](https://img.shields.io/badge/Windows-10%20%2F%2011%20x64-0078D6?logo=windows&logoColor=white)
![Python](https://img.shields.io/badge/Python-3.12%2B-3776AB?logo=python&logoColor=white)
![Local-First](https://img.shields.io/badge/Local--First-SQLite%20%2B%20llama.cpp-10B981)
![Zero Relay](https://img.shields.io/badge/External%20Agent%20API-Native%20HTTPS-111111)

<p align="center">
  <img src="docs/images/room-desktop-current.png" alt="브라우저 톡방 베타: 방 목록, 대화, 문서 카드" width="900" />
  <br />
  <sub>선택형 브라우저 톡방 베타의 실제 화면(가상 대화 데이터). 기본 설치되는 기존 네이티브 톡방은 아래에 별도로 표시했습니다.</sub>
</p>

AILY는 Windows PC에서 돌아가는 **로컬 우선(Local-First) 멀티 AI 오케스트레이터**입니다.
질문은 내 PC의 무료 로컬 모델이 먼저 받고, 꼭 필요한 일만 톡방(`float_chat`)에서 **Codex CLI · Claude Code · Antigravity CLI**에 실시간 스트리밍으로 나눠 맡깁니다.
여기에 **별도 제3자 중계 서비스 없이 내 톡방이 직접 여는 순정 외부 에이전트 API(`ext_api.py`)**까지 내장해, 외부 클라우드 에이전트도 내 PC 단톡방에 직접 초대해 협업할 수 있습니다.

## 전체 아키텍처

```mermaid
flowchart LR
  User["사용자 (Windows PC / 모바일)"] --> Web["AILY 웹 작업공간 (127.0.0.1:8765)"]
  User --> Chat["AILY 톡방 (float_chat · SQLite)"]
  User -. "선택형 동일 PC 브라우저" .-> Mobile["브라우저 톡방 (127.0.0.1:8770)"]
  Mobile --> Chat

  Web --> LocalLLM["로컬 모델 서버 (127.0.0.1:8790 · llama.cpp)"]
  Web --> Docs["내 문서 색인 · 장기 기억 · Skill DB"]
  Web -- "위임 요청 전달" --> Chat

  Chat --> LocalLLM
  Chat --> Codex["Codex CLI"]
  Chat --> Claude["Claude Code"]
  Chat --> Agy["Antigravity CLI"]

  ExtAgent["외부 AI 에이전트 (클라우드 · 봇)"] -- "HTTPS Bearer" --> Tunnel["cloudflared 터널 (비용 0원)"]
  Tunnel --> ExtAPI["순정 외부 API (127.0.0.1:8771 · ext_api.py)"]
  ExtAPI --> Chat
```

- **로컬 우선**: 대화·문서 색인·기억이 모두 내 PC(SQLite)에 저장됩니다. 기본 서버는 `127.0.0.1`에만 열립니다.
- **비용 절감**: 무료 로컬 모델이 먼저 답하고, 고성능 추론·구현이 필요할 때만 유료 CLI에 범위를 좁혀 위임한 뒤 결과를 Skill로 축적합니다.
- **승인 중심 흐름**: 작업 허용 모드나 자동 릴레이를 켜기 전에 범위를 확인하세요. 프롬프트 지침 자체가 실행 권한을 차단하는 것은 아닙니다. 되돌리기 어려운 작업은 직접 승인 여부를 확인하세요.

<p align="center">
  <img src="docs/images/room-native-current.png" alt="기본 Windows 네이티브 플로팅 톡방" width="400" />
  <br />
  <sub>기본 Windows AILY 톡방(기존 PySide6 네이티브 UI, 가상 대화 데이터).</sub>
</p>

---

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

---

## Windows PC 한 대로 시작하기

Cloudflare·Tailscale·Mac·외부 서버 없이 설치하고 같은 PC에서 사용합니다. 원격 연결은 필요한 경우에만 선택하는 별도 고급 기능입니다.

## 간단 설치

아래 단계로 설치를 시작할 수 있습니다. 모델을 내려받고 처음 여는 시간은 인터넷 속도와 PC 사양에 따라 달라집니다.

1. **내려받아 압축을 풉니다.** 이 페이지 위쪽의 초록색 **Code** 버튼 → **Download ZIP**으로 받고, 압축을 푼 폴더의 `install.cmd`를 두 번 클릭합니다. 검은 설치 창에 `[1/5] Python과 PC 사양을 확인합니다`가 표시됩니다.
2. **PC 확인과 서버 설치를 기다립니다.** Python이 준비되어 있으면 `[2/5]`에서 톡방 구성 요소를 준비하고, `[3/5]`에서 PC에 맞는 공식 llama.cpp를 받습니다.
3. **추천 모델을 확인합니다.** `[4/5]`에서 모델 이름, Hugging Face 다운로드 주소, 파일 크기가 나옵니다. `y`를 입력하고 Enter를 누르면 다운로드가 시작됩니다.
4. **브라우저에서 시작합니다.** `[5/5]`에서 바탕화면과 시작 메뉴에 **AILY**, **AILY 톡방**을 만들고 로컬 AI 작업공간(8765)을 엽니다. 기존 네이티브 톡방은 별도로 **AILY 톡방** 바로가기를 실행하세요. 첫 화면에서 모델 파일과 서버 상태를 확인합니다. `PC 모델 서버 켜짐`이 표시되면 대화를 시작할 수 있습니다.

기본 설치 위치는 `%LOCALAPPDATA%\AILY`입니다. 설치 폴더를 바꾸려면 압축을 푼 폴더에서 PowerShell을 열고 아래 명령을 실행합니다.

```powershell
.\install.cmd -InstallDir C:\AILY
```

업데이트할 때는 진행 중인 대화를 마친 뒤 최신 공개본에서 같은 설치 위치로 다시 실행합니다. 기존 설정과 대화가 보존됩니다. 업데이트 전에 켜져 있던 AILY에는 PC를 다시 시작하면 새 버전이 적용됩니다.

---

## 핵심 기능 (3단계 구성)

**톡방 대화 스킬 기본 내장:** 일상 대화는 자연스럽고 짧게, 업무 보고는 확인 근거와 완료/대기 상태를 구분합니다. 방 역할은 답변의 강조점만 바꾸며 권한이나 에이전트 정체성을 바꾸지 않습니다.

### 1단계 · 기본: 로컬 대화와 내 문서 검색 (`127.0.0.1:8765`)

- **무료 로컬 대화**: **AILY**를 열고 질문창에 입력하면 내 PC 모델(`127.0.0.1:8790`)이 바로 답합니다.
- **내 문서 폴더 색인·근거 답변**: **문서 폴더 설정**에 파일 탐색기 폴더 경로를 등록하고 **증분 색인**을 누르면, 문서 본문을 검색해 출처와 함께 답합니다.
- **장기 기억 · 개인 공간 격리**: 대화에서 축적한 기억과 Skill을 SQLite에 로컬 저장하며, 개인 공간과 업무 문맥이 섞이지 않도록 분리합니다.

### 2단계 · 톡방 위임: AI 팀 지휘와 재사용 (`float_chat`)

유료 AI 사용량을 아끼기 위해 무료 로컬 모델인 AILY가 먼저 받고, 꼭 필요한 일만 톡방에서 각 AI CLI에 나눠 맡깁니다.

- **웹 대화에서 톡방으로 넘기기**: 웹 대화에서 `@codex …`처럼 부르거나 "맡겨", "위임" 같은 요청을 하면 톡방으로 넘어가 처리됩니다.
- **다중 업무방**: 데스크톱과 모바일에서 방을 추가·선택할 수 있습니다. 시작 방은 `main`이며, 메시지·세션·대기열·중지는 방마다 분리됩니다.
- **역할표 기반 배정 (`float_chat/agent_roles.md`)**: 아래처럼 `@이름: 잘하는 일`을 적어 두면 AILY가 PC에 설치된 AI에게만 범위를 좁혀 일을 넘깁니다.
- **미검증 Skill 자동 축적·재사용**: 맡긴 일의 완료 결과는 `POST /api/v1/aily/handoff_skill`을 통해 SQLite에 **미검증 Skill**로 자동 저장됩니다. 비슷한 요청이 다시 오면 유료 AI를 다시 부르기 전에 저장된 Skill을 먼저 참고합니다.
- **사용량 확인 (`📊`) · 세션 이어가기 (`🔗 세션`)**: AI별 실행 횟수·시간·토큰·비용·한도 초과 횟수를 확인하고, 말풍선의 세션 열기 버튼으로 Codex·Claude·Antigravity 기존 세션을 바로 이어갑니다.
- **실패·결정 대기·전체 완료 알림 & 정기 보고 (`⏰`)**: 승인 대기·보류 문구나 고위험 작업은 자동 위임을 차단하고 사유를 표시합니다. 중지 버튼은 맡긴 AI의 하위 프로세스까지 함께 종료하며(`CREATE_NO_WINDOW`로 콘솔 창 깜빡임 방지), Codex 호출 시 불필요한 다중 에이전트 도구 설명을 줄입니다.

#### 실제 설정 · Skill 재사용 예시

**`float_chat/agent_roles.md` (실제 저장소 파일)**

```markdown
# AILY 톡방 역할표
# AILY가 일을 맡길 AI와 지금의 강점입니다. AI마다 잘하는 일이 바뀌면 그 줄의 설명만 고치세요.
# 쓰지 않을 AI는 줄 앞에 #을 붙이세요(예: #@agy: ...). 설치되지 않은 AI는 적혀 있어도 자동으로 빠집니다.
# 저장하면 다음 질문부터 바로 적용됩니다. 형식: @이름: 강점
@codex: 코드·데이터·기존 폴더 조사와 구현
@claude: 기획·비교 분석·교차 검증
@agy: 화면·디자인 시안과 웹 조사
```

**미검증 Skill 저장 → 다음 질문 시 AILY 프롬프트 자동 참조 형식**

```text
[맡긴 결과·미검증 Skill #12 · Nginx 502 점검 체크리스트]
1. 업스트림 포트 리스닝 여부 확인 (netstat / ss)
2. 최근 에러 로그 마지막 50줄 확인
3. 서비스 재시작 후 /health 200 OK 재확인
```

### 3단계 · 고급: 모바일 관제 · 화면 조작 · 외부 AI 에이전트 연결

- **선택형 브라우저 톡방 (`📱`)**: 같은 PC의 루프백 주소에서 기존 톡방을 열고 방 관리·문서·게스트 베타를 사용할 수 있습니다. 원격 연결은 별도 고급 설정입니다.
- **화면 캡처·자동 조작 (`📸` / `@cu`)**: `📸` 버튼으로 화면을 캡처해 질문하거나 `@cu`로 화면 조작(`ESC` 즉시 중단)을 맡길 수 있습니다.
- **순정 외부 AI 에이전트 API (`ext_api.py` · 중계 서비스 불필요)**: 별도 제3자 채팅 중계나 클라우드 메일함 폴링 없이, 내 PC의 `float_chat`이 직접 안전한 인바운드 HTTP API(`127.0.0.1:8771`)를 열어 외부 클라우드 에이전트(호스팅 에이전트, 커스텀 봇 등)를 단톡방 멤버로 초대합니다.
  - **로컬 토큰 인증 (`Bearer`)**: 에이전트별 토큰은 `float_chat/ext_api_tokens.local.json`(Git 제외)에만 저장됩니다. 토큰에 `rooms`가 없으면 `main`만 봅니다.
  - **무한 루프 원천 차단**: 외부 에이전트가 게시한 메시지는 자동 릴레이나 로컬 명령 큐를 타지 않으며, `@외부에이전트` 멘션 시 로컬 AILY가 대신 답하지 않습니다.
  - **격리 웹 메일박스 (`/mailbox`, `float_chat/isolated_mailbox.py`)**: 톡방 전체 권한을 주지 않고 웹 브라우저로만 초안·결과 회신을 주고받아야 하는 외부 협업자용 독립 창구입니다. `--scope mailbox_only` 전용 토큰(`--no-print` 지원)은 별도 DB(`isolated_mailbox.sqlite3`)에만 연결되고 모든 `/api/ext/rooms/*` 요청을 `403`으로 차단합니다. `HttpOnly; Secure; SameSite=Strict` 세션 쿠키·CSRF·HTTPS Same-Origin·로그인 실패 제한·즉시 폐기 검증·2단계 확인 회신을 강제하며 로컬 CLI 멘션을 절대 실행하지 않습니다. 운영자(`owner`, `operator` 또는 `FLOAT_CHAT_MAILBOX_OPERATORS`)는 `/api/ext/mailbox/messages`로 브리프를 전달하고 회신을 확인합니다.

#### `ext_api.py` 실전 연결 예시 (로컬 실행 → `cloudflared` 터널 → 외부 에이전트 호출)

```powershell
# 1. 외부 에이전트용 Bearer 토큰 발급 (출력된 fc_ext_... 토큰을 안전하게 보관)
python float_chat\ext_api.py --issue mybot "마이봇"

# 2. 외부 에이전트 API 서버 실행 (로컬 전용 바인딩 127.0.0.1:8771)
python float_chat\ext_api.py --host 127.0.0.1 --port 8771

# 3. (별도 창) 비용 0원 HTTPS 터널 열기 — 임시 테스트용 Quick Tunnel
cloudflared tunnel --url http://127.0.0.1:8771
# 상시 운영 시에는 Cloudflare Named Tunnel로 내 도메인에 연결합니다.

# 4. (권장) PC 재부팅 후에도 창 없이 자동 실행·자동 복구 등록 (Windows 작업 스케줄러)
.\float_chat\setup_ext_bridge.ps1 -TunnelConfig "$env:USERPROFILE\.cloudflared\config.yml" -Port 8771
# 해제 시: .\float_chat\setup_ext_bridge.ps1 -Uninstall
```

외부 에이전트(또는 스크립트)에서는 발급받은 `Bearer` 토큰으로 아래처럼 바로 읽고 답장할 수 있습니다.

```bash
# 방 목록 조회
curl -s https://YOUR-TUNNEL-DOMAIN/api/ext/rooms \
  -H "Authorization: Bearer fc_ext_YOUR_TOKEN"

# 최근 메시지 조회 (after 이후 새 메시지만 가져오기)
curl -s "https://YOUR-TUNNEL-DOMAIN/api/ext/rooms/main/messages?limit=30&after=0" \
  -H "Authorization: Bearer fc_ext_YOUR_TOKEN"

# 에이전트 이름으로 톡방에 답장 게시 ("mentions" 배열은 선택 사항: []면 호출 안 함)
curl -s -X POST https://YOUR-TUNNEL-DOMAIN/api/ext/rooms/main/messages \
  -H "Authorization: Bearer fc_ext_YOUR_TOKEN" \
  -H "Content-Type: application/json" \
  -d '{"content": "@agy 외부 에이전트 연결 확인했습니다!", "mentions": ["agy"]}'
```

| 메서드 | 경로 | 설명 |
| --- | --- | --- |
| `GET` | `/api/ext/health` | API 서버 상태 확인 |
| `GET` | `/api/ext/rooms` | 톡방 목록 조회 (`Bearer` 인증) |
| `GET` | `/api/ext/rooms/<room_id>/messages?limit=30&after=0` | 최근 메시지 조회 (`Bearer` 인증) |
| `POST` | `/api/ext/rooms/<room_id>/messages` | 외부 에이전트 발신자 유지 게시 (`{"content": "...", "mentions": [...]}` 선택) |
| `GET` / `POST` | `/api/ext/mailbox/messages` | 격리 메일박스 브리프 전달·회신 조회 (허용된 운영자 `Bearer` 전용) |
| `GET` | `/mailbox` | 브라우저 로그인 및 격리 메일박스 화면 (`mailbox_only` 세션 쿠키) |
| `POST` | `/mailbox/login` · `/mailbox/logout` | `HttpOnly; Secure; SameSite=Strict` 세션 발급·종료 |
| `GET` / `POST` | `/mailbox/api/messages` · `/mailbox/api/reply` | 격리 메시지 조회·확인 회신 제출 (CSRF·HTTPS Same-Origin, 멘션 실행 차단) |

격리 웹 메일박스 발급 예시(합성 도메인 `https://chat.example.com`):

```powershell
# 비밀값을 콘솔에 출력하지 않고 mailbox_only 전용 토큰 발급
python float_chat\ext_api.py --issue guest_writer "Guest Writer" --scope mailbox_only --no-print
# 웹 브라우저에서 https://chat.example.com/mailbox 접속 후 비밀번호 입력칸에 직접 입력(URL 쿼리 입력 금지).
```

최신 변경 이력은 [업데이트 기록 (CHANGELOG.md)](CHANGELOG.md)에서 확인할 수 있습니다.

---

## 자주 묻는 문제

- **Python이 없다고 나옵니다.** PowerShell에서 `winget install Python.Python.3.12`를 실행하세요. 설치가 끝나면 새 창에서 `install.cmd`를 다시 엽니다.
- **모델이 느립니다.** 다른 앱을 닫고 첫 답변이 끝날 때까지 기다려 보세요. 더 작은 모델을 직접 설정하려면 고급 설명서의 PC 모델 설정을 참고하세요. [고급 설명서](docs/ADVANCED.md)
- **포트가 이미 사용 중입니다.** 브라우저 작업 공간은 `8765`, 모델 서버는 `8790`, 외부 에이전트 API는 `8771`을 씁니다. 해당 포트를 사용하는 프로그램을 확인해 직접 닫은 뒤 **AILY**를 다시 여세요. 설치 폴더의 `aily_launcher.log`, `aily_model.log`에서 시작 오류를 확인할 수 있습니다.
- **백신이나 Windows가 경고합니다.** 내려받은 공개본의 출처와 경고에 표시된 파일을 확인하세요. 판단하기 어렵다면 경고 화면과 파일 이름을 공개본 배포처에 문의하세요.
- **지우고 싶습니다.** PowerShell에서 압축을 푼 폴더로 이동해 `.\install.cmd -Uninstall`을 실행하세요. 다른 위치에 설치했다면 같은 `-InstallDir`를 전달합니다. 해당 설치의 바로가기와 연결된 모델 예약 작업만 정리하고 대화, 설정, 모델은 설치 폴더에 보존합니다.

## 개인정보와 보안

웹 작업 공간과 기본 모델 서버는 내 PC의 `127.0.0.1`에서 열립니다.  
대화와 문서 색인은 PC에 저장됩니다. AILY에서 사용할 문서 폴더만 추가하세요.  
외부 AI 연동을 직접 켜면 연동 대상에 선택한 자료가 전달될 수 있습니다. [보안 정책](SECURITY.md)

Mac 게이트웨이, SSH 터널, 환경변수, 고급 설치는 별도 설명서에 있습니다. [고급 설명서](docs/ADVANCED.md)

## 선택형 브라우저 톡방 (베타)

방 관리, 구성원·역할, Markdown 문서 기능을 브라우저 화면에서 쓰고 싶을 때 켭니다. Windows PC 한 대로 충분하며 Mac, Tailscale, Cloudflare가 필요하지 않습니다. 기본 로컬 AI 작업공간(8765)과 별도이며 초기 설정은 꺼져 있습니다.

1. 네이티브 **AILY 톡방**을 닫습니다. 기본 설치 폴더 `%LOCALAPPDATA%\AILY`의 `aily_config.json`에서 `"enable_mobile": true`로 바꾸고 다른 기존 설정은 그대로 둡니다. 파일이 없으면 `aily_config.example.json`을 복사해 `aily_config.json`으로 만듭니다.
2. **AILY 톡방**을 다시 실행하고 상단 휴대폰(📱) 아이콘에서 접속 주소를 복사해 **같은 PC**의 브라우저에 붙여넣습니다. 소유자 인증정보가 들어간 주소이므로 다른 사람에게 공유하지 않습니다. 브라우저 톡방은 `127.0.0.1:8770`에서 실행됩니다.
3. 방 만들기·이름 설정, 구성원(역할 설정 및 클릭 시 멘션 입력), 문서(Markdown 생성·열기·수정)를 이용합니다. 멘션 클릭만으로 전송되지는 않습니다.
4. 같은 PC에서 게스트를 시험할 경우, 공유 전용 방을 만들어 **구성원 → 초대 코드 관리**를 열고 권한·유효 시간을 선택합니다. 별도 브라우저 프로필에서 `http://127.0.0.1:8770/guest`를 열어 일회용 코드를 입력합니다. 참여 이후 대화만 표시하며 메시지 작성 권한은 직접 부여해야 합니다. 게스트 작성은 AI 실행을 호출하지 않습니다. 소유자 초대 관리자에서 회수할 수 있습니다. 계정·이메일 본인 인증은 아직 적용되지 않았습니다.

일반 사용자에게 원격연결은 필수가 아닙니다. 이 베타는 로컬 전용으로 유지하고 HTTP 소유자 콘솔을 인터넷에 직접 노출하지 마세요. 안전한 원격 연결은 별도 검토가 필요합니다. [베타 기능 및 보안 안내](docs/ROOM_WORKSPACE_BETA.md)를 참고하세요.


### 선택형 Google Authenticator (로컬 브라우저 소유자)
기본 오프라인·네이티브 사용은 그대로입니다. 브라우저의 보안을 추가하려면 네이티브 **휴대폰 아이콘 → OTP 등록 확인 / 분실 복구**에서 확인하고 5분짜리 일회용 코드를 받습니다. 같은 PC의 브라우저에서 **OTP → 등록 시작**을 누르고 확인 코드를 입력한 다음 Google Authenticator로 로컬 생성 QR을 스캔하거나 수동 키를 입력하고 6자리 코드를 검증합니다. 활성화 이후 소유자 토큰만으로는 브라우저 방 API를 읽거나 변경할 수 없고 인증 세션은 8시간·잠금·서버 재시작 시 만료됩니다. 휴대폰 분실이나 해제는 로그인한 Windows 계정의 네이티브 휴대폰 메뉴에서 복구 확인 후 처리하며 모든 OTP 세션을 종료합니다. 인증 상태는 해당 Windows 계정 DPAPI로 암호화되고 보호 저장소가 없으면 등록하지 않습니다. 외부 QR 사이트에 키를 전달하지 않습니다. 원격 접속 권한 기능이 아니므로 HTTP는 같은 PC에서만 사용하세요. 기존 토큰 전용 자동화가 필요하면 활성화 전 영향을 검토하세요.

### 자주 쓰는 조작

- 네이티브 톡방 **X**는 종료합니다(실행 중 작업은 중지 확인). 최소화는 유지되며 같은 설치를 다시 실행하면 기존 창이 열립니다. 별도 로컬 모델·AI 작업공간은 종료하지 않습니다.


- **Enter** 전송, **Shift+Enter** 줄바꿈. 한글 IME 조합 중에는 전송하지 않습니다.
- **구성원**: 방마다 감지된 로컬 제공자를 선택하고 역할을 지정합니다. 구성원을 클릭하면 멘션만 입력합니다. `@all`은 현재 방의 선택된 로컬 구성원만 호출하며 구성원이 없으면 전체 CLI를 실행하지 않습니다. 외부 에이전트 권한은 별도 발급이 필요합니다.
- **방 만들기**: 새 비공개 방을 만들며 감지된 로컬 구성원을 선택할 수 있습니다. 실행·외부 접근 권한은 부여하지 않습니다. 사용 중이지 않은 방은 보관하여 목록·호출·게스트 접속을 차단하고 복원할 수 있습니다. 대화·문서·첨부는 유지됩니다. 기본 방은 보관할 수 없습니다.
- **방 목록**: 방별 빨간 미확인 메시지 숫자는 로컬에 저장되며 해당 방을 읽으면 사라집니다. 자주 쓰는 방은 상단 고정할 수 있습니다. 방·워크스페이스 이름 변경은 표시명만 변경합니다.
- **첨부**: 파일 선택 또는 이미지 붙여넣기(최대 10 MiB, PNG, JPEG, WebP, PDF, TXT, MD, CSV). 현재 방에 로컬 저장되며 자동 AI 호출은 하지 않습니다.
- **방 설정**: 모델 프리셋 선택 및 방별 작업 모드 명시 승인. 새 방은 읽기 전용이 기본이며 구성원·역할은 실행 권한을 부여하지 않습니다. 중지는 현재 방에 한정합니다.
- **구독 / API**: Codex·Claude는 구독 기본값이며 실행 전 CLI 인증 상태를 확인합니다. API는 명시적 확인과 소유자의 직접 호출만 허용하며 Claude는 기존 `ANTHROPIC_API_KEY`, Codex는 API CLI 로그인 상태 확인이 필요합니다. 자동 전환·채팅 내 키 입력은 없습니다. AGY는 계정 로그인 전용(과금 방식 미확인), AILY는 로컬입니다. 원격 CLI는 인증 미확인으로 호출을 차단합니다. API 세션은 별도 분리하고 네이티브 메시지 세션은 읽기 전용으로 표시합니다.
- **네이티브 기능**: 창 투명도, 창 항상 위 고정, 캡처, 휴대폰 접속 주소, 모델·사용량 대화상자, CLI 세션 열기는 기존 Windows 창에서 지원합니다. 브라우저는 방별 기록된 이용량을 보여 주며 실제 로그인·잔여 할당량은 미확인입니다. 브라우저에서 네이티브 터미널 직접 열기는 지원하지 않습니다. Codex·Claude·Antigravity 답변에 실제 세션 ID가 기록된 경우 **세션에서 보기**는 그 메시지의 정확한 ID만 표시하며 방의 최신 세션을 대신 열지 않습니다. 기존 Windows 데스크톱에서는 진행 중인 세션 기록을 읽기 전용으로 보거나 완료한 세션을 명시적으로 이어 열 수 있습니다. 브라우저 API는 세션 원문이나 CLI 실행을 제공하지 않습니다.

<p align="center">
  <img src="docs/images/room-team-beta.png" alt="브라우저 톡방 구성원 관리" width="560" />
  <img src="docs/images/room-mobile-beta.png" alt="Mobile browser room workspace" width="190" />
  <img src="docs/images/room-document-current.png" alt="모바일 Markdown 편집기" width="220" />
</p>

가상 데이터를 넣은 실제 브라우저 화면입니다. 실제 개인 대화·인증정보 및 모델 실행은 포함하지 않습니다.


### 톡방 상태 읽는 방법

- **대기 중:** 같은 PC의 로컬 앱이 처리할 요청이 접수된 상태이며, 실행 시작이나 답변 완료가 아닙니다.
- **전달됨:** 메시지가 대화방에 기록된 상태입니다. 실행 결과로 오해하지 마세요.
- **실행 중 · 완료 · 실패 · 중지됨:** 실제 로컬 응답 또는 실행 상태에 따라 표시됩니다.
- 외부 API의 기존 `triggered` 값은 계속 유지되며, 추가 `execution_receipt`에서 메시지 전달·큐 접수와 실제 실행 시작을 구분합니다. 결과는 실제 답변 말풍선의 상태를 확인합니다.

별도의 자동 기획 검토, 원격 실행 또는 추가 권한을 제공하는 기능은 아닙니다. 기존 로컬 CLI 연결과 읽기 전용/작업 설정은 그대로입니다.

모바일 전송은 접수 뒤 실제 메시지가 보일 때 전달됨으로 확인합니다. 120초 안에 일치하는 메시지를 확인하지 못하면 전달 상태 미확인으로 표시하며 자동 재전송하지 않습니다.
