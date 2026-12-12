# NEXORA AI — Tests

### Run all Python backend tests (standard library, zero external test dependencies required):
```bash
python3 -m unittest discover -v -s tests -p "test_*.py"
```

### Run frontend streaming & conversation state utility tests:
```bash
bun run tests/test_frontend_streaming_utils.ts
```

### Run with pytest (optional):
```powershell
.\backend\.venv\Scripts\Activate.ps1
pip install -r backend/requirements-dev.txt
python -m pytest -v tests
```

### Test coverage in this release:
- `test_p0_security_and_reliability.py` (15 tests):
  - Memory prompt-injection containment & XML escaping
  - Delimiter-breaking payload neutralization
  - Sensitive credential / secret memory exclusion
  - Explicit memory extraction (English, Hindi, Hinglish)
  - Prevention of false-positive memory saves from conversational questions
  - SQLite WAL mode journal initialization
  - Foreign key referential integrity enforcement
  - Database multithreaded concurrency & busy-timeout handling
  - Existing database data preservation across server re-starts
  - Environment templates and port 3000 CORS configuration
- `test_p1_streaming_and_conversations.py` (12 tests):
  - SSE wire format (`event:` + `data:` JSON frames)
  - Progressive token output events (`chunk`) and final completion (`done`)
  - Client cancellation mid-stream with partial response persistence and generator cleanup
  - Empty response detection (`502`) without saving blank assistant messages
  - Gemini rate-limit / quota error (`429 RESOURCE_EXHAUSTED`) handling and API key masking
  - Timeout (`504`) and generic upstream (`502`) error classification
  - Conversation creation, listing with `message_count` and `last_message`, and switching
  - Search across conversation titles and message contents
  - Conversation renaming with empty/sensitive title rejection
  - Conversation deletion with cascade verification
  - Persistence across new database connections and `init_db` re-runs
  - Safe title generation (truncation and secret redaction)
- `test_p4_agent_tools_and_orchestration.py` (17 tests):
  - Allowlist verification (only `get_system_info`, `get_datetime`, `get_saved_memories`, `search_web`)
  - Unknown tool rejection (`run_shell`, `execute_powershell`, `delete_file`, etc.)
  - Missing required arguments and invalid argument type/range rejection
  - Malicious tool argument blocking (`../`, `cmd.exe`, `powershell`, `$(...)`, `<script>`, overlong inputs)
  - `get_system_info` safe field verification (no personal paths or environment secrets)
  - `get_datetime` server timestamp and timezone accuracy
  - `get_saved_memories` sensitive credential exclusion, XML escaping, and untrusted tagging
  - `search_web` honest unavailable fallback when unconfigured (never fakes results)
  - `search_web` prompt-injection sanitization and unsafe URL filtering
  - Tool timeout enforcement (`ToolExecutionTimeoutError`) and output size capping (`MAX_TOOL_OUTPUT_CHARS`)
  - Normal conversational response with no tool calls
  - Single tool call followed by final answer and SQLite persistence
  - Multiple sequential tool calls across turns (`get_system_info` -> `get_saved_memories` -> final answer)
  - Tool failure recovery (failed tool reported to model, model explains gracefully)
  - Maximum tool-call limit (`MAX_TOOL_CALLS_PER_REQUEST`) infinite loop prevention
  - Duplicate tool-call prevention within the same request
  - Client cancellation during tool execution
- `test_frontend_streaming_utils.ts` (5 test suites):
  - Streaming SSE buffer parsing across arbitrary chunk boundaries
  - Malformed JSON event frame resilience
  - Conversation list search filtering
  - Streaming and completed Markdown fenced code block splitting
  - Phase 4.1 Agent SSE event parsing (`agent_status`, `tool_requested`, `tool_started`, `tool_completed`, `tool_failed`) and tool activity badge state transitions
- `test_desktop_agent.py` (2 assertions):
  - Read-only allowlist execution & dry-run enforcement
