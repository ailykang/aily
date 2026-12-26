# 보안 정책

## 기본 동작

- 웹 작업 공간, Mac 게이트웨이, 모바일 웹 서버는 `127.0.0.1`에만 바인딩합니다. PC의 llama.cpp를 직접 띄울 때도 `--host 127.0.0.1`을 사용합니다.
- 톡방의 SSH 원격 실행, 모바일 웹 서버, Computer Use는 기본적으로 꺼져 있습니다. 각각 `ssh_host`, `enable_mobile`, `enable_computer_use`를 설정해야 동작합니다. Mac 게이트웨이는 클라이언트에 `mac_gateway_url`을 지정한 경우에만 사용합니다.
- Windows 웹 화면은 로컬 요청 토큰을, 통합 API와 Mac 게이트웨이는 인증 키를, 모바일 웹 서버는 별도 토큰을 사용합니다. 인증 키와 토큰이 포함된 모바일 주소는 공유하지 마세요. Windows 통합 키는 `%LOCALAPPDATA%\AILYLocalAI\api.key`에, 모바일 토큰은 `float_chat/mobile_access.key`에 저장됩니다.
- 격리 웹 메일박스(`/mailbox`)는 `float_chat.sqlite3`와 분리된 `isolated_mailbox.sqlite3`만 사용하며, `mailbox_only` 스코프 토큰 외에는 로그인을 거부합니다. URL 쿼리에 토큰을 붙이면 차단(`400`)되며, 회신은 로컬 CLI 멘션을 실행하지 않습니다. `--issue ... --scope mailbox_only --no-print`로 발급해 콘솔·채팅·로그 노출을 피하세요.
- 신뢰하는 폴더와 SSH 호스트만 등록하세요. 외부 AI CLI의 권한과 데이터 처리는 각 CLI의 설정을 따릅니다. 작업 모드에서 외부 CLI에 전달되는 맥락과 작업 권한을 확인하세요.

## 취약점 제보

GitHub 저장소의 **Security** 탭에서 **Report a vulnerability**를 선택해 비공개로 제보해 주세요. 영향받는 버전, 재현 조건, 영향 범위와 확인 가능한 증거를 제공하되 실제 토큰, 개인 정보, 업무 원문은 가려 주세요.
