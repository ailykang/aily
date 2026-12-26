# 업데이트 기록 (Changelog)

AILY 공개본의 주요 변경 사항을 날짜별로 기록합니다.

## 2026-12-26

- **격리 웹 메일박스 (`float_chat/isolated_mailbox.py`, `ext_api.py`)**: 톡방 전체 권한 없이 외부 웹 브라우저에서 업무 브리프를 읽고 확인된 회신만 제출할 수 있는 독립 창구(`/mailbox`)와 운영자 브리지(`/api/ext/mailbox/messages`)를 추가했습니다.
  - 전용 DB(`isolated_mailbox.sqlite3`) 물리 분리, `mailbox_only` 토큰 3중 차단(모든 `/api/ext/rooms/*` 403), `HttpOnly; Secure; SameSite=Strict` 세션 쿠키, CSRF, HTTPS Same-Origin, 로그인 실패 제한(IP·전역), 토큰 폐기/회전 즉시 무효화, URL 비밀값 차단, 2단계 확인 회신(`mentions_disabled=true`, 로컬 CLI 실행 차단) 및 `--no-print` 비공개 토큰 발급 옵션을 포함합니다.
- **톡방 다중 업무방 (`float_chat`)**: 데스크톱과 모바일에서 방을 추가·선택할 수 있습니다. 시작 방은 `main`이며, 메시지·세션·대기열·중지는 방마다 분리됩니다.
- **외부 API 방 범위**: 토큰에 `rooms`가 없으면 기존처럼 `main`만 봅니다. 새 방은 해당 방이 토큰에 적혀 있을 때만 열고, 목록·조회·게시도 그 범위로 제한합니다.

## 2026-12-16 (`v0.9.0`)

- **순정 외부 에이전트 API 신설 (`float_chat/ext_api.py`, `d0ccf31`)**: 별도 제3자 중계 서비스 없이 `127.0.0.1:8771`에서 Bearer 토큰 인증 기반 HTTP API(`/api/ext/health`, `/rooms`, `/rooms/<id>/messages`)를 열어 외부 클라우드 에이전트·봇이 `float_chat` 단톡방에 직접 참여할 수 있게 했습니다.
- **외부 에이전트 발신자 유지·안전한 멘션 파싱 (`float_chat/ext_api.py`, `engine.py`, `app.py`, `test_ext_api.py`)**:
  - 로컬 AI를 호출하는 외부 에이전트 메시지도 `user`로 덮어쓰지 않고 고유 `sender` ID·표시 이름을 유지하며 전용 `ext_trigger` 큐로 지정된 대상만 실행합니다.
  - 펜스 코드 블록·인라인 백틱(`` `@codex` ``)과 본문 중간의 설명용 멘션을 무시하고 줄 맨 앞의 명시적 호출 또는 선택적 `"mentions"` 배열만 트리거하며, 외부 API에서 `@ssh`/`@cu` 같은 고권한 타깃 호출을 차단합니다.
  - SQLite 연결 닫힘 누수를 막고 단위 테스트(`test_ext_api.py`) 5종을 추가했습니다.
- **외부 API·터널 무창 자동실행·자동복구 브리지 (`float_chat/run_ext_bridge.pyw`, `setup_ext_bridge.ps1`)**: 터미널을 닫거나 PC를 재부팅해도 `ext_api.py`와 선택적 Cloudflare Named Tunnel이 Windows 로그인 시 창 없이 자동 기동되고, 비정상 종료 시 5초 뒤 자동 복구되도록 원클릭 등록/해제 스크립트를 추가했습니다.
- **글로벌 문서 구조 개편 (`README.md`, `README.ko.md`)**: 영문 기본 `README.md`와 한국어 `README.ko.md`를 분리하고, Mermaid 전체 아키텍처 도식·3단계 기능 계층화·`agent_roles.md`/미검증 Skill 실제 예시·`ext_api.py` + `cloudflared` + `curl` 실전 가이드를 보강했습니다.

