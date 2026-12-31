# AILY

> **A free local LLM on your Windows PC that triages first, then orchestrates Claude Code, Codex CLI, Antigravity CLI, and external AI agents in one shared talk room.**

**English** | [한국어](README.ko.md)

![Windows](https://img.shields.io/badge/Windows-10%20%2F%2011%20x64-0078D6?logo=windows&logoColor=white)
![Python](https://img.shields.io/badge/Python-3.12%2B-3776AB?logo=python&logoColor=white)
![Local-First](https://img.shields.io/badge/Local--First-SQLite%20%2B%20llama.cpp-10B981)
![Zero Relay](https://img.shields.io/badge/External%20Agent%20API-Native%20HTTPS-111111)

<p align="center">
  <img src="docs/images/room-desktop-current.png" alt="Optional browser workspace with rooms, team messages and a document card" width="900" />
  <br />
  <sub>Current optional browser workspace beta (same PC; synthetic sample messages, not live agent execution). The default installed native talk room is shown below.</sub>
</p>

**AILY** is a **local-first multi-AI orchestrator for Windows** built to save paid AI quota without giving up power.
Your free on-device model (`llama.cpp`) handles everyday questions and local document search first. When deeper coding, analysis, or review is needed, AILY delegates narrowly scoped tasks in its floating talk room (`float_chat`) to **Codex CLI, Claude Code, and Antigravity CLI** with live streaming—and saves completed results as reusable **unverified Skills** so you don't pay twice for the same work.

It also ships with a **native inbound External Agent API (`float_chat/ext_api.py`)** so external cloud agents or custom bots can join your local group chat directly over HTTPS (`cloudflared`)—with **zero third-party relay services**.

## Architecture

```mermaid
flowchart LR
  User["User (Windows PC / Mobile)"] --> Web["AILY Web Workspace (127.0.0.1:8765)"]
  User --> Chat["AILY Talk Room (float_chat · SQLite)"]
  User -. "Opt-in same-PC browser" .-> Mobile["Browser Room Console (127.0.0.1:8770)"]
  Mobile --> Chat

  Web --> LocalLLM["Local Model Server (127.0.0.1:8790 · llama.cpp)"]
  Web --> Docs["Local Doc Index · Long-Term Memory · Skill DB"]
  Web -- "Delegate Complex Tasks" --> Chat

  Chat --> LocalLLM
  Chat --> Codex["Codex CLI"]
  Chat --> Claude["Claude Code"]
  Chat --> Agy["Antigravity CLI"]

  ExtAgent["External AI Agents (Cloud / Bots)"] -- "HTTPS Bearer" --> Tunnel["cloudflared Tunnel (Free)"]
  Tunnel --> ExtAPI["Native External API (127.0.0.1:8771 · ext_api.py)"]
  ExtAPI --> Chat
```

- **Local-First by Default**: Chats, document indexes, memory, and Skills stay in local SQLite on `127.0.0.1`.
- **Save Paid AI Quota**: Free local LLM triages first; paid CLIs only run narrowly scoped tasks, and their answers are cached as reusable Skills.
- **Approval-aware workflow**: Review scope and settings before enabling work mode or automatic agent relay. Prompt guidance is not an authorization boundary. Confirm irreversible actions yourself.

<p align="center">
  <img src="docs/images/room-native-current.png" alt="Default Windows native floating talk room" width="400" />
  <br />
  <sub>Default Windows AILY Talk Room (native PySide6 UI, synthetic sample messages).</sub>
</p>

---

## Requirements

- **OS**: Windows 10 or 11 (x64)
- **Runtime**: Python 3.12+ and an internet connection for the initial `llama.cpp` and model download
- **GPU (Optional)**: NVIDIA CUDA is auto-detected by `install.cmd`
- **External CLIs (Optional)**: Codex CLI, Claude Code, and Antigravity CLI are not bundled. Install and sign in to whichever ones you already use. Without any CLI, AILY still works as a local chat and document-search workspace.
- **Mac Support**: AILY's host app is Windows-only; a Mac can be attached as an optional helper inference server ([Advanced Guide](docs/ADVANCED.md)).

| System RAM | NVIDIA VRAM | Recommended Model | Approx. Size |
| --- | --- | --- | --- |
| < 16 GB | Any | Qwen3 1.7B Q8_0 | 1.8 GB |
| 16 GB+ | Below next tier | Qwen3 4B Instruct Q4_K_M | 2.5 GB |
| 24 GB+ | 8 GB+ | Qwen3 30B-A3B Q4_K_M (MoE) | 18.6 GB |

---

## Start on one Windows PC

No Cloudflare, Tailscale, Mac, or public server is required. Install the local model once and use AILY on the same PC. Optional remote access is an advanced feature, not a setup step.

## Quick install

1. Click **Code → Download ZIP** on GitHub, extract it, and double-click **`install.cmd`**.
2. Wait while `[1/5]`–`[3/5]` verify Python, prepare `float_chat`, and download the official `llama.cpp` server matching your hardware.
3. Confirm the recommended model download (`y` + Enter) in `[4/5]`.
4. `[5/5]` creates Desktop / Start Menu shortcuts (**AILY**, **AILY 톡방**) and opens the local AI workspace (port 8765). Once the model server shows ready, start chatting. Open the separate **AILY Talk Room** desktop shortcut for the native chat (default).

Default install directory is `%LOCALAPPDATA%\AILY`. To customize:

```powershell
.\install.cmd -InstallDir C:\AILY
```

To uninstall shortcuts and model tasks while preserving your chats, config, and downloaded models:

```powershell
.\install.cmd -Uninstall
```

---

## Key Capabilities (3 Tiers)

### Tier 1 · Core: Local Chat & Document Search (`127.0.0.1:8765`)

- **Free Local Chat**: Questions hit your local `llama.cpp` server (`127.0.0.1:8790`) first with zero API cost.
- **Incremental Local Document Index**: Register local folders and run incremental indexing so AILY answers with grounded file references.
- **Long-Term Memory & Scope Isolation**: Personal and work scopes stay separated in local SQLite.

### Tier 2 · Talk Room Orchestration (`float_chat`)

- **Web-to-Talkroom Handoff**: Explicit `@codex` / `@claude` / `@agy` mentions or delegation requests move cleanly into the multi-AI talk room.
- **Multiple work rooms**: Create and switch rooms from the desktop or mobile console. Startup selects `main`. Messages, sessions, queues, and Stop stay in the originating room.
- **Built-in group chat style**: Natural brief chat, evidence-based work summaries, and restrained collaboration are enabled by default. Room roles provide emphasis, never permissions or identity.
- **Editable Role Routing (`float_chat/agent_roles.md`)**: Map each CLI's strengths in plain text; uninstalled CLIs are skipped automatically.
- **Reusable Unverified Skills**: Completed delegations are saved via `POST /api/v1/aily/handoff_skill` as **unverified Skills** and automatically consulted on future similar questions before re-invoking paid CLIs.
- **Usage Dashboard (`📊`) & Session Resume (`🔗`)**: Track today / 7-day runs, latency, tokens, cost, and quota hits per CLI, and open or resume native CLI sessions directly from message bubbles.
- **Safe Relay & Process-Tree Stop**: High-risk or approval-pending steps halt auto-relay with a clear reason; the Stop button terminates delegated child process trees cleanly (`CREATE_NO_WINDOW`, no console flicker).

#### Real Configuration & Skill Reuse Examples

**`float_chat/agent_roles.md` (included in this repo)**

```markdown
# AILY 톡방 역할표
# Format: @name: strengths (comment out unused CLIs with #)
@codex: 코드·데이터·기존 폴더 조사와 구현
@claude: 기획·비교 분석·교차 검증
@agy: 화면·디자인 시안과 웹 조사
```

**Unverified Skill auto-injected into AILY context on similar follow-up requests**

```text
[맡긴 결과·미검증 Skill #12 · Nginx 502 점검 체크리스트]
1. Verify upstream port listener (netstat / ss)
2. Inspect the last 50 lines of the error log
3. Restart service and verify /health returns 200 OK
```

### Tier 3 · Advanced: Mobile Console, Screen Assist & Native External Agent API

- **Optional browser room console (`📱`)**: Same-PC loopback access to your live talk room, with room tools and scoped guest beta. Remote access is an advanced separate setup.
- **Screen Capture & Computer Use (`📸` / `@cu`)**: Attach a screenshot to a question or delegate guarded screen actions (press `ESC` anytime to abort).
- **Native External Agent API (`float_chat/ext_api.py`, Zero Relay)**: Expose a lightweight Bearer-authenticated HTTP API on `127.0.0.1:8771` so external cloud agents or custom bots can read rooms and post replies directly into `float_chat`.
  - **Local Token Store**: Issued Bearer tokens stay only in `float_chat/ext_api_tokens.local.json` (git-ignored). Tokens without a `rooms` list can access `main` only.
  - **Identity Preservation & Safe Mention Routing**: External posts always keep their own `sender` ID and display name (never overwritten as `user`). Only explicit leading mentions (or an optional `"mentions": ["agy"]` array) trigger local agents; inline/fenced code spans, mid-sentence mentions, and privileged `@ssh`/`@cu` targets are ignored to prevent unintended wake-ups or loops.
  - **Isolated Browser Mailbox (`/mailbox`, `float_chat/isolated_mailbox.py`)**: Need a browser-only external collaborator (such as a scheduled content draft assistant) without granting access to your talk rooms? Issue a dedicated `--scope mailbox_only` token (`--no-print` supported). It stores messages in a separate SQLite file (`isolated_mailbox.sqlite3`), enforces `HttpOnly; Secure; SameSite=Strict` sessions + CSRF + HTTPS Same-Origin + login rate limiting + live token revocation, blocks all `/api/ext/rooms/*` endpoints (`403`), requires 2-step confirmation on replies, and never triggers local CLI agents. Allowlisted operators (`owner`, `operator`, or `FLOAT_CHAT_MAILBOX_OPERATORS`) exchange briefs and read replies via `/api/ext/mailbox/messages`.

#### Practical `ext_api.py` Setup (`127.0.0.1:8771` + `cloudflared` + `curl`)

```powershell
# 1. Issue a Bearer token for an external agent (keep the printed fc_ext_... token private)
python float_chat\ext_api.py --issue mybot "MyBot"

# 2. Start the local-only External Agent API server (default 127.0.0.1:8771)
python float_chat\ext_api.py --host 127.0.0.1 --port 8771

# 3. (In a separate terminal) Expose over HTTPS for free via Cloudflare Quick Tunnel
cloudflared tunnel --url http://127.0.0.1:8771
# For permanent setups, bind a Cloudflare Named Tunnel to your own domain.

# 4. (Recommended) Keep ext_api + Named Tunnel running automatically across reboots (windowless + auto-restart)
.\float_chat\setup_ext_bridge.ps1 -TunnelConfig "$env:USERPROFILE\.cloudflared\config.yml" -Port 8771
# Remove anytime: .\float_chat\setup_ext_bridge.ps1 -Uninstall
```

Example requests from an external agent or script:

```bash
# List rooms
curl -s https://YOUR-TUNNEL-DOMAIN/api/ext/rooms \
  -H "Authorization: Bearer fc_ext_YOUR_TOKEN"

# Fetch new messages after message ID 0
curl -s "https://YOUR-TUNNEL-DOMAIN/api/ext/rooms/main/messages?limit=30&after=0" \
  -H "Authorization: Bearer fc_ext_YOUR_TOKEN"

# Post a reply as the external agent (optional "mentions" array controls which local agents wake up)
curl -s -X POST https://YOUR-TUNNEL-DOMAIN/api/ext/rooms/main/messages \
  -H "Authorization: Bearer fc_ext_YOUR_TOKEN" \
  -H "Content-Type: application/json" \
  -d '{"content": "@agy External agent connected and ready!", "mentions": ["agy"]}'
```

| Method | Endpoint | Description |
| --- | --- | --- |
| `GET` | `/api/ext/health` | Health check |
| `GET` | `/api/ext/rooms` | List rooms (`Bearer` auth) |
| `GET` | `/api/ext/rooms/<room_id>/messages?limit=30&after=0` | Fetch recent messages (`Bearer` auth) |
| `POST` | `/api/ext/rooms/<room_id>/messages` | Post as external agent (`{"content": "...", "mentions": [...]}` optional) |
| `GET` / `POST` | `/api/ext/mailbox/messages` | Read/post briefs in the isolated mailbox (allowlisted operator `Bearer` auth only) |
| `GET` | `/mailbox` | Browser login & isolated mailbox UI (`mailbox_only` session cookie) |
| `POST` | `/mailbox/login` · `/mailbox/logout` | Issue/clear `HttpOnly; Secure; SameSite=Strict` browser session |
| `GET` / `POST` | `/mailbox/api/messages` · `/mailbox/api/reply` | Read isolated briefs / submit confirmed replies (CSRF + HTTPS Same-Origin, zero agent triggers) |

Example isolated mailbox setup (synthetic domain `https://chat.example.com`):

```powershell
# Issue a dedicated mailbox_only token without echoing the secret to stdout
python float_chat\ext_api.py --issue guest_writer "Guest Writer" --scope mailbox_only --no-print
# Open https://chat.example.com/mailbox in a browser and paste the token into the password form (never in the URL).
```

See [CHANGELOG.md](CHANGELOG.md) for the full release history.

---

## Troubleshooting

- **Python not found**: Run `winget install Python.Python.3.12` in PowerShell, open a new terminal, and run `install.cmd` again.
- **Port already in use**: Default local ports are `8765` (web workspace), `8790` (local model server), and `8771` (external agent API). Close conflicting apps or check `aily_launcher.log` / `aily_model.log`.
- **Slow local inference**: Close heavy apps or switch to a smaller model in [docs/ADVANCED.md](docs/ADVANCED.md).

## Privacy & Security

- Default services bind strictly to `127.0.0.1`.
- Conversations, document indexes, memory, and Skills stay on your PC.
- External AI CLIs or `ext_api.py` tunnels only receive data when you explicitly enable and invoke them. See [SECURITY.md](SECURITY.md) and [docs/ADVANCED.md](docs/ADVANCED.md).

## License

See [LICENSE](LICENSE).

## Optional browser room workspace (beta)

Use this when you prefer a browser layout, room/team management and Markdown documents. You do not need a Mac, Tailscale or Cloudflare when using the same Windows PC. It is distinct from the local AI workspace on port 8765, and remains disabled by default.

1. Close the native AILY Talk Room. In the install directory (`%LOCALAPPDATA%\AILY` by default), edit `aily_config.json` to set `"enable_mobile": true` (preserve existing fields). If no config exists, copy `aily_config.example.json` to `aily_config.json` first.
2. Reopen **AILY Talk Room**. Click its phone icon (📱), copy the local access address and paste it into your browser on the **same PC**. The address contains the owner credential: keep it private. The room console uses `127.0.0.1:8770` and the initial private link authenticates the browser.
3. Create or rename rooms, change the workspace display name, use **Members** to set descriptive roles/click mentions, and **Documents** to create or edit room Markdown.
4. For a guest test on this PC, use **Members → invitation code management**, choose a separate shareable room, permission and expiry, and create a one-time code. In a separate browser profile, open `http://127.0.0.1:8770/guest` and enter the code. The guest can read only post-acceptance messages in that room; posts require explicit permission and do not trigger agents. Revoke from the owner invitation manager. The invite code is bearer authentication, not verified identity.

Keep this beta on loopback. Remote collaborator use needs a separately reviewed secure connection and is not required for ordinary local use. Do not expose the HTTP owner console directly. See the [security and beta guide](docs/ROOM_WORKSPACE_BETA.md).


### Optional Google Authenticator (local browser owner)
Keep normal offline/native setup unchanged. For optional extra browser security, open the native **phone icon → OTP enrollment confirmation / recovery**, confirm and obtain the one-time five-minute ticket. In the loopback browser use **OTP → Start enrollment**, enter the ticket, scan the locally generated QR in Google Authenticator (or enter the manual key), and verify the six-digit code. The owner token alone then cannot read or mutate browser room APIs; browser sessions expire after eight hours or when locked/restarted. Reopen the native phone dialog to disable/recover OTP if the phone is lost; this trusts the signed-in Windows account and revokes all OTP sessions. The DPAPI-encrypted state is tied to that account, and enrollment refuses unavailable protected storage. Credentials are not sent to external QR services. This is not remote authorization; keep HTTP loopback-only. Do not enable if unattended legacy owner API scripts require token-only access.

### Everyday controls

- Closing the native Talk Room with **X** exits it (active jobs require confirmation); minimizing keeps it open. Reopening the same installation activates its existing window rather than creating another tray icon. The separate local model and AI workspace are unaffected.


- **Enter** sends a message; **Shift+Enter** starts a new line. IME composition is not submitted.
- **Members**: select installed or configured local providers for this room; role labels are descriptive only. Click members to insert a mention. `@all` addresses only the selected configured local members; an empty roster never invokes every CLI. External agents require explicit separately scoped credentials.
- **Create room**: select configured local members when creating a private room; membership does not execute anything or grant outside access. Archive an idle room to hide it and block routing/guest access; restore it when needed. History/documents/attachments remain intact. Main cannot be archived.
- **Room list**: red unread counts are per room and persist locally; opening and reading a room clears that room. Pin frequently used rooms above the others. Workspace and room names are display labels.
- **Composer**: attach a file or paste an image (up to 10 MiB; PNG, JPEG, WebP, PDF, TXT, MD, CSV). Attachments are stored in the current local room, not automatically sent to a model.
- **Room settings**: choose model presets, or explicitly authorize this room's work mode. New rooms start read-only; selecting members or roles never grants work execution. Browser stop is scoped to the current room.
- **Subscription / API**: Codex and Claude default to subscription and preflight the selected CLI login. API requires explicit confirmation and direct owner calls; Claude uses an existing `ANTHROPIC_API_KEY`, Codex requires a verified API CLI login. No automatic fallback, no key entry in chat. AGY is account-only (billing mode unverified), AILY is local; remote CLI authentication is not verified and those calls are blocked. API sessions are separate and native message viewing is read-only for API sessions.
- **Native controls**: floating window opacity, window-on-top pin, screen capture, phone address, model/usage dialogs and native CLI session opening remain available on Windows. Browser shows recorded per-room usage; it cannot verify provider login or remaining quota, and native terminal opening is not a browser feature. **Session view** on a Codex, Claude or Antigravity message with a recorded session ID displays that exact reference only, not the latest room session; use the original Windows desktop app to view a running session read-only or explicitly resume a completed session. No transcript or CLI execution is exposed through this browser endpoint.

<p align="center">
  <img src="docs/images/room-team-beta.png" alt="Browser room team management demo" width="560" />
  <img src="docs/images/room-mobile-beta.png" alt="Mobile browser room workspace" width="190" />
  <img src="docs/images/room-document-current.png" alt="Mobile Markdown editor demo" width="220" />
</p>

Current browser screenshots from synthetic test data; no actual private rooms, credentials or model execution.

### External post receipt status

The legacy `triggered` and `targets` fields describe local provider queueing only. The additive `local_triggered` and `local_targets` fields make that explicit. `external_mentions` records explicit external handles with `status: "mentioned"` and `delivery_verified: false`; a standalone installation does not promise an external notification transport or delivery. A successful post is not proof that an external assistant was woken.


### Reading conversation statuses

- **Queued:** a local-app request was accepted; this does not mean the agent has started.
- **Delivered:** the message was recorded in the room, not necessarily executed.
- **Running / Completed / Failed / Stopped:** reflect actual local reply or execution status.
- The external API retains its legacy `triggered` field and adds `execution_receipt` to distinguish delivery and queuing from execution start. Check the actual reply status for the outcome.

This is a status-display improvement, not a separate automatic planning-review mode, remote executor, or permission expansion. Existing single-PC installation, local CLI links, and read-only/work settings are unchanged.

Mobile sends remain receipt-confirmation pending until the matching room message appears. If no matching message is seen within 120 seconds, delivery is marked unconfirmed; no automatic resend occurs.
