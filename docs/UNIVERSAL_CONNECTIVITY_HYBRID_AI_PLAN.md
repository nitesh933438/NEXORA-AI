# NEXORA Universal Connectivity + Hybrid Offline AI Implementation Plan

Status: **Phase 0 architecture baseline**  
Branch: `feat/universal-connectivity-hybrid-ai`  
Scope: preserve existing FastAPI, Electron, Android pairing, TLS pinning, permission scopes, audit logging, and Emergency Stop behavior.

## Product contract

NEXORA should automatically choose the safest available path:

1. **Same LAN / mobile hotspot:** existing HTTPS backend + mDNS/manual endpoint discovery.
2. **Different networks:** private overlay VPN (initial reference implementation: Tailscale/WireGuard) using the VPN-provided device address or DNS name. No router port forwarding and no public exposure of the Windows Agent Bridge.
3. **Cloud relay (later, optional):** authenticated outbound connections from devices to a separately deployed relay. The relay must not provide direct access to port 8765 and must preserve device identity, scoped authorization, replay protection, audit events, and Emergency Stop.
4. **Bluetooth / Wi-Fi Direct (later, optional):** only for supported nearby-device scenarios; not a substitute for internet-wide connectivity.

Offline behavior:
- Keep local Windows backend and local model usable without WAN access.
- Use Gemini when internet and a valid API key are available.
- Fall back to a locally hosted model when Gemini is unavailable, with an explicit provider/model status.
- Queue only safe, idempotent, non-sensitive mobile operations. Never queue destructive, remote-input, approval, or other sensitive actions for later automatic execution.
- A phone separated from the PC with no network path cannot control that PC. A PC that is sleeping, shut down, or disconnected is unreachable.

## Source audit baseline

- FastAPI + SQLite backend and existing Gemini provider abstraction are present.
- Android `ApiClient` already enforces HTTPS for non-emulator remote endpoints and supports certificate fingerprints scoped to exact origins.
- Challenge-based mobile pairing and scoped device credentials exist.
- Backend mDNS advertiser exists, but local runtime must verify the optional `zeroconf` dependency can actually load under Windows application-control policy.
- The existing local Windows Agent Bridge is loopback-only on port 8765. This boundary must remain unchanged.
- The repository roadmap explicitly says there is no production public remote gateway and no established local LLM runtime. Do not label those features complete before implementation and tests.

## Phased implementation

### Phase 0 — Baseline and compatibility (this document)
- Work on this feature branch, not `main`.
- Compare the user's working directory against the branch before applying source changes.
- Capture current Python, frontend, Electron, and Android test/build baselines.
- Inventory all existing endpoint, pairing, TLS, session, and provider contracts.

### Phase 1 — Hybrid AI provider
- Add an Ollama-compatible local provider behind the existing provider abstraction.
- Keep Gemini as the online provider; add explicit provider selection and a health/status response.
- Add bounded connection/read timeouts, model allowlisting, cancellation, streaming, safe error redaction, and deterministic fallback rules.
- Do not send local conversation data to cloud providers unless the configured policy allows it.
- First acceptance target: plain text chat works with Ollama while WAN is disconnected; Gemini works when configured and reachable.
- Later work: tool-call compatibility, attachments, model download UX, resource limits, and optional on-device Android inference.

### Phase 2 — Network-aware endpoint and discovery
- Add a typed connection profile: LAN, VPN, relay, manual; persist only non-secret endpoint metadata.
- Discovery order: mDNS on LAN, trusted VPN endpoint / QR, then configured relay. Manual HTTPS URL remains available.
- Do not treat discovery as trust. Every endpoint must complete TLS validation and pairing.
- Keep certificate pins per exact origin. Show the endpoint and fingerprint to the user before enrolling a self-signed certificate.
- Add network-change detection, bounded retries, backoff, and clear offline/connecting/connected states.
- Never broaden Android cleartext exceptions to arbitrary LAN/VPN hosts.

### Phase 3 — Private remote connectivity
- Document and validate a Tailscale/WireGuard deployment path first.
- Prefer tailnet DNS names with valid HTTPS certificates, or a carefully managed per-origin pin for a private endpoint.
- Ensure the backend binds only to the intended interface / approved VPN path; verify host firewall rules.
- Keep port 8765 loopback-only. Only the backend may communicate with the agent.
- Pair each Android device through the existing challenge flow after the VPN path is established.
- Test network switching between hotspot, home Wi-Fi, mobile data and VPN without silently changing trust.

### Phase 4 — Offline queue and recovery
- Add an encrypted, bounded Android queue for explicitly safe idempotent requests.
- Include unique idempotency keys, expiry, ordering, retry budget and conflict handling.
- Never auto-replay sensitive operations or old approvals; require fresh user confirmation after reconnect.
- Make queue contents and sync state visible and allow the user to cancel pending work.

### Phase 5 — Optional cloud relay
- Separate deployable gateway/relay service with TLS, authentication, rate limits, device binding, short-lived credentials, replay protection, observability and abuse controls.
- Devices establish outbound authenticated connections; do not expose the Windows agent or raw backend port to the public internet.
- Define relay retention, privacy, cost, regional availability, failure modes and incident response before deployment.
- Treat relay deployment and production security review as separate release gates.

### Phase 6 — Nearby direct transports
- Evaluate Android Bluetooth LE / Wi-Fi Direct support, foreground-service restrictions, discovery, throughput, power and security.
- Only implement after a threat model and physical-device feasibility tests. No claim of universal Bluetooth support.

## Required tests and release gates

- Existing unit tests remain green before and after each phase.
- Provider tests: missing key, local model unavailable, Gemini unavailable, streaming cancellation, timeout, malformed response, fallback, no secret leakage.
- Connectivity tests: same LAN, different networks via VPN, network handoff, DNS change, expired/mismatched certificate, revoked paired device, replayed challenge, lost relay.
- Offline tests: no WAN with local model; no network at all; safe queue replay; sensitive action never queued/replayed; duplicate idempotency key.
- Android physical tests across hotspot, Wi-Fi and mobile data; Windows sleep/resume and firewall tests.
- Emergency Stop and permission-gated actions must be tested in every transport mode.
- No public release until independent security review, current-HEAD CI, signing, and physical-device acceptance are complete.

## Non-goals / safety boundaries

- No unrestricted PC control or arbitrary shell execution.
- No public port-forwarding instructions for the local backend or agent.
- No silent certificate acceptance or trust-on-first-use without user-visible fingerprint confirmation.
- No claim that remote control works when there is no communication path or the host PC is offline.
- No automatic execution of stale queued sensitive actions.
