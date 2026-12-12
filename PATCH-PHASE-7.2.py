from pathlib import Path
path = Path("backend/app/task_intelligence.py")
source = path.read_text(encoding="utf-8")
def replace_once(old, new, label):
    global source
    count = source.count(old)
    if count != 1:
        raise RuntimeError(
            f"{label}: expected exactly 1 match, found {count}. No further patch applied."
        )
    source = source.replace(old, new, 1)
    print("[PATCHED]", label)
# 1. Add deterministic duration helper.
anchor = '''def validate_task_plan_payload(
    payload: dict[str, Any],
    max_tasks: int = MAX_TASKS_PER_PLAN,
) -> dict[str, Any]:
'''
helper = '''def _estimate_task_duration_minutes(action_type: Any, title: str, description: str) -> int:
    """Return a conservative duration estimate when an AI plan omits one."""
    action = str(action_type or "analysis").strip().lower()
    estimates = {
        "read_project": 15,
        "search_knowledge": 20,
        "web_research": 45,
        "generate_plan": 20,
        "draft_content": 45,
        "summarize": 20,
        "analysis": 30,
        "write_file": 60,
        "run_command": 15,
        "install_dependency": 20,
        "send_message": 10,
        "change_settings": 15,
        "delete_data": 10,
    }
    base = estimates.get(action, 30)
    text_length = len(str(title or "")) + len(str(description or ""))
    if text_length > 700:
        base += 15
    elif text_length > 350:
        base += 10
    return min(base, 120)
''' + anchor
replace_once(anchor, helper, "duration estimation helper")
# 2. Validate duration and priority_reason.
old = '''        est_min = raw_t.get("estimated_duration_minutes")
        if est_min is not None:
            if not isinstance(est_min, int) or est_min < 1 or est_min > 10080:
                raise TaskValidationError(f"Task '{t_key}' has invalid estimated_duration_minutes.")
'''
new = '''        est_min = raw_t.get("estimated_duration_minutes")
        if est_min is not None:
            if isinstance(est_min, bool) or not isinstance(est_min, int) or est_min < 1 or est_min > 10080:
                raise TaskValidationError(f"Task '{t_key}' has invalid estimated_duration_minutes.")
        else:
            est_min = _estimate_task_duration_minutes(
                raw_t.get("action_type"), t_title, t_desc
            )
        priority_reason = sanitize_task_text(
            str(raw_t.get("priority_reason") or ""), max_len=300
        )
        if not priority_reason:
            priority_reason = {
                "urgent": "Time-critical or blocking work should be handled immediately.",
                "high": "This task has significant impact on the stated goal.",
                "normal": "This task supports steady progress toward the goal.",
                "low": "This task is useful but can wait until higher-priority work is complete.",
            }[raw_priority]
'''
replace_once(old, new, "duration validation and priority reasoning")
old = '''                "estimated_duration_minutes": est_min,
                "verification_criteria": verif or f"Verify deliverable for '{t_title}' is complete.",
'''
new = '''                "estimated_duration_minutes": est_min,
                "priority_reason": priority_reason,
                "verification_criteria": verif or f"Verify deliverable for '{t_title}' is complete.",
'''
replace_once(old, new, "validated task output fields")
# 3. Add a dedicated daily-plan fallback before the software-build branch.
anchor = '''    # Case 2: Software / Website / App Build
'''
daily = '''    # Dedicated Daily Planner: exactly three actionable tasks.
    daily_markers = ("today", "for today", "daily plan", "today's plan", "todays plan")
    if any(marker in lower for marker in daily_markers):
        focus = goal[:100].rstrip()
        return {
            "goal": goal,
            "expected_outcome": "A realistic three-task plan for today with clear priorities and time estimates.",
            "tasks": [
                {
                    "key": "T1",
                    "phase": "Prioritization",
                    "title": "Identify today's most important outcome and required inputs",
                    "description": (
                        f"Review current commitments and define the single most valuable outcome "
                        f"to achieve today in relation to: {focus}. Note any missing information."
                    ),
                    "priority": "high",
                    "priority_reason": "Choosing a clear outcome prevents time being spent on low-impact work.",
                    "action_type": "analysis",
                    "depends_on": [],
                    "estimated_duration_minutes": 15,
                    "verification_criteria": "One measurable outcome and its required inputs are written down.",
                },
                {
                    "key": "T2",
                    "phase": "Focused Execution",
                    "title": f"Complete a focused work session for: {focus[:65]}",
                    "description": (
                        "Work on the highest-impact deliverable in one uninterrupted session. "
                        "Record the result and any blocker rather than switching between unrelated tasks."
                    ),
                    "priority": "urgent",
                    "priority_reason": "The main deliverable creates the greatest direct progress toward today's goal.",
                    "action_type": "draft_content",
                    "depends_on": ["T1"],
                    "estimated_duration_minutes": 90,
                    "verification_criteria": "A tangible deliverable or documented progress is produced.",
                },
                {
                    "key": "T3",
                    "phase": "Review",
                    "title": "Review today's progress and prepare the next action",
                    "description": (
                        "Check the completed work, record unfinished items and blockers, "
                        "and identify the next concrete step."
                    ),
                    "priority": "normal",
                    "priority_reason": "A short review makes progress measurable and prevents work from being lost.",
                    "action_type": "summarize",
                    "depends_on": ["T2"],
                    "estimated_duration_minutes": 20,
                    "verification_criteria": "Progress, blockers and the next action are recorded.",
                },
            ],
            "risks": [
                "Personal appointments and deadlines were not supplied and may affect the schedule.",
                "The main work session may need adjustment if an external blocker appears.",
            ],
            "missing_information": [
                "Personal commitments, fixed appointments and today's actual deadline were not provided."
            ],
            "verification_criteria": [
                "Exactly three actionable tasks are present.",
                "Every task has a duration and priority reason.",
                "The main work session produces a tangible result.",
            ],
        }
''' + anchor
replace_once(anchor, daily, "dedicated daily planner")
# 4. Improve Gemini prompt schema.
old = '''        "priority ('low'|'normal'|'high'|'urgent'), action_type ('read_project'|'search_knowledge'|'web_research'|"
        "'generate_plan'|'draft_content'|'summarize'|'analysis'|'write_file'|'run_command'|'install_dependency'|"
        "'send_message'|'change_settings'|'delete_data'), depends_on (list of prior task keys), "
        "verification_criteria).\\n"
'''
new = '''        "priority ('low'|'normal'|'high'|'urgent'), priority_reason (short explanation), "
        "estimated_duration_minutes (integer minutes), action_type ('read_project'|'search_knowledge'|'web_research'|"
        "'generate_plan'|'draft_content'|'summarize'|'analysis'|'write_file'|'run_command'|'install_dependency'|"
        "'send_message'|'change_settings'|'delete_data'), depends_on (list of prior task keys), "
        "verification_criteria).\\\\n"
'''
replace_once(old, new, "Gemini prompt task fields")
# 5. Retry transient Gemini service failures once.
old = '''    try:
        client = genai.Client(api_key=api_key, http_options=types.HttpOptions(timeout=25000))
        resp = client.models.generate_content(
            model=model_name,
            contents=prompt,
            config=types.GenerateContentConfig(
                response_mime_type="application/json",
                temperature=0.3,
                max_output_tokens=2048,
            ),
        )
        raw_text = (getattr(resp, "text", None) or "").strip()
        if not raw_text:
            return None
        # Strip accidental markdown fences
        if raw_text.startswith("```"):
            raw_text = re.sub(r"^```(?:json)?\\s*", "", raw_text)
            raw_text = re.sub(r"\\s*```$", "", raw_text)
        return json.loads(raw_text)
    except Exception as exc:
        logger.warning("Gemini plan generation unavailable, falling back to deterministic planner: %s", exc)
        return None
'''
new = '''    for attempt in range(2):
        try:
            client = genai.Client(
                api_key=api_key,
                http_options=types.HttpOptions(timeout=25000),
            )
            resp = client.models.generate_content(
                model=model_name,
                contents=prompt,
                config=types.GenerateContentConfig(
                    response_mime_type="application/json",
                    temperature=0.3,
                    max_output_tokens=2048,
                ),
            )
            raw_text = (getattr(resp, "text", None) or "").strip()
            if not raw_text:
                return None
            if raw_text.startswith("```"):
                raw_text = re.sub(r"^```(?:json)?\\s*", "", raw_text)
                raw_text = re.sub(r"\\s*```$", "", raw_text)
            return json.loads(raw_text)
        except Exception as exc:
            error_text = str(exc).upper()
            transient = any(
                marker in error_text
                for marker in (
                    "503", "429", "500", "502", "504",
                    "UNAVAILABLE", "RESOURCE_EXHAUSTED",
                    "INTERNAL", "DEADLINE_EXCEEDED",
                )
            )
            if transient and attempt == 0:
                logger.warning(
                    "Temporary Gemini plan-generation failure; retrying once: %s",
                    exc,
                )
                time.sleep(1.0)
                continue
            logger.warning(
                "Gemini plan generation unavailable, falling back to deterministic planner: %s",
                exc,
            )
            return None
    return None
'''
replace_once(old, new, "transient Gemini retry")
# Write only after all expected source patterns have matched.
path.write_text(source, encoding="utf-8")
print("\\nPhase 7.2 task intelligence patch applied.")
