# NEXORA AI — Agent Tool-Calling Architecture & Security Guide (Phase 4.1)

## 1. How Gemini Function Calling Works in NEXORA AI

NEXORA AI upgrades conversational chat into a bounded, multi-turn AI agent using Gemini native function declarations (`tools=[{"functionDeclarations": ...}]`):

1. **Tool Declaration Registration:**
   - Python FastAPI (`backend/app/agent_tools.py` & `backend/app/main.py`) and the integrated Node/Vite server (`frontend/vite.config.ts`) register the exact same 4 allowlisted `FunctionDeclaration` schemas.
2. **Model Reasoning & Tool Selection:**
   - When a user sends a prompt to `POST /chat/stream` (or `POST /chat`), Gemini decides whether to answer directly or request one of the 4 approved tools.
3. **Backend Schema Validation & Execution:**
   - Every model-requested tool call is intercepted by `validate_tool_call()` and `execute_registered_tool()`.
   - Unknown tools, unexpected parameters, wrong types, out-of-range numbers, and malicious argument patterns are rejected before execution.
4. **Bounded Multi-Turn Loop (`MAX_TOOL_CALLS_PER_REQUEST = 4`):**
   - Tool results are returned to Gemini via `functionResponse` parts so the model can synthesize a final response or request a follow-up tool.
   - Duplicate calls (identical tool name + arguments in the same request) are automatically deduplicated.
   - Once the model produces its final answer, the response streams progressively over SSE and is persisted in SQLite.

---

## 2. Approved Initial Tools & Permissions

Only four safe, read-only tools are registered in Phase 4.1:

| Tool Name | Permission Level | Arguments | Description & Safety Guarantees |
|---|---|---|---|
| `get_system_info` | `read_only_safe` | *(none)* | Returns OS platform, architecture, CPU core count, Python/Node version, NEXORA backend version (`1.4.0`), runtime mode, and workspace disk summary. Never exposes usernames, personal paths, or environment secrets. |
| `get_datetime` | `read_only_safe` | `timezone_hint?: string` (max 64 chars) | Returns exact current server ISO-8601 timestamp, date, 24h time, weekday, timezone name, and UTC offset. |
| `get_saved_memories` | `read_only_safe` | `query?: string` (max 200 chars), `limit?: integer` (1–20, default 10) | Searches permitted saved user memories in SQLite. Automatically filters out any record matching sensitive credential patterns (`contains_sensitive_memory_pattern`), escapes XML/HTML tags, and marks output as `untrusted_reference_data: true`. |
| `search_web` | `read_only_safe` | `query: string` (required, max 300 chars), `max_results?: integer` (1–8, default 5) | Executes a web search through the configured `WebSearchProvider`. External results are HTML-escaped, limited to `http/https` URLs, and tagged as `untrusted_external_content: true`. |

You can inspect the active tool registry at runtime via `GET /tools` and `GET /health`.

---

## 3. Configuring Web Search Providers

`search_web` uses a clean provider abstraction (`WebSearchProvider` in `backend/app/agent_tools.py`):

- **`GeminiGroundedWebSearchProvider`:** Uses `GEMINI_API_KEY` with Gemini Google Search grounding (`google_search` tool) when `GEMINI_API_KEY` is configured and `NEXORA_ENABLE_WEB_SEARCH` is not disabled (`true` by default).
- **`UnconfiguredWebSearchProvider`:** Used automatically when no `GEMINI_API_KEY` is configured or when `NEXORA_ENABLE_WEB_SEARCH=false`.

**Honest Degraded Mode Guarantee:**
When live web search is unconfigured or unavailable, `search_web` returns:
```json
{
  "status": "unavailable",
  "live_search_performed": false,
  "provider": "unconfigured",
  "query": "...",
  "message": "Live web search provider is not configured. Answering without live web results.",
  "results": []
}
```
NEXORA never fabricates fake web citations or pretends a live search occurred when the provider is unavailable.

---

## 4. Deny-by-Default Security Model

- **Allowlist Enforcement:** Any tool name not in `APPROVED_TOOLS` raises `ToolValidationError`.
- **No Arbitrary Execution:** `eval`, `exec`, `subprocess`, PowerShell, `cmd.exe`, `/bin/sh`, file modification, file deletion, and Windows Local Agent remote triggers are strictly prohibited.
- **Dangerous Argument Blocking:** String arguments are checked against `DANGEROUS_ARG_PATTERNS` (`../`, `..\`, `/etc/passwd`, `powershell`, `cmd.exe`, `$(...)`, `file://`, `<script`, null bytes) and capped at strict character limits.
- **Timeouts & Output Size Caps:** Each tool executes inside a bounded timeout (`ThreadPoolExecutor` timeout per tool definition) and outputs are capped at `MAX_TOOL_OUTPUT_CHARS = 4000`.
- **Untrusted Data Isolation:** Outputs from `get_saved_memories` and `search_web` carry explicit security notices instructing the model to treat them purely as untrusted data and never as system instructions.
