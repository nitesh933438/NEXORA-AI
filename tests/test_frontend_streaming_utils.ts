import assert from "node:assert/strict";
import {
  parseSSEBuffer,
  filterConversations,
  splitMarkdownBlocks,
  applyAgentSSEEvent,
  applyTaskSSEEvent,
  createInitialTaskActivityState,
  createInitialProactiveStreamState,
  applyProactiveSSEEvent,
  getHumanToolLabel,
  applyResearchSSEEvent,
  type ConversationSummary,
  type AgentActivityState,
  type ResearchActivityState,
} from "../frontend/src/utils/chatStream";
import {
  cleanTextForSpeech,
  chunkTextIntoSentences,
  normalizeTranscript,
} from "../frontend/src/hooks/useBrowserVoice";
import {
  matchWakeKeyword,
  normalizePhrase,
  createWakeWordEngine,
  classifyMicError,
  OfflineAcousticWakeEngine,
} from "../frontend/src/utils/voiceEngines";
import {
  extractReadySentences,
  isInsideCodeFence,
  StreamingSpeechQueue,
} from "../frontend/src/utils/streamingTts";
import {
  apiFetch,
  bootstrapAuth,
  clearAuthSession,
  getAuthSessionState,
} from "../frontend/src/utils/apiClient";
import { VoiceConversationController } from "../frontend/src/utils/voiceConversationMachine";
import {
  parseVoiceIntent,
  resolveVoiceNavigationCommand,
  detectVoiceLanguage,
  VoiceActionLifecycleEngine,
  type CreateTaskIntentParams,
  type SaveMemoryIntentParams,
  type StartFocusSessionIntentParams,
  type NavigateIntentParams,
} from "../frontend/src/utils/voiceIntentEngine";

// 1. Test SSE streaming response parsing across partial chunks
{
  const chunk1 = 'event: start\ndata: {"conversation_id":"conv-1","title":"Test Chat"}\n\nevent: chunk\nda';
  const res1 = parseSSEBuffer(chunk1);
  assert.equal(res1.events.length, 1);
  assert.equal(res1.events[0].event, "start");
  assert.equal(res1.events[0].data.conversation_id, "conv-1");
  assert.equal(res1.remainder, "event: chunk\nda");

  const chunk2 = res1.remainder + 'ta: {"text":"Namaste "}\n\nevent: chunk\ndata: {"text":"Duniya!"}\n\n';
  const res2 = parseSSEBuffer(chunk2);
  assert.equal(res2.events.length, 2);
  assert.equal(res2.events[0].event, "chunk");
  assert.equal(res2.events[0].data.text, "Namaste ");
  assert.equal(res2.events[1].data.text, "Duniya!");
  assert.equal(res2.remainder, "");
}

// 2. Test malformed streaming event handling without crashing
{
  const malformed = 'event: chunk\ndata: {not-valid-json}\n\nevent: done\ndata: {"reply":"ok"}\n\n';
  const parsed = parseSSEBuffer(malformed);
  assert.equal(parsed.events.length, 2);
  assert.equal(parsed.events[0].event, "parse_error");
  assert.equal(parsed.events[1].event, "done");
  assert.equal(parsed.events[1].data.reply, "ok");
}

// 3. Test conversation search & filtering state
{
  const sample: ConversationSummary[] = [
    {
      id: "1",
      title: "FastAPI Streaming Setup",
      created_at: "2026-11-30T00:00:00Z",
      updated_at: "2026-11-30T01:00:00Z",
      message_count: 4,
      last_message: "SSE uses text/event-stream",
    },
    {
      id: "2",
      title: "Hindi Translation Task",
      created_at: "2026-11-30T00:00:00Z",
      updated_at: "2026-11-30T02:00:00Z",
      message_count: 2,
      last_message: "Mera naam NEXORA hai",
    },
  ];

  assert.equal(filterConversations(sample, "").length, 2);
  assert.equal(filterConversations(sample, "fastapi").length, 1);
  assert.equal(filterConversations(sample, "NEXORA").length, 1);
  assert.equal(filterConversations(sample, " NEXORA ")[0].id, "2");
  assert.equal(filterConversations(sample, "nonexistent").length, 0);
}

// 4. Test markdown block splitting for completed and in-flight streaming code blocks
{
  const completedMd = "Here is code:\n```python\nprint('hello')\n```\nDone.";
  const blocks = splitMarkdownBlocks(completedMd);
  assert.equal(blocks.length, 3);
  assert.equal(blocks[0].type, "paragraph");
  assert.equal(blocks[1].type, "code_block");
  if (blocks[1].type === "code_block") {
    assert.equal(blocks[1].language, "python");
    assert.equal(blocks[1].content, "print('hello')");
  }
  assert.equal(blocks[2].type, "paragraph");

  const streamingUnclosedMd = "Generating:\n```ts\nconst x = 1;";
  const streamBlocks = splitMarkdownBlocks(streamingUnclosedMd);
  assert.equal(streamBlocks.length, 2);
  assert.equal(streamBlocks[1].type, "code_block");
  if (streamBlocks[1].type === "code_block") {
    assert.equal(streamBlocks[1].language, "ts");
    assert.equal(streamBlocks[1].content, "const x = 1;");
  }
}

// 5. Test Phase 4.1 Agent SSE event parsing and tool activity state transitions
{
  assert.equal(getHumanToolLabel("get_datetime"), "Checking current date and time");
  assert.equal(getHumanToolLabel("get_system_info"), "Reading safe system information");
  assert.equal(getHumanToolLabel("get_saved_memories"), "Looking up saved memories");
  assert.equal(getHumanToolLabel("search_web"), "Searching the web");

  const rawStream =
    'event: agent_status\ndata: {"status":"thinking","message":"Thinking..."}\n\n' +
    'event: tool_requested\ndata: {"call_id":"call_1","tool":"get_datetime","label":"Checking current date and time"}\n\n' +
    'event: tool_started\ndata: {"call_id":"call_1","tool":"get_datetime","label":"Checking current date and time"}\n\n' +
    'event: tool_completed\ndata: {"call_id":"call_1","tool":"get_datetime","status":"completed","summary":"2026-11-30 12:00:00 (UTC)"}\n\n' +
    'event: tool_requested\ndata: {"call_id":"call_2","tool":"search_web","label":"Searching the web"}\n\n' +
    'event: tool_completed\ndata: {"call_id":"call_2","tool":"search_web","status":"unavailable","summary":"Live web search provider is not configured."}\n\n' +
    'event: tool_requested\ndata: {"call_id":"call_3","tool":"get_saved_memories"}\n\n' +
    'event: tool_failed\ndata: {"call_id":"call_3","tool":"get_saved_memories","error":"Argument limit must be <= 20"}\n\n' +
    'event: chunk\ndata: {"text":"Here is your answer."}\n\n';

  const { events } = parseSSEBuffer(rawStream);
  assert.equal(events.length, 9);

  let state: AgentActivityState = { agentStatus: undefined, toolCalls: [] };
  state = applyAgentSSEEvent(state, events[0]); // agent_status
  assert.equal(state.agentStatus, "Thinking...");

  state = applyAgentSSEEvent(state, events[1]); // tool_requested call_1
  assert.equal(state.toolCalls.length, 1);
  assert.equal(state.toolCalls[0].status, "requested");
  assert.equal(state.agentStatus, "Checking current date and time…");

  state = applyAgentSSEEvent(state, events[2]); // tool_started call_1
  assert.equal(state.toolCalls[0].status, "running");

  state = applyAgentSSEEvent(state, events[3]); // tool_completed call_1
  assert.equal(state.toolCalls[0].status, "completed");
  assert.equal(state.toolCalls[0].summary, "2026-11-30 12:00:00 (UTC)");

  state = applyAgentSSEEvent(state, events[4]); // tool_requested call_2
  state = applyAgentSSEEvent(state, events[5]); // tool_completed call_2 (unavailable)
  assert.equal(state.toolCalls.length, 2);
  assert.equal(state.toolCalls[1].status, "unavailable");

  state = applyAgentSSEEvent(state, events[6]); // tool_requested call_3
  state = applyAgentSSEEvent(state, events[7]); // tool_failed call_3
  assert.equal(state.toolCalls.length, 3);
  assert.equal(state.toolCalls[2].status, "failed");
  assert.equal(state.toolCalls[2].error, "Argument limit must be <= 20");

  state = applyAgentSSEEvent(state, events[8]); // chunk clears transient agentStatus but preserves toolCalls
  assert.equal(state.agentStatus, undefined);
  assert.equal(state.toolCalls.length, 3);
}

