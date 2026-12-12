from pathlib import Path
import re
p = Path("app/main.py")
s = p.read_text(encoding="utf-8-sig")
if "import re\n" not in s:
    s = s.replace("import os\n", "import os\nimport re\n", 1)
helper = r'''
def save_explicit_memory(user_message: str):
    """Save only information explicitly marked for remembering."""
    trigger = re.search(
        r"याद\s*(?:रखना|रखो)|remember(?:\s+(?:this|that))?|save\s+this\s+to\s+memory",
        user_message,
        re.IGNORECASE
    )
    if not trigger:
        return None
    content = user_message[:trigger.start()].strip(" \n,.;:-")
    if not content:
        content = re.sub(
            r"^(?:कृपया\s*)?(?:इसे\s*)?याद\s*(?:रखना|रखो)\s*(?:कि)?\s*|^remember\s+(?:this|that)\s*[:,-]?\s*",
            "",
            user_message,
            flags=re.IGNORECASE
        ).strip()
    if not content:
        return None
    with db() as conn:
        existing = conn.execute(
            "SELECT id FROM memories WHERE lower(content)=lower(?) LIMIT 1",
            (content,)
        ).fetchone()
        if existing:
            return existing["id"]
        cursor = conn.execute(
            "INSERT INTO memories(content,created_at) VALUES(?,?)",
            (content, now_iso())
        )
        return cursor.lastrowid
'''
if "def save_explicit_memory(" not in s:
    marker = '@app.post("/chat")'
    if marker not in s:
        raise SystemExit("Chat route not found. No changes made.")
    s = s.replace(marker, helper + marker, 1)
needle = "    conversation_id = request.conversation_id or str(uuid.uuid4())"
replacement = '''    try:
        save_explicit_memory(user_message)
    except Exception:
        logger.exception("Explicit memory save failed")
    conversation_id = request.conversation_id or str(uuid.uuid4())'''
if "save_explicit_memory(user_message)" not in s:
    if needle not in s:
        raise SystemExit("Chat insertion point not found. No changes made.")
    s = s.replace(needle, replacement, 1)
p.write_text(s, encoding="utf-8")
print("SUCCESS: Explicit memory patch applied.")