## 2026-12-08

- **톡방 단독 실행 경로 수정 (`float_chat/engine.py`, `float_chat/run_float_chat.pyw`)**: `PYTHONPATH`를 따로 지정하지 않아도 `run_float_chat.bat`, `run_float_chat.pyw`, `test_float_chat.py`가 상위 폴더의 `aily_config.py`를 정상 임포트하도록 수정했습니다.
- **문서 보강 (`README.md`, `CHANGELOG.md`)**: 최근 추가된 톡방 기능(세션 바로보기·알림·정기 보고·릴레이 안전 차단 등)을 반영하고 변경 이력을 정리했습니다.

## 2026-12-07 ~ 2026-12-08 (`9d9f610` ~ `c8f6b20`)

- **세션 바로보기 버튼 (`float_chat/session_view.py`, `c8f6b20`)**: 톡방의 AI 답변 말풍선에서 해당 CLI 세션(`Codex`·`Claude`·`Antigravity`)을 바로 열어 이어서 보거나 대화할 수 있는 "세션에서 열기" 버튼을 추가했습니다.
- **실패·결정 대기·전체 완료 알림 (`bda2f55`)**: 톡방 작업 중 오류가 발생하거나, 사용자 승인/결정이 필요하거나, 위임된 모든 작업이 완료되었을 때 알림으로 바로 알려줍니다.
- **릴레이 요청의 대화 처리 개선 (`6a57bbe`)**: 릴레이 안내·메모 관련 요청을 명령 오실행 없이 일반 대화로 자연스럽게 처리합니다.
- **정기 AILY 보고 근거 강화 (`8b6199d`)**: 정기 중간 보고 시 톡방에 기록된 실제 AI 답변을 바탕으로 현황을 정리합니다.
- **`@all` 멘션에 AILY 포함 (`b22fdea`)**: `@all` / `@전체` 호출 시 로컬 AILY도 함께 참여합니다.
- **회의 릴레이 안전 차단 및 다른 AI 보고 공유 (`9d9f610`)**: AILY가 톡방의 다른 AI 최근 보고를 함께 참고해 요약할 수 있도록 연동하고(개인 공간 격리), 승인 대기·보류 문구나 고위험 작업 자동 위임 차단 시 톡방에 사유를 표시합니다.

## 2026-12-06 (`95de170`)

- **톡방 위임 라우팅·역할표·미검증 Skill**: 웹 대화의 위임 요청을 톡방으로 넘기고, `float_chat/agent_roles.md` 역할표와 설치된 CLI 기준으로 작업을 나눠 맡긴 뒤 결과를 미검증 Skill로 저장해 재사용합니다.
- **사용량 모니터 (`📊`)**: 오늘과 최근 7일의 AI별 실행 횟수·소요 시간·토큰·비용·실패/한도 초과 통계를 톡방에서 바로 확인합니다.
- **하위 프로세스 트리 중지·안전 가드**: 중지 버튼 클릭 시 위임된 CLI의 하위 프로세스까지 함께 종료하고, 읽기 전용 방에서는 AI가 요청한 `@ssh`·`@cu` 실행을 차단합니다.
- **세션 이어가기 (`🔗 세션`) · 모바일 관제 (`📱`) · 화면 캡처/조작 (`📸` / `@cu`) · 정기 중간 보고 (`⏰`)** 지원.

## 초기 공개 (`700b742` ~ `d09e3be`)

- Windows 원클릭 설치 프로그램(`install.cmd`), RAM/VRAM 기반 로컬 모델 자동 추천, 로컬 문서 증분 색인(`v0.5`), 장기 기억·Skills(`v0.6`), 읽기 전용/승인 실행 도구(`v0.7`), 멀티 AI 오케스트레이터(`v0.8`), 플로팅 멀티 AI 톡방(`float_chat`) 최초 공개.