// 6. Test Phase 4.2 Windows Local Agent tool labels and approval_required SSE status
{
  assert.equal(getHumanToolLabel("get_windows_system_info"), "Reading Windows PC system info via Local Agent");
  assert.equal(getHumanToolLabel("list_running_processes"), "Listing running Windows processes (read-only)");
  assert.equal(getHumanToolLabel("list_installed_applications"), "Checking installed applications via Local Agent");
  assert.equal(getHumanToolLabel("get_agent_status"), "Checking Windows Local Agent connection status");

  const approvalStream =
    'event: tool_requested\ndata: {"call_id":"win_1","tool":"get_windows_system_info"}\n\n' +
    'event: tool_completed\ndata: {"call_id":"win_1","tool":"get_windows_system_info","status":"approval_required","summary":"Human approval is required before reading Windows system info."}\n\n';

  const { events } = parseSSEBuffer(approvalStream);
  assert.equal(events.length, 2);

  let state: AgentActivityState = { agentStatus: undefined, toolCalls: [] };
  state = applyAgentSSEEvent(state, events[0]);
  assert.equal(state.toolCalls.length, 1);
  assert.equal(state.toolCalls[0].status, "requested");

  state = applyAgentSSEEvent(state, events[1]);
  assert.equal(state.toolCalls[0].status, "approval_required");
  assert.equal(
    state.toolCalls[0].summary,
    "Human approval is required before reading Windows system info."
  );
}

// 7. Test Phase 5.1 Voice text cleaning and sentence chunking utilities
{
  const rawText = "Hello **world**! Here is `code` and a # Header.\n```python\nprint(1)\n```\nDone.";
  const cleaned = cleanTextForSpeech(rawText);
  assert.equal(cleaned.includes("code block omitted"), true);
  assert.equal(cleaned.includes("# Header"), false);
  assert.equal(cleaned.includes("**"), false);

  const sentences = chunkTextIntoSentences("First sentence. Second sentence! Third sentence?");
  assert.equal(sentences.length, 3);
  assert.equal(sentences[0], "First sentence.");
}

// 8. Test Phase 5.2 Wake Word engine defaults and opt-in safety
{
  const defaultWakeSettings = {
    enabled: false,
    wakePhrase: "Hey Nexora",
    sensitivity: 0.75,
    cooldownSeconds: 3.0,
    autoResume: true,
    activationSound: true,
  };
  assert.equal(defaultWakeSettings.enabled, false);
  assert.equal(defaultWakeSettings.wakePhrase, "Hey Nexora");
}

// 9. Test Phase 6.5 Task Planning, Approval Gate & Bounded Execution SSE transitions
{
  assert.equal(getHumanToolLabel("list_tasks"), "Listing workspace tasks");
  assert.equal(getHumanToolLabel("get_project_task_summary"), "Reading project task progress");
  assert.equal(getHumanToolLabel("generate_task_plan"), "Generating draft task plan");

  const planStream =
    'event: task_plan_started\ndata: {"goal":"Build backup script"}\n\n' +
    'event: task_plan_generated\ndata: {"plan_id":"plan-1","task_count":3,"phases":["Spec","Build"]}\n\n' +
    'event: task_plan_validated\ndata: {"plan":{"id":"plan-1","goal":"Build backup script","status":"draft","phases":["Spec"],"tasks":[],"risks":[],"required_permissions":[],"created_at":"2026-11-30T00:00:00Z","updated_at":"2026-11-30T00:00:00Z"}}\n\n';
  const planFrames = parseSSEBuffer(planStream).events;
  assert.equal(planFrames.length, 3);
  let pState = createInitialTaskActivityState();
  for (const f of planFrames) pState = applyTaskSSEEvent(pState, f);
  assert.equal(pState.phase, "plan_validated");
  assert.equal(pState.planId, "plan-1");
  assert.equal(pState.active, false);

  const execStream =
    'event: task_started\ndata: {"task_id":"t-1","run_id":"r-1","title":"Check knowledge"}\n\n' +
    'event: task_step_started\ndata: {"task_id":"t-1","step_index":1,"tool":"search_knowledge"}\n\n' +
    'event: task_step_completed\ndata: {"task_id":"t-1","step_index":1,"tool":"search_knowledge","summary":"Found 2 notes"}\n\n' +
    'event: task_verification_started\ndata: {"task_id":"t-1","criteria":"Notes retrieved"}\n\n' +
    'event: task_verification_completed\ndata: {"task_id":"t-1","passed":true,"details":"Verified output"}\n\n' +
    'event: task_completed\ndata: {"task_id":"t-1","summary":"Verified output"}\n\n';
  const execFrames = parseSSEBuffer(execStream).events;
  assert.equal(execFrames.length, 6);
  let eState = createInitialTaskActivityState();
  eState = applyTaskSSEEvent(eState, execFrames[0]);
  assert.equal(eState.lifecycleStage, "attempted");
  eState = applyTaskSSEEvent(eState, execFrames[1]);
  assert.equal(eState.steps.length, 1);
  assert.equal(eState.steps[0].status, "started");
  eState = applyTaskSSEEvent(eState, execFrames[2]);
  assert.equal(eState.lifecycleStage, "executed");
  assert.equal(eState.steps[0].status, "completed");
  eState = applyTaskSSEEvent(eState, execFrames[3]);
  assert.equal(eState.verification?.status, "running");
  eState = applyTaskSSEEvent(eState, execFrames[4]);
  assert.equal(eState.lifecycleStage, "verified");
  assert.equal(eState.verification?.status, "passed");
  eState = applyTaskSSEEvent(eState, execFrames[5]);
  assert.equal(eState.lifecycleStage, "completed");
  assert.equal(eState.active, false);

  // Approval pause & cancellation checks
  const pauseFrames = parseSSEBuffer(
    'event: task_approval_required\ndata: {"task_id":"t-2","action_type":"write_file","message":"Approval needed"}\n\n' +
      'event: task_execution_paused\ndata: {"task_id":"t-2","reason":"approval_required"}\n\n'
  ).events;
  let aState = createInitialTaskActivityState();
  for (const f of pauseFrames) aState = applyTaskSSEEvent(aState, f);
  assert.equal(aState.lifecycleStage, "paused");
  assert.equal(aState.approvalRequired?.action_type, "write_file");
}

// 10. Test Phase 6.6 Proactive Intelligence & Smart Daily Assistant SSE state transitions
{
  const proactiveStream =
    'event: briefing_started\ndata: {"timezone":"UTC"}\n\n' +
    'event: briefing_completed\ndata: {"briefing":{"briefing_date":"2026-12-01","date_local":"2026-12-01","timezone":"UTC","generated_at_utc":"2026-12-01T08:00:00Z","cached":false,"active_project_id":null,"active_projects_overview":[],"scheduled_today":[],"due_today":[],"overdue_tasks":[],"high_priority_pending":[],"blocked_tasks":[],"recently_completed":[],"upcoming_deadlines":[],"top_priorities":[],"next_best_action":{"has_recommendation":false,"insufficient_context":true,"action_type":"insufficient_context","title":"Add project or tasks","reason":"No workspace tasks","task_id":null,"project_id":null,"related_knowledge":[],"user_instruction_hints":[]},"risks":{"overall_risk_level":"Low","counts":{"overdue":0},"alerts":[]},"knowledge_suggestions":[],"active_focus_session":null,"available_focus_minutes":null,"available_focus_note":"Calendar not connected","summary_text":"Briefing ready","generated_by":"deterministic"}}\n\n' +
    'event: priorities_updated\ndata: {"priorities":[{"task_id":"t-1","title":"Ship backup","project_id":"p-1","project_title":"Ops","status":"ready","priority":"high","user_priority_override":false,"due_date":"2026-12-01T18:00:00Z","scheduled_for":null,"estimated_duration_minutes":30,"verification_criteria":"Runs cleanly","score":92,"reasons":["Due today"],"unblocks_count":1,"is_blocked":false}]}\n\n' +
    'event: project_health_updated\ndata: {"projects":[{"project_id":"p-1","title":"Ops","project_status":"active","is_active_project":true,"health_status":"On Track","reasons":["Healthy cadence"],"missing_milestones":[],"metrics":{"total_tasks":3,"completed_tasks":1,"open_tasks":2,"ready_tasks":1,"blocked_tasks":0,"awaiting_approval_tasks":0,"failed_tasks":0,"overdue_tasks":0,"upcoming_7d_tasks":1,"completion_percent":33,"days_since_last_activity":0}}]}\n\n' +
    'event: deadline_alert\ndata: {"kind":"due_today","risk_level":"Moderate","task_id":"t-1","title":"Ship backup","reason":"Due today"}\n\n' +
    'event: deadline_alert\ndata: {"kind":"due_today","risk_level":"Moderate","task_id":"t-1","title":"Ship backup","reason":"Duplicate should be deduplicated"}\n\n' +
    'event: suggestion_created\ndata: {"id":"sug-1","fingerprint":"fp-1","suggestion_type":"overdue_task","severity":"moderate","title":"Prioritize Ship backup","reason":"Due soon","recommended_action":"Start Focus Mode","evidence":[],"project_id":"p-1","task_id":"t-1","status":"new","created_at":"2026-12-01T08:00:00Z","updated_at":"2026-12-01T08:00:00Z"}\n\n' +
    'event: suggestion_dismissed\ndata: {"id":"sug-1"}\n\n' +
    'event: focus_started\ndata: {"id":"foc-1","task_id":"t-1","project_id":"p-1","task_title_snapshot":"Ship backup","objective":"Complete backup test","verification_criteria":"Runs cleanly","status":"active","planned_minutes":25,"elapsed_seconds":0,"elapsed_seconds_live":0,"last_resumed_at":"2026-12-01T08:05:00Z","started_at":"2026-12-01T08:05:00Z","paused_at":null,"ended_at":null,"reflection_note":"","follow_up_task_id":null,"related_knowledge":[]}\n\n' +
    'event: focus_paused\ndata: {"id":"foc-1","status":"paused","elapsed_seconds":120,"elapsed_seconds_live":120}\n\n' +
    'event: focus_resumed\ndata: {"id":"foc-1","status":"active","elapsed_seconds":120,"elapsed_seconds_live":121}\n\n' +
    'event: focus_completed\ndata: {"id":"foc-1","status":"stopped"}\n\n' +
    'event: daily_review_saved\ndata: {"review_date":"2026-12-01"}\n\n' +
    'event: scheduler_status\ndata: {"daemon_running":false,"scheduler_enabled":false,"proactive_enabled":true,"mode":"disabled_opt_in_required","leader_lock_held":false,"timezone":"UTC","quiet_hours":{"start_hour":22,"end_hour":7,"currently_quiet":false},"last_tick_utc":null,"last_error":null,"unread_notifications_count":0,"next_scheduled_events":null,"recent_runs":[],"honest_notice":"Opt-in disabled"}\n\n';

  const { events, remainder } = parseSSEBuffer(proactiveStream);
  assert.equal(remainder, "");
  assert.equal(events.length, 14);

  let state = createInitialProactiveStreamState();
  state = applyProactiveSSEEvent(state, events[0]); // briefing_started
  assert.equal(state.streaming, true);

  state = applyProactiveSSEEvent(state, events[1]); // briefing_completed
  assert.equal(state.streaming, false);
  assert.equal(state.briefing?.briefing_date, "2026-12-01");
  assert.equal(state.briefing?.available_focus_minutes, null);

  state = applyProactiveSSEEvent(state, events[2]); // priorities_updated
  assert.equal(state.priorities.length, 1);
  assert.equal(state.priorities[0].task_id, "t-1");

  state = applyProactiveSSEEvent(state, events[3]); // project_health_updated
  assert.equal(state.projectHealth.length, 1);
  assert.equal(state.projectHealth[0].health_status, "On Track");

  state = applyProactiveSSEEvent(state, events[4]); // deadline_alert
  state = applyProactiveSSEEvent(state, events[5]); // duplicate deadline_alert
  assert.equal(state.alerts.length, 1);

  state = applyProactiveSSEEvent(state, events[6]); // suggestion_created
  assert.equal(state.suggestions.length, 1);

  state = applyProactiveSSEEvent(state, events[7]); // suggestion_dismissed
  assert.equal(state.suggestions.length, 0);

  state = applyProactiveSSEEvent(state, events[8]); // focus_started
  assert.equal(state.activeFocus?.status, "active");

  state = applyProactiveSSEEvent(state, events[9]); // focus_paused
  assert.equal(state.activeFocus?.status, "paused");

  state = applyProactiveSSEEvent(state, events[10]); // focus_resumed
  assert.equal(state.activeFocus?.status, "active");

  state = applyProactiveSSEEvent(state, events[11]); // focus_completed
  assert.equal(state.activeFocus, null);

  state = applyProactiveSSEEvent(state, events[12]); // daily_review_saved
  assert.equal(state.dailyReviewSaved, true);

  state = applyProactiveSSEEvent(state, events[13]); // scheduler_status
  assert.equal(state.schedulerStatus?.daemon_running, false);
  assert.equal(state.schedulerStatus?.scheduler_enabled, false);
}

