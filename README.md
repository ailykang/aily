# AILY

> **A free local LLM on your Windows PC that triages first, then orchestrates Claude Code, Codex CLI, Antigravity CLI, and external AI agents in one shared talk room.**

**English** | [한국어](README.ko.md)

![Windows](https://img.shields.io/badge/Windows-10%20%2F%2011%20x64-0078D6?logo=windows&logoColor=white)
![Python](https://img.shields.io/badge/Python-3.12%2B-3776AB?logo=python&logoColor=white)
![Local-First](https://img.shields.io/badge/Local--First-SQLite%20%2B%20llama.cpp-10B981)
![Zero Relay](https://img.shields.io/badge/External%20Agent%20API-Native%20HTTPS-111111)

<p align="center">
  <img src="docs/images/demo.gif" alt="AILY floating talk room demo: local LLM triages, delegates to Codex and Claude, and saves a reusable Skill" width="520" />
  <br />
  <sub><em>14-second walkthrough rendered directly from the real PySide6 <code>float_chat</code> UI (sanitized <code>demo-shop</code> sample): local triage ($0) → Codex fix → Claude cross-review → Unverified Skill saved.</em></sub>
</p>

**AILY** is a **local-first multi-AI orchestrator for Windows** built to save paid AI quota without giving up power.
Your free on-device model (`llama.cpp`) handles everyday questions and local document search first. When deeper coding, analysis, or review is needed, AILY delegates narrowly scoped tasks in its floating talk room (`float_chat`) to **Codex CLI, Claude Code, and Antigravity CLI** with live streaming—and saves completed results as reusable **unverified Skills** so you don't pay twice for the same work.

It also ships with a **native inbound External Agent API (`float_chat/ext_api.py`)** so external cloud agents or custom bots can join your local group chat directly over HTTPS (`cloudflared`)—with **zero third-party relay services**.

## Architecture

```mermaid
flowchart LR
  User["User (Windows PC / Mobile)"] --> Web["AILY Web Workspace (127.0.0.1:8765)"]
  User --> Chat["AILY Talk Room (float_chat · SQLite)"]
  User -. "Tailscale Private Mesh" .-> Mobile["Mobile Console (mobile_server.py)"]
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
- **Explicit Approval Boundary**: Irreversible actions (deletions, deployments, external sends) are never auto-delegated without user confirmation.

![Talk room illustration: local AI delegates tasks to Codex and Claude and summarizes results](docs/images/talkroom.png)

*Illustrative mockup screen showing multi-AI hand-offs in `float_chat`.*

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
4. `[5/5]` creates Desktop / Start Menu shortcuts (**AILY**, **AILY 톡방**) and opens the browser workspace. Once the local model server shows ready, start chatting.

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

- **Mobile Control (`📱`)**: Monitor live output, send messages, or stop runs from your phone over a private Tailscale network (`float_chat/mobile_server.py`).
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

## Room workspace beta

The optional mobile web console now includes room creation, naming, team roles, Markdown documents, and scoped guest invitations. See [beta guide and security notes](docs/ROOM_WORKSPACE_BETA.md). Existing Windows desktop and local memory behavior is unchanged.

<p align="center">
  <img src="docs/images/room-team-beta.png" alt="Owner room role management (synthetic test data)" width="630" />
  <img src="docs/images/room-mobile-beta.png" alt="Mobile room document card and mention draft (synthetic test data)" width="220" />
</p>

Actual browser screenshots with synthetic sample data. No private rooms or credentials.
