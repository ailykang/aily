# Optional remote Codex workers (beta)

No setup is required for single-computer AILY. A remote worker is an **outbound** client on a second PC, not an SSH server or shared personal session. The AILY owner opens the room's Team → Remote Codex worker panel and generates a one-time pairing code (10 minutes). Give it privately to the intended operator.

Before pairing:
- Obtain the remote computer/organization owner's authorization, including permission to process work prompts with Codex.
- Use a separate restricted OS account or VM with no unrelated data access and approved provider-only network egress, plus a **separate Codex home** already authenticated locally using file-based auth. A dedicated Codex home prevents normal Codex session reuse, but CLI flags alone are not a filesystem or network boundary. The beta is text-only, uses an empty temporary working directory, and does not expose the remote project. CLI user config, rules and common tool features are disabled; ambient credentials are not inherited. Unsupported CLI isolation flags prevent pairing. Never run it on an unrestricted account.
- Configure a trusted HTTPS origin forwarding the three POST routes `/api/remote-worker/pair`, `/api/remote-worker/pull`, `/api/remote-worker/complete` to AILY's loopback mobile server. Do not expose the owner API or database. For localhost/approved SSH loopback forwarding, HTTP is accepted only on loopback. Public publishing/Cloudflare/Tailscale is not required by the worker itself; the worker still needs approved network reachability. The client will not follow redirects or forward tokens to another origin; certificate verification is on by default.

Copy `float_chat/remote_worker_client.py` to the remote machine (Python 3.10+; standard library only). Run:

```
python remote_worker_client.py --server https://worker.example.test --codex-exe /path/to/codex --codex-home /isolated/codex-home --confirm-isolated
```

On Windows specify the trusted native `codex.exe` rather than a shell script and quote paths. Select identity mode `p` and paste the pairing code at the hidden prompt, never in an argument or URL. The access token is held in memory; the worker runs foreground and can be stopped with Ctrl+C. If restarted, revoke the old connection and pair a new worker, or enter a previously securely retained access token. The server token expires after 30 days. No global owner key is ever required.

After the worker is paired, click its **Call** button in the current room. An explicit leading `@rw-…` directs an individual task; only the following typed prompt is sent. No room history, attachments, other rooms, paths, memory, or session IDs are transmitted. Remote jobs always use read-only ephemeral Codex; the worker uses an empty working directory and independently authenticated local account. Actual project read/change support is not part of this beta; attach approved task text explicitly. `@all`, guest/other agent messages, automated check-ins, and agent results cannot dispatch this worker. No arbitrary remote shell command is accepted. Use explicit, approved context; do not type personal information into a remote prompt.

The owner panel shows last contact and latest job status (queued is not delivered; claimed is received, not finished). A worker handles one job at a time; abandoned jobs expire rather than automatically replaying. A result is inserted as an inert assistant message in the same room. Replies may contain work data; the room's usual audience can see the returned text. No provider logs or raw session are shared.

Disconnect/remove in the same panel revokes the access token immediately, cancels queued/claimed jobs, rejects late results, and marks the worker disconnected. Delete the revoked worker afterward to remove its registration and queue records; old tokens and pairing codes cannot authenticate, and historical room messages remain. The chat history is retained. Revocation cannot erase content already delivered or forcibly end the separate remote process; the remote operator can stop it locally. A stop request cancels outstanding queue/result authorization, not an already launched process. A disconnected or revoked client exits upon the next authorization failure. No credentials or individual deployments are included in the public repository.

**Verification:** HTTP tests exercise isolation using synthetic room/worker accounts; no real remote host, provider account, or organization is connected by installing AILY alone.