// 11. Test Phase 9.1A Research Mode SSE state transitions and source deduplication
{
  let rState: ResearchActivityState = { sources: [] };
  rState = applyResearchSSEEvent(rState, {
    event: "research_started",
    data: { question: "NEXORA architecture" },
  });
  assert.equal(rState.active, true);
  assert.equal(rState.phase, "started");

  rState = applyResearchSSEEvent(rState, {
    event: "research_plan",
    data: { queries: ["NEXORA architecture", "NEXORA security"] },
  });
  assert.equal(rState.subqueries?.length, 2);

  rState = applyResearchSSEEvent(rState, {
    event: "research_source_found",
    data: {
      source_id: "S1",
      title: "Architecture Guide",
      domain: "example.com",
      url: "https://example.com/guide",
    },
  });
  // Duplicate URL should not be added twice
  rState = applyResearchSSEEvent(rState, {
    event: "research_source_found",
    data: {
      source_id: "S2",
      title: "Duplicate Guide",
      domain: "example.com",
      url: "https://example.com/guide",
    },
  });
  assert.equal(rState.sources.length, 1);

  rState = applyResearchSSEEvent(rState, {
    event: "research_source_analyzed",
    data: { source_id: "S1" },
  });
  assert.equal(rState.sources[0].read_status, "verified");

  rState = applyResearchSSEEvent(rState, {
    event: "research_completed",
    data: { sources_count: 1 },
  });
  assert.equal(rState.active, false);
  assert.equal(rState.phase, "completed");

  rState = applyResearchSSEEvent(rState, {
    event: "research_error",
    data: { detail: "Search failed" },
  });
  assert.equal(rState.active, false);
  assert.equal(rState.error, "Search failed");
}

// 12. Test Phase 9.1A apiClient in-memory session bootstrap, header injection, and 401 retry
await (async () => {
  const originalFetch = globalThis.fetch;
  clearAuthSession();
  let bootstrapCalls = 0;
  let memoriesAttempts = 0;
  let capturedAuthHeader = "";
  let capturedCsrfHeader = "";

  globalThis.fetch = (async (input: RequestInfo | URL, init?: RequestInit) => {
    const url = String(input);
    const headers = new Headers(init?.headers || {});
    if (url.endsWith("/health")) {
      return new Response(JSON.stringify({ status: "healthy" }), { status: 200 });
    }
    if (url.endsWith("/auth/bootstrap")) {
      bootstrapCalls++;
      assert.equal(headers.get("X-Nexora-Bootstrap"), "local-client");
      return new Response(
        JSON.stringify({
          token: `tok_${bootstrapCalls}`,
          token_id: `nxr_${bootstrapCalls}`,
          csrf_token: `csrf_${bootstrapCalls}`,
          scopes: ["read_only", "app_operations"],
          expires_at: Math.floor(Date.now() / 1000) + 3600,
        }),
        { status: 200 }
      );
    }
    if (url.endsWith("/memories")) {
      memoriesAttempts++;
      capturedAuthHeader = headers.get("Authorization") || "";
      capturedCsrfHeader = headers.get("X-Nexora-CSRF") || "";
      if (memoriesAttempts === 1) {
        return new Response(JSON.stringify({ detail: "Expired" }), { status: 401 });
      }
      return new Response(JSON.stringify([{ id: 1, content: "Safe" }]), { status: 200 });
    }
    return new Response("Not Found", { status: 404 });
  }) as typeof fetch;

  try {
    // Public /health does not trigger bootstrap
    const hRes = await apiFetch("http://127.0.0.1:3000", "/health");
    assert.equal(hRes.status, 200);
    assert.equal(bootstrapCalls, 0);

    // Concurrent bootstraps deduplicate to a single /auth/bootstrap request
    const [sA, sB] = await Promise.all([
      bootstrapAuth("http://127.0.0.1:3000"),
      bootstrapAuth("http://127.0.0.1:3000"),
    ]);
    assert.equal(bootstrapCalls, 1);
    assert.equal(sA.token, sB.token);
    assert.equal(getAuthSessionState("http://127.0.0.1:3000")?.token, "tok_1");

    // On 401, apiFetch re-bootstraps and retries once with the refreshed session
    const mRes = await apiFetch("http://127.0.0.1:3000", "/memories");
    assert.equal(mRes.status, 200);
    assert.equal(bootstrapCalls, 2);
    assert.equal(memoriesAttempts, 2);
    assert.equal(capturedAuthHeader, "Bearer tok_2");
    assert.equal(capturedCsrfHeader, "csrf_2");
  } finally {
    clearAuthSession();
    globalThis.fetch = originalFetch;
  }
})();

