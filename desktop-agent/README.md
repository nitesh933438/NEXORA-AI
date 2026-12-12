# NEXORA Windows Desktop Agent (Phase 4.2)

This is a **secure, loopback-only, read-only Windows Local Agent Bridge**, not an unrestricted remote-control service.

## Security Guarantees

- **Loopback-Only Binding (`127.0.0.1`):** Refuses to bind to `0.0.0.0`, wildcards, or LAN IP addresses.
- **High-Entropy Token Auth (`NEXORA_AGENT_TOKEN`):** Requires a cryptographically secure token (>= 16 characters) validated via constant-time `hmac.compare_digest`. Never exposed to the browser.
- **Browser Isolation:** Direct browser cross-origin requests (`Origin` / `Sec-Fetch-Site`) and non-loopback `Host` headers are rejected (`403`). Traffic flows strictly `Browser -> NEXORA Backend -> 127.0.0.1:8765`.
- **Replay, Rate & Payload Limits:** Enforces `X-Nexora-Nonce` + `X-Nexora-Timestamp` replay windows, rate limiting (`429`), and `MAX_BRIDGE_REQUEST_BYTES = 8192` (`413`).
- **Read-Only Allowlist Only:** Only `system_info`, `list_processes`, `list_installed_applications`, and `agent_status` are permitted.
- **Sensitive Data Redaction:** Strips Windows/Unix home user paths (`C:\Users\<user>`, `/home/<user>`), API keys, Bearer tokens, passwords, and omits `cmdline`, `environ`, `username`, `cwd`, and `exe_path` from process listings.
- **Zero Destructive Control:** No arbitrary shell execution, PowerShell, `cmd.exe`, keystroke injection, process killing, registry editing, or file modification/deletion.

---

## Setup & Running the Bridge (Windows PowerShell)

```powershell
cd "C:\Project Folder\NEXORA-AI\desktop-agent"
py -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r requirements.txt

# 1. Generate a high-entropy 256-bit bridge token
$token = py agent.py --generate-token
$env:NEXORA_AGENT_TOKEN = $token

# Set the same NEXORA_AGENT_TOKEN in backend\.env (never commit it to git!)
# 2. Start the loopback-only HTTP bridge on 127.0.0.1:8765
py agent.py --serve
```

## CLI Dry-Run & Read-Only Inspection

```powershell
# Safe dry-run (default)
py agent.py system_info

# Explicit read-only CLI inspection
py agent.py system_info --execute
py agent.py list_processes --execute
py agent.py list_installed_applications --execute
py agent.py agent_status --execute
```

## Human Approval & Immediate Disconnect

Once the bridge is running locally:
1. Open NEXORA AI -> **My Devices** (or click the **Agent Status** pill in the topbar).
2. Click **Connect / Retry Bridge** to verify the live loopback heartbeat.
3. Explicitly grant **Human Approval** for read-only Windows tools before Gemini can inspect Windows specs, running processes, or installed apps.
4. Click **Disconnect Agent** at any time to immediately revoke all approvals and block local tool execution.
