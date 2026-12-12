# Security notes — read before running

1. Keep all API keys, pairing secrets, agent tokens, `.env` files, databases and backups out of shared ZIPs and source control. If a real key was ever shared, revoke it and create a new one.
2. Never place Gemini API keys or backend secrets in frontend source or `VITE_*` variables. Keep secrets only in backend environment configuration.
3. The FastAPI backend contains local bootstrap/session authentication foundations: signed session tokens, permission scopes, CSRF protections, pairing-secret checks for elevated scopes, and security audit records. This is not a full multi-user identity service or a production remote-access gateway.
4. Keep the backend bound to `127.0.0.1` for local use. Do not port-forward it or expose it to a public network. CORS is not authentication.
5. The Windows desktop agent is loopback-only and read-only. It is not a remote desktop service. The browser agent is a constrained standalone prototype.
6. Mobile pairing, internet remote access, live screen streaming, mouse/keyboard injection and general PC automation are not implemented in this release.
7. Before public deployment, complete a threat model and independent review of authentication, authorization, secure pairing, TLS, rate limiting, replay protection, audit logging, secret management, CSRF/origin policy, session revocation and emergency disconnect.
8. Never add arbitrary shell execution or allow voice alone to authorize destructive or sensitive actions.