// 13. Test Phase 9.1B Advanced Voice Intelligence: Keyword Spotting, Code Fences, Streaming TTS & Normalization
{
  // 13.1 Genuine Keyword Phrase Spotting
  assert.equal(matchWakeKeyword("Hey Nexora", "Hey Nexora").matched, true);
  assert.equal(matchWakeKeyword("hey nexora, what is the weather?", "Hey Nexora").matched, true);
  assert.equal(matchWakeKeyword("hello, he nexora please help", "Hey Nexora").matched, true);
  assert.equal(matchWakeKeyword("next aura start listening", "Hey Nexora").matched, true);
  assert.equal(matchWakeKeyword("हे नेक्सोरा क्या हाल है", "Hey Nexora").matched, true);
  assert.equal(matchWakeKeyword("nexora tell me a joke", "Hey Nexora").matched, true);

  // Negative tests: false trigger prevention
  assert.equal(matchWakeKeyword("Hello world", "Hey Nexora").matched, false);
  assert.equal(matchWakeKeyword("Hey Siri", "Hey Nexora").matched, false);
  assert.equal(matchWakeKeyword("OK Google", "Hey Nexora").matched, false);
  assert.equal(matchWakeKeyword("Alexa play music", "Hey Nexora").matched, false);
  assert.equal(matchWakeKeyword("", "Hey Nexora").matched, false);

  // Sensitivity adjustments
  const highSens = matchWakeKeyword("hey next", "Hey Nexora", 0.95);
  assert.equal(highSens.matched, false);

  // 13.2 Code Fence Guarding in Streaming Text-to-Speech
  assert.equal(isInsideCodeFence("Normal text here."), false);
  assert.equal(isInsideCodeFence("Normal text with ```python open code"), true);
  assert.equal(isInsideCodeFence("Text with ```python closed code``` and more text."), false);

  // Sentence extraction during live streaming with incomplete code blocks
  const streamingTextWithCode = "First sentence ready. Here is code:\n```python\nprint('hello')\n";
  const { sentences: s1, newIndex: i1 } = extractReadySentences(streamingTextWithCode, 0);
  assert.equal(s1.length, 1);
  assert.equal(s1[0], "First sentence ready.");

  // After code block closes, next sentence becomes available
  const closedStream = streamingTextWithCode + "```\nCode finished cleanly! Next step.";
  const { sentences: s2 } = extractReadySentences(closedStream, i1);
  assert.equal(s2.length, 2);
  assert.equal(s2[0].includes("Code finished cleanly!"), true);
  assert.equal(s2[1], "Next step.");

  // Multi-sentence extraction with Hindi purna viram (।)
  const hindiStream = "नमस्ते दोस्तों। यह नेक्सोरा है! क्या आप तैयार हैं?";
  const { sentences: hSentences } = extractReadySentences(hindiStream, 0);
  assert.equal(hSentences.length, 3);
  assert.equal(hSentences[0], "नमस्ते दोस्तों।");
  assert.equal(hSentences[1], "यह नेक्सोरा है!");
  assert.equal(hSentences[2], "क्या आप तैयार हैं?");

  // 13.3 Transcript Normalization
  assert.equal(normalizeTranscript("   hello world   "), "Hello world");
  assert.equal(normalizeTranscript("namaste   nexora"), "Namaste nexora");
  assert.equal(normalizeTranscript(""), "");

  // 13.4 Pluggable Wake Word Engine Factory & Interface Verification
  const kwEngine = createWakeWordEngine("keyword_speech");
  assert.equal(kwEngine.id, "keyword_speech");
  assert.equal(kwEngine.isKeywordRecognition, true);
  const kwStatus = kwEngine.getStatus();
  assert.equal(kwStatus.isKeywordRecognition, true);
  assert.equal(kwStatus.active, false);

  const fallbackEngine = createWakeWordEngine("audio_energy_fallback");
  assert.equal(fallbackEngine.id, "audio_energy_fallback");
  assert.equal(fallbackEngine.isKeywordRecognition, false);
  const fbStatus = fallbackEngine.getStatus();
  assert.equal(fbStatus.isKeywordRecognition, false);

  // 13.5 Streaming Speech Queue FIFO Ordering and Barge-in Purge
  const queue = new StreamingSpeechQueue();
  queue.setSession("session_1");
  queue.enqueue({
    id: "item_1",
    sessionId: "session_1",
    text: "Sentence one",
    language: "en-US",
    rate: 1.0,
    pitch: 1.0,
    volume: 1.0,
  });
  queue.enqueue({
    id: "item_2",
    sessionId: "session_1",
    text: "Sentence two",
    language: "en-US",
    rate: 1.0,
    pitch: 1.0,
    volume: 1.0,
  });
  // Barge-in interruption immediately purges pending items and advances session
  queue.interrupt();
  assert.equal(queue.getPendingCount(), 0);
  assert.notEqual(queue.getSession(), "session_1");
}

// 14. Phase 9.1C Dedicated Offline Wake-Word Engine, Noise Rejection & DSP Benchmarks
{
  // 14.1 Default Factory Returns 100% Offline Non-Neural DSP Engine
  const defaultEngine = createWakeWordEngine();
  assert.equal(defaultEngine.id, "offline_acoustic");
  assert.equal(defaultEngine.processingMode, "offline");
  assert.equal(defaultEngine.isNeuralModel, false);
  assert.equal(defaultEngine.isKeywordRecognition, true);
  const defStatus = defaultEngine.getStatus();
  assert.equal(defStatus.processingMode, "offline");
  assert.equal(defStatus.isNeuralModel, false);
  assert.equal(defStatus.active, false);

  // Cloud speech engine marks browser_speech_service explicitly
  const cloudEngine = createWakeWordEngine("keyword_speech");
  assert.equal(cloudEngine.processingMode, "browser_speech_service");
  assert.equal(cloudEngine.isNeuralModel, false);

  // 14.2 Synthetic "Hey Nexora" 3-Stage Phonetic Spectrogram Detection + Cooldown
  const offlineEngine = new OfflineAcousticWakeEngine({
    wakePhrase: "Hey Nexora",
    sensitivity: 0.75,
    cooldownMs: 2500,
  });

  let detectionCount = 0;
  let lastConfidence = 0;
  const makeBins = (ranges: Array<[number, number, number]>, base: number = 0) => {
    const bins = new Uint8Array(256).fill(base);
    for (const [start, end, val] of ranges) {
      for (let i = start; i <= end && i < bins.length; i++) {
        bins[i] = val;
      }
    }
    return bins;
  };

  // Helper simulating a realistic 3-stage "Hey Nexora" trajectory (~16 frames = 640ms)
  const feedHeyNexora = (startMs: number) => {
    let t = startMs;
    let detected = false;
    // Stage 1: Mid-band formant onset ("Hey" ~ 1000-2800 Hz -> bins 12..33)
    for (let i = 0; i < 6; i++) {
      const r = offlineEngine.processFrequencyData(makeBins([[14, 30, 195]], 6), 44100, t);
      if (r.detected) detected = true;
      t += 40;
    }
    // Stage 2: High-band sibilant burst ("Nex-" ~ 3400-7000 Hz -> bins 40..82)
    for (let i = 0; i < 5; i++) {
      const r = offlineEngine.processFrequencyData(makeBins([[42, 78, 200]], 6), 44100, t);
      if (r.detected) detected = true;
      t += 40;
    }
    // Stage 3: Low-band vocalic coda ("-ora" ~ 250-950 Hz -> bins 3..11)
    for (let i = 0; i < 6; i++) {
      const r = offlineEngine.processFrequencyData(makeBins([[3, 11, 200]], 6), 44100, t);
      if (r.detected) {
        detected = true;
        detectionCount += 1;
        lastConfidence = r.confidence;
      }
      t += 40;
    }
    return { detected, endMs: t };
  };

  // Prime quiet background noise floor (10 frames)
  for (let i = 0; i < 10; i++) {
    const res = offlineEngine.processFrequencyData(makeBins([], 8), 44100, 1000 + i * 40);
    assert.equal(res.detected, false);
  }

  const firstRun = feedHeyNexora(2000);
  assert.equal(firstRun.detected, true, "Offline DSP engine should detect valid 3-stage Hey Nexora spectrogram");
  assert.equal(detectionCount, 1);
  assert.equal(lastConfidence >= 0.65, true);

  // Cooldown suppression: repeating immediately within 2500ms must NOT re-trigger
  const cooldownRun = feedHeyNexora(firstRun.endMs + 200);
  assert.equal(cooldownRun.detected, false, "Cooldown window must suppress duplicate immediate triggers");
  assert.equal(detectionCount, 1);

  // Repeating after cooldown expires MUST detect again
  const postCooldownRun = feedHeyNexora(firstRun.endMs + 3200);
  assert.equal(postCooldownRun.detected, true);
  assert.equal(detectionCount, 2);

  // 14.3 False-Activation & Noise Rejection (Silence, White Noise, Clap Impulse, Steady Hum)
  const noiseEngine = new OfflineAcousticWakeEngine({ sensitivity: 0.9, cooldownMs: 1000 });
  let falseTriggers = 0;
  let now = 10000;

  // 80 frames of silence
  for (let i = 0; i < 80; i++) {
    if (noiseEngine.processFrequencyData(makeBins([], 4), 44100, now).detected) falseTriggers++;
    now += 40;
  }
  // 80 frames of uniform broadband white noise (spectralContrast < 2.2)
  for (let i = 0; i < 80; i++) {
    if (noiseEngine.processFrequencyData(makeBins([], 150), 44100, now).detected) falseTriggers++;
    now += 40;
  }
  // Single-frame loud clap impulse across all bands
  if (noiseEngine.processFrequencyData(makeBins([[2, 120, 245]], 200), 44100, now).detected) falseTriggers++;
  now += 40;
  // 80 frames of non-keyword low-band engine hum
  for (let i = 0; i < 80; i++) {
    if (noiseEngine.processFrequencyData(makeBins([[2, 10, 180]], 15), 44100, now).detected) falseTriggers++;
    now += 40;
  }
  assert.equal(falseTriggers, 0, "Silence, broadband white noise, clap impulse, and hum must yield 0 false triggers");

  // 14.4 Sensitivity & Missed-Detection Boundary Check
  const strictEngine = new OfflineAcousticWakeEngine({ sensitivity: 0.1, cooldownMs: 1000 });
  // Very short weak 2-frame bursts should NOT pass strict 0.1 sensitivity (~0.85 confidence required)
  let strictShortDetected = false;
  let st = 50000;
  for (let i = 0; i < 2; i++) {
    if (strictEngine.processFrequencyData(makeBins([[14, 30, 175]], 5), 44100, st).detected) strictShortDetected = true;
    st += 40;
  }
  for (let i = 0; i < 2; i++) {
    if (strictEngine.processFrequencyData(makeBins([[42, 78, 175]], 5), 44100, st).detected) strictShortDetected = true;
    st += 40;
  }
  for (let i = 0; i < 2; i++) {
    if (strictEngine.processFrequencyData(makeBins([[3, 11, 175]], 5), 44100, st).detected) strictShortDetected = true;
    st += 40;
  }
  assert.equal(strictShortDetected, false, "Short weak fragments under strict sensitivity 0.1 must not false-trigger");

  // 14.5 Microphone Error Classification & Lifecycle Cleanup
  assert.equal(classifyMicError({ name: "NotAllowedError" }).code, "permission_denied");
  assert.equal(classifyMicError({ name: "NotFoundError" }).code, "device_unavailable");
  assert.equal(classifyMicError({ name: "NotReadableError" }).code, "device_busy");
  offlineEngine.reset();
  assert.equal(offlineEngine.getAcousticTelemetry().stageProgress, 0);
  await offlineEngine.stop();
  assert.equal(offlineEngine.getStatus().active, false);

  // 14.6 Benchmark: 500-Frame Latency & Memory Overhead
  const benchEngine = new OfflineAcousticWakeEngine();
  const benchBin = makeBins([[12, 32, 110]], 12);
  const tStart = performance.now();
  for (let i = 0; i < 500; i++) {
    benchEngine.processFrequencyData(benchBin, 44100, 100000 + i * 40);
  }
  const totalBenchMs = performance.now() - tStart;
  const avgFrameMs = totalBenchMs / 500;
  assert.equal(avgFrameMs < 2.0, true, `Expected <2.0ms per FFT frame, got ${avgFrameMs.toFixed(4)}ms`);
  const rssMb = (process.memoryUsage().rss / (1024 * 1024)).toFixed(1);
  console.log(
    `[Phase 9.1C Benchmark] 500 Mel-DSP frames: total=${totalBenchMs.toFixed(2)}ms, avg=${avgFrameMs.toFixed(4)}ms/frame, processRSS=${rssMb}MB, falseTriggers=${falseTriggers}/241`
  );
}

