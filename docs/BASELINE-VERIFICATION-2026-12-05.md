# NEXORA AI — Baseline Verification Update (2026-12-05)

## Scope

This update makes the public-URL validation unit test deterministic. It does not weaken the production SSRF check or change runtime URL validation behavior.

## Change made

- `tests/test_p6_live_search_and_reader.py`: the public URL allow-case now mocks DNS resolution to a known public IPv4 address.
- The production `is_safe_external_url()` implementation remains unchanged and continues to fail closed when DNS resolution yields no addresses.

## Verification

- Python test suite: **152 passed**.
- Backend/agent Python compilation: pending separate runtime/platform validation; compilation alone does not certify operation.
- Frontend production build: **not verified**. `npm install` could not reach `registry.npmjs.org` (`EAI_AGAIN`), so dependencies could not be installed in this environment.
- Live Gemini, browser microphone, physical-device, Windows installer and remote-access tests: not performed.

## Important interpretation

The deterministic unit test proves the URL validator accepts a syntactically valid public hostname when DNS resolves to a public IP, and the separate SSRF tests continue to verify blocked local/private destinations. It does not prove that external DNS or internet access works in this environment.
