# NEXORA AI — Phase 43 API Security, Authentication & Rate-Limit Audit

**Status:** Source fixes and regression tests committed; CI verification pending.  
**Branch:** `main`  
**Scope:** Session authentication foundations, permission enforcement, CSRF/origin policy, CORS allowlist construction, trusted-proxy IP resolution, and API rate-limit enforcement.

## Executive summary

The existing security layer includes signed session tokens, persisted token hashes and revocation, scoped permissions, cookie CSRF checks, origin checks on mutating routes, a tamper-evident audit trail, trusted-proxy-aware client IP resolution, and SQLite-backed sliding-window throttling.

Two concrete policy gaps were fixed:

| ID | Severity | Finding | Resolution |
|---|---|---|---|
| SEC43-01 | Medium | The CORS allowlist always appended two historical remote Cloud Run development/pre-release origins, even when an operator configured a different explicit allowlist. | Removed the stale remote origins. Remote origins now need to be explicitly configured through `ALLOWED_ORIGINS` or `APP_URL`. Localhost defaults remain for the local-first desktop/development workflow. |
| SEC43-02 | High | `NEXORA_RATE_LIMIT_ENABLED=false` disabled API throttling even when `NEXORA_ENV=production`. | Production now always keeps rate limiting enabled. The opt-out remains available only outside production. |

## Existing safeguards confirmed

- Session tokens are signed with HMAC-SHA256, persisted by token ID and token hash, expire, and can be individually or globally revoked.
- Cookie-authenticated mutating requests require the CSRF header; mutating requests with a supplied Origin are checked against the allowlist.
- Permission dependencies enforce scoped access to protected routes.
- Rate limiting uses SQLite transactions for same-host multi-worker consistency and a bounded in-memory fallback or fail-closed mode on storage errors.
- Forwarded client-IP headers are trusted only when the direct peer is within configured trusted proxy networks.
- Rate-limit identifiers are hashed before persistence; credentials and raw tokens are not written into rate-limit bucket keys.
- Chat and research endpoints, bootstrap/revoke, sensitive operations, file upload, and mobile disconnect have route-level throttling policies.

## Regression coverage added

New file: `tests/test_phase43_security_policy.py`

- Explicit configured remote origin is accepted, while stale hardcoded Cloud Run origins and an unconfigured attacker origin are rejected.
- Production rate limiting remains enabled even if the disable environment flag is set to false.
- Development can still explicitly disable rate limiting for controlled local test workflows.

## Files changed

- `backend/app/security/config.py`
- `backend/app/security/rate_limit.py`
- `tests/test_phase43_security_policy.py`

## Commits

- `d67da2cb0c0f6292328e39822961c227343ce1a5` — remove stale hardcoded remote CORS origins.
- `df42629a9fef8bbb183aa0be3d6b8b5976c68358` — enforce API rate limiting in production.
- `3fc64acd26849ff4f4b424530fb6368665cbc0f8` — add Phase 43 security-policy regression tests.

## Verification and release boundary

- Regression tests are committed but current-HEAD CI has not yet been confirmed.
- Phase 41 Windows and Android CI runs completed successfully (run numbers 74); this does not validate Phase 42 or Phase 43 commits.
- No physical-device testing, installation, production signing, final release build, or live deployment was performed.
- This audit is not an independent penetration test and does not certify the product for public internet exposure.