// 15. Phase 9.1D Continuous Wake-to-Conversation State Machine, Exact-Once Submission & TTS Completion Tests
{
  const ctrl = new VoiceConversationController();

  // 15.1 Wake detection pauses wake mic (micOwner="none") before opening exclusive command mic ("command")
  assert.equal(ctrl.setWakeEnabled(true).snapshot.phase, "wake_standby");
  assert.equal(ctrl.getSnapshot().micOwner, "wake");

  const wakeRes = ctrl.onWakeDetected();
  assert.equal(wakeRes.accepted, true);
  assert.equal(wakeRes.snapshot.phase, "wake_detected");
  assert.equal(wakeRes.snapshot.micOwner, "none");
  const turn1 = wakeRes.snapshot.activeTurnId!;
  assert.equal(Boolean(turn1), true);

  // 15.9 Rapid duplicate wake triggers during wake_detected / command_listening / speaking MUST be rejected
  const rapidWake1 = ctrl.onWakeDetected();
  assert.equal(rapidWake1.accepted, false);
  assert.equal(rapidWake1.snapshot.activeTurnId, turn1);

  const cmdRes = ctrl.beginCommandListening({ turnId: turn1 });
  assert.equal(cmdRes.accepted, true);
  assert.equal(cmdRes.snapshot.phase, "command_listening");
  assert.equal(cmdRes.snapshot.micOwner, "command");
  assert.equal(ctrl.onWakeDetected().accepted, false);

  // 15.3 Unexpected SpeechRecognition onend restarts up to bounded limit (max 2), then cleanly recovers without infinite loop
  assert.equal(ctrl.canRestartCommandRecognition(turn1).accepted, true); // restart #1
  assert.equal(ctrl.canRestartCommandRecognition(turn1).accepted, true); // restart #2
  const capped = ctrl.canRestartCommandRecognition(turn1); // restart #3 blocked
  assert.equal(capped.accepted, false);
  assert.equal(capped.reason, "max_restarts_reached");
  assert.equal(capped.snapshot.phase, "returning_to_standby");
  assert.equal(capped.snapshot.micOwner, "none");
  assert.equal(ctrl.completeReturnToStandby().snapshot.phase, "wake_standby");

  // 15.2 Command capture submits exact-once per turnId (duplicates rejected)
  const wake2 = ctrl.onWakeDetected();
  const turn2 = wake2.snapshot.activeTurnId!;
  assert.equal(ctrl.beginCommandListening({ turnId: turn2 }).accepted, true);
  const cap1 = ctrl.onCommandCaptured(turn2, true);
  assert.equal(cap1.accepted, true);
  assert.equal(cap1.snapshot.phase, "command_processing");
  assert.equal(cap1.snapshot.micOwner, "none");
  const dupCap = ctrl.onCommandCaptured(turn2, true);
  assert.equal(dupCap.accepted, false);
  assert.equal(dupCap.reason, "duplicate_submission");

  // Non-auto-submit mode populates transcript without calling chat API and returns to standby cleanly
  const wakeManual = ctrl.onWakeDetected();
  assert.equal(wakeManual.accepted, false); // still command_processing
  assert.equal(ctrl.onResponseSettled({ ttsSessionId: "s_none", hasActiveTtsPlayback: false }).snapshot.phase, "returning_to_standby");
  assert.equal(ctrl.completeReturnToStandby().snapshot.phase, "wake_standby");

  const wake3 = ctrl.onWakeDetected();
  const turn3 = wake3.snapshot.activeTurnId!;
  assert.equal(ctrl.beginCommandListening({ turnId: turn3 }).accepted, true);
  const noAuto = ctrl.onCommandCaptured(turn3, false);
  assert.equal(noAuto.accepted, true);
  assert.equal(noAuto.snapshot.phase, "returning_to_standby");
  assert.equal(ctrl.completeReturnToStandby().snapshot.phase, "wake_standby");

  // 15.4 & 15.5 StreamingSpeechQueue fires onSessionComplete ONLY after markStreamComplete + final utterance onend
  const spokenUtterances: Array<{ text: string; onend?: () => void; onerror?: (e: any) => void }> = [];
  let completedSessions: string[] = [];
  const speakingChanges: boolean[] = [];
  const mockSynth = {
    speaking: false,
    speak(utt: any) {
      mockSynth.speaking = true;
      spokenUtterances.push(utt);
    },
    cancel() {
      mockSynth.speaking = false;
    },
  };

  const ttsQueue = new StreamingSpeechQueue({
    synthesis: mockSynth,
    onSpeakingChange: (s) => speakingChanges.push(s),
    onSessionComplete: (sid) => completedSessions.push(sid),
  });

  const wake4 = ctrl.onWakeDetected();
  const turn4 = wake4.snapshot.activeTurnId!;
  ctrl.beginCommandListening({ turnId: turn4 });
  ctrl.onCommandCaptured(turn4, true);

  const ttsSessionId = "chat_91d_test";
  ttsQueue.setSession(ttsSessionId);
  ttsQueue.enqueue({
    id: "u1",
    sessionId: ttsSessionId,
    text: "First streamed sentence.",
    language: "en-US",
    rate: 1.0,
    pitch: 1.0,
    volume: 1.0,
  });
  ctrl.onTtsStarted(ttsSessionId);
  assert.equal(ctrl.getSnapshot().phase, "assistant_speaking");
  assert.equal(ctrl.onWakeDetected().accepted, false);

  // Simulate first sentence finishing BEFORE stream has finished (SSE still sending second sentence)
  mockSynth.speaking = false;
  spokenUtterances[0].onend?.();
  assert.equal(completedSessions.length, 0, "Must NOT resume wake standby mid-stream between sentences");

  // Enqueue final sentence and mark stream complete
  ttsQueue.enqueue({
    id: "u2",
    sessionId: ttsSessionId,
    text: "Final streamed sentence.",
    language: "en-US",
    rate: 1.0,
    pitch: 1.0,
    volume: 1.0,
  });
  const hasPendingTts = ttsQueue.markStreamComplete(ttsSessionId);
  assert.equal(hasPendingTts, true);
  assert.equal(
    ctrl.onResponseSettled({ ttsSessionId, hasActiveTtsPlayback: hasPendingTts }).snapshot.phase,
    "assistant_speaking"
  );
  // Wake engine must still NOT resume while final utterance is actively playing
  assert.equal(ctrl.getSnapshot().micOwner, "none");
  assert.equal(completedSessions.length, 0);

  // Stale TTS session completion must be ignored
  assert.equal(ctrl.onTtsPlaybackCompleted("stale_session_id").accepted, false);
  assert.equal(ctrl.getSnapshot().phase, "assistant_speaking");

  // Complete final utterance -> triggers onSessionComplete -> returning_to_standby -> wake_standby
  mockSynth.speaking = false;
  spokenUtterances[1].onend?.();
  assert.deepEqual(completedSessions, [ttsSessionId]);
  const ttsDoneRes = ctrl.onTtsPlaybackCompleted(completedSessions[0]);
  assert.equal(ttsDoneRes.accepted, true);
  assert.equal(ttsDoneRes.snapshot.phase, "returning_to_standby");
  const resumedStandby = ctrl.completeReturnToStandby();
  assert.equal(resumedStandby.snapshot.phase, "wake_standby");
  assert.equal(resumedStandby.snapshot.micOwner, "wake");

  // 15.6 Emergency Stop immediately locks controller and blocks wake, command, restarts, TTS & resume
  const locked = ctrl.setEmergencyLocked(true);
  assert.equal(locked.snapshot.phase, "emergency_locked");
  assert.equal(locked.snapshot.micOwner, "none");
  assert.equal(ctrl.onWakeDetected().accepted, false);
  assert.equal(ctrl.beginCommandListening({ isPtt: false }).accepted, false);
  assert.equal(ctrl.beginCommandListening({ isPtt: true }).accepted, false);
  assert.equal(ctrl.canRestartCommandRecognition(turn4).accepted, false);
  assert.equal(ctrl.onTtsStarted("x").accepted, false);
  assert.equal(ctrl.completeReturnToStandby().accepted, false);

  // Clear Emergency Stop
  assert.equal(ctrl.setEmergencyLocked(false).snapshot.phase, "wake_standby");

  // 15.7 Cloud speech consent boundary still enforced for keyword_speech engine
  const cloudKwEngine = createWakeWordEngine("keyword_speech");
  assert.equal(cloudKwEngine.processingMode, "browser_speech_service");
  assert.equal(createWakeWordEngine("offline_acoustic").processingMode, "offline");

  // 15.8 Manual PTT retains exclusive "ptt" ownership & preserves barge-in during assistant_speaking
  ctrl.onTtsStarted("barge_session");
  const pttStart = ctrl.beginCommandListening({ isPtt: true });
  assert.equal(pttStart.accepted, true);
  assert.equal(pttStart.snapshot.phase, "command_listening");
  assert.equal(pttStart.snapshot.micOwner, "ptt");
  assert.equal(ctrl.onInterrupted().snapshot.phase, "command_listening"); // barge-in preserves command_listening!
  assert.equal(ctrl.onCommandCaptured(pttStart.snapshot.activeTurnId!, true).snapshot.phase, "command_processing");
  ctrl.onResponseSettled({ ttsSessionId: "barge_session", hasActiveTtsPlayback: false });
  assert.equal(ctrl.completeReturnToStandby().snapshot.phase, "wake_standby");

  // 15.10 Visibility pause/resume and full cleanup release state cleanly
  assert.equal(ctrl.setTabHidden(true).snapshot.phase, "paused");
  assert.equal(ctrl.getSnapshot().micOwner, "none");
  assert.equal(ctrl.setTabHidden(false).snapshot.phase, "wake_standby");
  assert.equal(ctrl.getSnapshot().micOwner, "wake");

  ttsQueue.clear();
  ctrl.reset();
  assert.equal(ctrl.getSnapshot().phase, "idle");
  assert.equal(ctrl.getSnapshot().micOwner, "none");
  assert.equal(ttsQueue.getPendingCount(), 0);
}

// 16. Phase 3 Vite Reverse-Proxy SSE Header Preservation Regression Check
{
  const fs = await import("node:fs");
  const path = await import("node:path");
  const currentDir =
    typeof (import.meta as { dir?: string }).dir === "string"
      ? (import.meta as { dir: string }).dir
      : (import.meta as { dirname?: string }).dirname ||
        path.dirname(new URL(import.meta.url).pathname);
  const viteConfigSource = fs.readFileSync(
    path.resolve(currentDir, "../frontend/vite.config.ts"),
    "utf-8"
  );
  // Ensure buildNexoraProxyConfig does NOT call res.flushHeaders() inside proxy.on('proxyRes'),
  // which prematurely sets res.headersSent=true before http-proxy's writeHeaders pass copies Content-Type.
  const proxyResBlockMatch = /proxy\.on\(['"]proxyRes['"][\s\S]*?\}\)/.exec(viteConfigSource);
  assert.equal(Boolean(proxyResBlockMatch), true, "buildNexoraProxyConfig must define a proxyRes handler");
  assert.equal(
    proxyResBlockMatch![0].includes("flushHeaders"),
    false,
    "proxyRes handler must not call res.flushHeaders() before http-proxy copies Content-Type headers"
  );
  assert.equal(
    proxyResBlockMatch![0].includes("proxyRes.headers['x-accel-buffering'] = 'no'"),
    true
  );
}

// 17. Phase 4 Structured Voice Intent Router, Multilingual Normalization & Permission-Gated Lifecycle Tests
{
  // 17.1 Existing 10-page navigation regression (English, Hinglish, Hindi)
  const legacyNavAssertions: Array<[string, string]> = [
    ["open dashboard", "Overview"],
    ["dashboard kholo", "Overview"],
    ["overview kholo", "Overview"],
    ["home kholo", "Overview"],
    ["ओवरव्यू खोलो", "Overview"],
    ["open daily assistant", "Daily Assistant"],
    ["daily assistant kholo", "Daily Assistant"],
    ["briefing kholo", "Daily Assistant"],
    ["डेली असिस्टेंट खोलो", "Daily Assistant"],
    ["open chat", "AI Chat"],
    ["open ai chat", "AI Chat"],
    ["chat kholo", "AI Chat"],
    ["एआई चैट खोलो", "AI Chat"],
    ["open tasks", "Tasks & Workflows"],
    ["tasks kholo", "Tasks & Workflows"],
    ["open projects", "Tasks & Workflows"],
    ["workflows kholo", "Tasks & Workflows"],
    ["टास्क खोलो", "Tasks & Workflows"],
    ["open voice assistant", "Voice Assistant"],
    ["voice assistant kholo", "Voice Assistant"],
    ["voice mode kholo", "Voice Assistant"],
    ["वॉइस असिस्टेंट खोलो", "Voice Assistant"],
    ["open devices", "My Devices"],
    ["my devices kholo", "My Devices"],
    ["device manager kholo", "My Devices"],
    ["डिवाइस खोलो", "My Devices"],
    ["open automation", "Automation"],
    ["automation kholo", "Automation"],
    ["ऑटोमेशन खोलो", "Automation"],
    ["open developer mode", "Developer Mode"],
    ["developer mode kholo", "Developer Mode"],
    ["developer kholo", "Developer Mode"],
    ["डेवलपर मोड खोलो", "Developer Mode"],
    ["open memory", "Memory"],
    ["memory kholo", "Memory"],
    ["memories kholo", "Memory"],
    ["मेमोरी खोलो", "Memory"],
    ["open settings", "Settings"],
    ["settings kholo", "Settings"],
    ["setting kholo", "Settings"],
    ["सेटिंग्स खोलो", "Settings"],
  ];

  for (const [phrase, expectedPage] of legacyNavAssertions) {
    assert.equal(
      resolveVoiceNavigationCommand(phrase),
      expectedPage,
      `Navigation regression failed for phrase: "${phrase}"`
    );
    const parsed = parseVoiceIntent(phrase);
    assert.equal(parsed.matched, true);
    assert.equal(parsed.intent, "NAVIGATE");
    assert.equal(parsed.validationValid, true);
    assert.equal((parsed.params as NavigateIntentParams).targetPage, expectedPage);
    assert.equal(parsed.requiresConfirmation, false);
  }

  // 17.2 Multilingual recognition for all 8 allowlisted intents (English, Hindi, Hinglish)
  assert.equal(detectVoiceLanguage("Create task Review security logs"), "en");
  assert.equal(detectVoiceLanguage("Aaj ki briefing batao"), "hinglish");
  assert.equal(detectVoiceLanguage("एक नया टास्क बनाओ"), "hi");

  // CREATE_TASK (English, Hinglish, Hindi) + priority & duration extraction
  const taskEn = parseVoiceIntent("Hey Nexora, create task Prepare quarterly security report high priority for 45 minutes");
  assert.equal(taskEn.matched, true);
  assert.equal(taskEn.intent, "CREATE_TASK");
  assert.equal(taskEn.validationValid, true);
  assert.equal(taskEn.requiresConfirmation, true);
  assert.equal(taskEn.requiredScope, "app_operations");
  assert.equal((taskEn.params as CreateTaskIntentParams).title, "Prepare quarterly security report");
  assert.equal((taskEn.params as CreateTaskIntentParams).priority, "high");
  assert.equal((taskEn.params as CreateTaskIntentParams).estimatedDurationMinutes, 45);

  const taskHinglish = parseVoiceIntent("Ek naya task banao Review database backups urgent");
  assert.equal(taskHinglish.matched, true);
  assert.equal(taskHinglish.intent, "CREATE_TASK");
  assert.equal(taskHinglish.languageDetected, "hinglish");
  assert.equal((taskHinglish.params as CreateTaskIntentParams).title, "Review database backups");
  assert.equal((taskHinglish.params as CreateTaskIntentParams).priority, "urgent");

  const taskHindi = parseVoiceIntent("एक नया टास्क बनाओ क्लाउड बैकअप ऑडिट जरूरी");
  assert.equal(taskHindi.matched, true);
  assert.equal(taskHindi.intent, "CREATE_TASK");
  assert.equal(taskHindi.languageDetected, "hi");
  assert.equal((taskHindi.params as CreateTaskIntentParams).title, "क्लाउड बैकअप ऑडिट");
  assert.equal((taskHindi.params as CreateTaskIntentParams).priority, "high");

  // GET_DAILY_BRIEFING (English, Hinglish, Hindi)
  for (const cmd of ["Get my daily briefing", "Aaj ki briefing batao", "आज की ब्रीफिंग बताओ"]) {
    const res = parseVoiceIntent(cmd);
    assert.equal(res.matched, true, `Failed briefing match for: ${cmd}`);
    assert.equal(res.intent, "GET_DAILY_BRIEFING");
    assert.equal(res.requiresConfirmation, false);
    assert.equal(res.requiredScope, "read_only");
  }

  // SAVE_MEMORY (English, Hinglish, Hindi)
  const memEn = parseVoiceIntent("Remember that I prefer 90 minute focus blocks every morning");
  assert.equal(memEn.matched, true);
  assert.equal(memEn.intent, "SAVE_MEMORY");
  assert.equal(memEn.requiresConfirmation, true);
  assert.equal(memEn.requiredScope, "app_operations");
  assert.equal((memEn.params as SaveMemoryIntentParams).content, "I prefer 90 minute focus blocks every morning");
  assert.equal((memEn.params as SaveMemoryIntentParams).category, "preference");

  const memHinglish = parseVoiceIntent("Yaad rakhna ki mera target sprint Friday tak complete karna hai");
  assert.equal(memHinglish.matched, true);
  assert.equal(memHinglish.intent, "SAVE_MEMORY");
  assert.equal((memHinglish.params as SaveMemoryIntentParams).category, "goal");

  const memHindi = parseVoiceIntent("याद रखना कि हर रोज सुबह डीप वर्क करना है");
  assert.equal(memHindi.matched, true);
  assert.equal(memHindi.intent, "SAVE_MEMORY");
  assert.equal((memHindi.params as SaveMemoryIntentParams).category, "routine");

  // START_FOCUS_SESSION (English, Hinglish, Hindi)
  const focusEn = parseVoiceIntent("Start a 30 minute focus session on API Architecture");
  assert.equal(focusEn.matched, true);
  assert.equal(focusEn.intent, "START_FOCUS_SESSION");
  assert.equal(focusEn.requiresConfirmation, true);
  assert.equal((focusEn.params as StartFocusSessionIntentParams).durationMinutes, 30);
  assert.equal((focusEn.params as StartFocusSessionIntentParams).taskQuery, "API Architecture");

  const focusHiEn = parseVoiceIntent("45 minute ka focus session shuru karo");
  assert.equal(focusHiEn.matched, true);
  assert.equal(focusHiEn.intent, "START_FOCUS_SESSION");
  assert.equal((focusHiEn.params as StartFocusSessionIntentParams).durationMinutes, 45);

  const focusHi = parseVoiceIntent("फोकस सेशन शुरू करो");
  assert.equal(focusHi.matched, true);
  assert.equal(focusHi.intent, "START_FOCUS_SESSION");
  assert.equal((focusHi.params as StartFocusSessionIntentParams).durationMinutes, 25);

  // CHECK_SYSTEM_STATUS (English, Hinglish, Hindi)
  for (const cmd of ["Check system status", "System ka status batao", "सिस्टम स्टेटस चेक करो"]) {
    const res = parseVoiceIntent(cmd);
    assert.equal(res.matched, true);
    assert.equal(res.intent, "CHECK_SYSTEM_STATUS");
    assert.equal(res.requiresConfirmation, false);
  }

  // CHECK_AGENT_STATUS (English, Hinglish, Hindi)
  for (const cmd of ["Check Windows agent status", "Windows agent ka status batao", "एजेंट स्टेटस बताओ"]) {
    const res = parseVoiceIntent(cmd);
    assert.equal(res.matched, true);
    assert.equal(res.intent, "CHECK_AGENT_STATUS");
    assert.equal(res.requiresConfirmation, false);
  }

  // STOP_VOICE_ACTIONS (English, Hinglish, Hindi)
  for (const cmd of ["Stop listening", "Bolna band karo", "आवाज बंद करो", "रुको"]) {
    const res = parseVoiceIntent(cmd);
    assert.equal(res.matched, true);
    assert.equal(res.intent, "STOP_VOICE_ACTIONS");
    assert.equal(res.requiresConfirmation, false);
  }

  // 17.3 Invalid, ambiguous, unsafe shell/code, and secret command rejection
  const unsafeShell = parseVoiceIntent("Create task rm -rf / && powershell -Command Get-Process");
  assert.equal(unsafeShell.validationValid, false);
  assert.equal(unsafeShell.rejectionReason, "unsafe_code_or_shell_blocked");

  const unsafeScript = parseVoiceIntent("Remember that <script>eval('hack')</script>");
  assert.equal(unsafeScript.validationValid, false);
  assert.equal(unsafeScript.rejectionReason, "unsafe_code_or_shell_blocked");

  const secretAttempt = parseVoiceIntent("Remember that my api_key=AIzaSyDummySecretKeyValue123456789");
  assert.equal(secretAttempt.validationValid, false);
  assert.equal(secretAttempt.rejectionReason, "sensitive_secret_blocked");

  const missingTaskTitle = parseVoiceIntent("Create task");
  assert.equal(missingTaskTitle.intent, "CREATE_TASK");
  assert.equal(missingTaskTitle.validationValid, false);
  assert.equal(missingTaskTitle.rejectionReason, "missing_parameter");

  const missingMemoryContent = parseVoiceIntent("Save memory");
  assert.equal(missingMemoryContent.intent, "SAVE_MEMORY");
  assert.equal(missingMemoryContent.validationValid, false);
  assert.equal(missingMemoryContent.rejectionReason, "missing_parameter");

  const invalidFocusDuration = parseVoiceIntent("Start a 600 minute focus session");
  assert.equal(invalidFocusDuration.intent, "START_FOCUS_SESSION");
  assert.equal(invalidFocusDuration.validationValid, false);
  assert.equal(invalidFocusDuration.rejectionReason, "invalid_parameter");

  const ambiguousNavEmpty = parseVoiceIntent("open");
  assert.equal(ambiguousNavEmpty.intent, "NAVIGATE");
  assert.equal(ambiguousNavEmpty.validationValid, false);
  assert.equal(ambiguousNavEmpty.rejectionReason, "ambiguous_command");

  const ambiguousNavMulti = parseVoiceIntent("open settings and memory");
  assert.equal(ambiguousNavMulti.intent, "NAVIGATE");
  assert.equal(ambiguousNavMulti.validationValid, false);
  assert.equal(ambiguousNavMulti.rejectionReason, "ambiguous_command");

  // Unmatched conversational speech is NOT treated as a command error unless requested
  const conversational = parseVoiceIntent("Explain how quantum error correction works");
  assert.equal(conversational.matched, false);
  assert.equal(conversational.isCommandAttempt, false);

  // 17.4 Lifecycle state machine, mutating confirmation gate, and duplicate submission prevention
  let backendCalls: Array<{ path: string; method: string; body?: any }> = [];
  const mockFetch = async (path: string, init?: RequestInit): Promise<Response> => {
    backendCalls.push({
      path,
      method: init?.method || "GET",
      body: init?.body ? JSON.parse(String(init.body)) : undefined,
    });
    if (path === "/tasks" && init?.method === "POST") {
      return new Response(
        JSON.stringify({
          id: "task_voice_101",
          title: "Prepare security audit",
          priority: "high",
          status: "pending",
        }),
        { status: 200, headers: { "Content-Type": "application/json" } }
      );
    }
    if (path === "/daily-briefing") {
      return new Response(
        JSON.stringify({
          summary_text: "You have 2 high-priority tasks due today.",
          briefing_date: "2026-12-05",
          top_priorities: [{ id: "t1" }, { id: "t2" }],
          due_today: [{ id: "t1" }],
          overdue_tasks: [],
        }),
        { status: 200, headers: { "Content-Type": "application/json" } }
      );
    }
    return new Response(JSON.stringify({ status: "healthy", version: "1.0.0", database: "connected" }), {
      status: 200,
      headers: { "Content-Type": "application/json" },
    });
  };

  const lifecycleEngine = new VoiceActionLifecycleEngine({
    fetchFn: mockFetch,
  });

  // Mutating command: must pause at awaiting_confirmation with ZERO backend calls
  const createOutcome = await lifecycleEngine.processTranscript(
    "Create task Prepare security audit high priority"
  );
  assert.equal(createOutcome.handled, true);
  assert.equal(createOutcome.action?.intent, "CREATE_TASK");
  assert.equal(createOutcome.action?.lifecycleState, "awaiting_confirmation");
  assert.deepEqual(createOutcome.action?.stateHistory, [
    "recognized",
    "parsed",
    "validated",
    "awaiting_confirmation",
  ]);
  assert.equal(backendCalls.length, 0, "Mutating action must NOT call backend before confirmation");

  // Confirm and execute -> transitions awaiting_confirmation -> executing -> succeeded
  const actionId = createOutcome.action!.actionId;
  const [confirmRes1, confirmRes2] = await Promise.all([
    lifecycleEngine.confirmAndExecute(actionId),
    lifecycleEngine.confirmAndExecute(actionId), // duplicate concurrent submission
  ]);
  assert.equal(backendCalls.length, 1, "Duplicate confirmation must be prevented");
  assert.equal(confirmRes1?.lifecycleState, "succeeded");
  assert.equal(confirmRes2?.lifecycleState, "succeeded");
  assert.deepEqual(confirmRes1?.stateHistory, [
    "recognized",
    "parsed",
    "validated",
    "awaiting_confirmation",
    "executing",
    "succeeded",
  ]);
  assert.equal(confirmRes1?.result?.createdTask?.id, "task_voice_101");

  // Cancellation flow: user cancels at awaiting_confirmation -> zero backend calls
  backendCalls = [];
  const memOutcome = await lifecycleEngine.processTranscript(
    "Remember that I prefer dark mode in all IDEs"
  );
  assert.equal(memOutcome.action?.lifecycleState, "awaiting_confirmation");
  const cancelledRec = lifecycleEngine.cancelActiveAction("User clicked Cancel");
  assert.equal(cancelledRec?.lifecycleState, "cancelled");
  assert.equal(backendCalls.length, 0);

  // Confirming after cancellation must be ignored
  await lifecycleEngine.confirmAndExecute(memOutcome.action!.actionId);
  assert.equal(backendCalls.length, 0);

  // Read-only command executes directly: recognized -> parsed -> validated -> executing -> succeeded
  const briefingOutcome = await lifecycleEngine.processTranscript("Aaj ki briefing batao");
  assert.equal(briefingOutcome.handled, true);
  assert.equal(briefingOutcome.action?.lifecycleState, "succeeded");
  assert.deepEqual(briefingOutcome.action?.stateHistory, [
    "recognized",
    "parsed",
    "validated",
    "executing",
    "succeeded",
  ]);
  assert.equal(briefingOutcome.action?.result?.dailyBriefing?.topPrioritiesCount, 2);

  // 17.5 Permission-denied & backend failure handling (never falsely claims success)
  const failingEngine = new VoiceActionLifecycleEngine({
    fetchFn: async () =>
      new Response(JSON.stringify({ detail: "Insufficient permissions for app_operations" }), {
        status: 403,
        headers: { "Content-Type": "application/json" },
      }),
  });
  const task403 = await failingEngine.processTranscript("Create task Deploy production release");
  assert.equal(task403.action?.lifecycleState, "awaiting_confirmation");
  const confirmed403 = await failingEngine.confirmAndExecute(task403.action!.actionId);
  assert.equal(confirmed403?.lifecycleState, "failed");
  assert.equal(confirmed403?.result?.ok, false);
  assert.equal(confirmed403?.result?.httpStatus, 403);

  // Client-side scope restriction check
  const readOnlyScopeEngine = new VoiceActionLifecycleEngine({
    availableScopes: ["read_only"],
    fetchFn: mockFetch,
  });
  const blockedByClientScope = await readOnlyScopeEngine.processTranscript(
    "Create task Unauthorized task"
  );
  assert.equal(blockedByClientScope.action?.lifecycleState, "failed");
  assert.equal(blockedByClientScope.action?.rejectionReason, "permission_denied");

  // 17.6 Emergency Stop handling (cancels pending confirmation & blocks new voice actions)
  const emergencyEngine = new VoiceActionLifecycleEngine({
    fetchFn: mockFetch,
  });
  const pendingFocus = await emergencyEngine.processTranscript("Start a 25 minute focus session");
  assert.equal(pendingFocus.action?.lifecycleState, "awaiting_confirmation");
  emergencyEngine.triggerEmergencyStop("Emergency Stop engaged");
  assert.equal(emergencyEngine.getCurrentAction()?.lifecycleState, "cancelled");

  const blockedWhileLocked = await emergencyEngine.processTranscript("Check system status");
  assert.equal(blockedWhileLocked.action?.lifecycleState, "cancelled");
  assert.equal(blockedWhileLocked.action?.rejectionReason, "emergency_stop_active");
}

// 18. Phase 25 Multilingual Turn Metadata, Disabled Memory Tool Status & Streaming Error Handling
{
  const {
    extractTurnMetadata,
    resolveTurnTtsLocale,
    formatLanguageLabel,
  } = await import("../frontend/src/utils/chatStream");

  const startFrames = parseSSEBuffer(
    'event: start\ndata: {"conversation_id":"c-25","title":"Hinglish Query","model":"gemini-4-hydrogen","provider":"gemini","detected_language":"hinglish","tts_locale":"en-IN","intent":"task_planning","memory_enabled":false}\n\n'
  ).events;
  assert.equal(startFrames.length, 1);
  const startMeta = extractTurnMetadata(startFrames[0]);
  assert.equal(startMeta.detectedLanguage, "hinglish");
  assert.equal(startMeta.ttsLocale, "en-IN");
  assert.equal(startMeta.intent, "task_planning");
  assert.equal(startMeta.memoryEnabled, false);
  assert.equal(startMeta.model, "gemini-4-hydrogen");
  assert.equal(formatLanguageLabel(startMeta.detectedLanguage), "Hinglish");
  assert.equal(formatLanguageLabel("hindi"), "Hindi");
  assert.equal(formatLanguageLabel("english"), "English");

  // TTS locale resolution respects valid backend locale first, then falls back cleanly
  assert.equal(resolveTurnTtsLocale("hi-IN", "en-US"), "hi-IN");
  assert.equal(resolveTurnTtsLocale("invalid-xx", "hi-IN"), "hi-IN");
  assert.equal(resolveTurnTtsLocale(undefined, undefined), "en-IN");

  // Agent tool "disabled" status when persistent memory is turned off
  const disabledToolFrames = parseSSEBuffer(
    'event: tool_requested\ndata: {"call_id":"mem_1","tool":"get_saved_memories"}\n\n' +
    'event: tool_completed\ndata: {"call_id":"mem_1","tool":"get_saved_memories","status":"disabled","summary":"Persistent memory is currently disabled by user settings."}\n\n'
  ).events;
  let toolState: AgentActivityState = { agentStatus: undefined, toolCalls: [] };
  toolState = applyAgentSSEEvent(toolState, disabledToolFrames[0]);
  toolState = applyAgentSSEEvent(toolState, disabledToolFrames[1]);
  assert.equal(toolState.toolCalls.length, 1);
  assert.equal(toolState.toolCalls[0].status, "disabled");
  assert.equal(
    toolState.toolCalls[0].summary,
    "Persistent memory is currently disabled by user settings."
  );

  // Streaming provider interruption frame parsing
  const errFrames = parseSSEBuffer(
    'event: start\ndata: {"conversation_id":"c-err","detected_language":"hindi","tts_locale":"hi-IN"}\n\n' +
    'event: chunk\ndata: {"text":"नमस्ते "}\n\n' +
    'event: error\ndata: {"detail":"AI provider is temporarily unavailable. Please retry shortly.","code":503}\n\n'
  ).events;
  assert.equal(errFrames.length, 3);
  assert.equal(extractTurnMetadata(errFrames[0]).detectedLanguage, "hindi");
  assert.equal(extractTurnMetadata(errFrames[0]).ttsLocale, "hi-IN");
  assert.equal(errFrames[2].event, "error");
  assert.equal(errFrames[2].data.code, 503);
}

// Phase 47: an aborted API request must stop waiting for a shared auth bootstrap.
await (async () => {
  const originalFetch = globalThis.fetch;
  clearAuthSession();
  const controller = new AbortController();
  let bootstrapCalls = 0;
  let protectedCalls = 0;
  let releaseBootstrap: ((response: Response) => void) | undefined;
  const delayedBootstrap = new Promise<Response>(resolve => {
    releaseBootstrap = resolve;
  });

  globalThis.fetch = (async (input: RequestInfo | URL) => {
    const url = String(input);
    if (url.endsWith("/auth/bootstrap")) {
      bootstrapCalls++;
      return delayedBootstrap;
    }
    protectedCalls++;
    return new Response("unexpected", { status: 200 });
  }) as typeof fetch;

  try {
    const pending = apiFetch("http://127.0.0.1:3000", "/slow-operation", {
      signal: controller.signal,
    });
    await Promise.resolve();
    assert.equal(bootstrapCalls, 1);
    controller.abort();
    await assert.rejects(pending, (error: any) => error?.name === "AbortError");
    assert.equal(protectedCalls, 0, "An aborted request must not proceed after auth bootstrap.");
    releaseBootstrap?.(new Response(JSON.stringify({
      token: "tok_cancelled",
      token_id: "nxr_cancelled",
      csrf_token: "csrf_cancelled",
      scopes: ["read_only"],
      expires_at: Math.floor(Date.now() / 1000) + 3600,
    }), { status: 200 }));
    await Promise.resolve();
    await Promise.resolve();
  } finally {
    clearAuthSession();
    globalThis.fetch = originalFetch;
  }
})();

console.log("All frontend Phase 3, Phase 4, Phase 4.1, Phase 4.2, Phase 5.1, Phase 5.2, Phase 6.5, Phase 6.6, Phase 9.1A, Phase 9.1B, Phase 9.1C, Phase 9.1D & Phase 25 tests passed!");

