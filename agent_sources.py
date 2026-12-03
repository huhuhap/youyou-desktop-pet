"""Read local progress from Claude Code, Codex and WorkBuddy."""
import json
import os
import re
import sqlite3
from contextlib import closing
from copy import copy
from datetime import datetime
from pathlib import Path

from monitor import LogReader, brief


WORKBUDDY_REMINDER = re.compile(r"<system-reminder\b[^>]*>.*?(?:</system-reminder\s*>|\Z)",
                                re.DOTALL | re.IGNORECASE)
WORKBUDDY_QUERY = re.compile(r"<user_query\b[^>]*>(.*?)</user_query\s*>", re.DOTALL | re.IGNORECASE)
CODEX_REQUEST = re.compile(r"(?im)^#{1,4}\s*(?:my request|我的请求)[：:]\s*")
CODEX_IMAGE = re.compile(r"<image\b[^>]*(?:/>|>.*?(?:</image\s*>|\Z))", re.DOTALL | re.IGNORECASE)
GREETING = re.compile(r"(?:你好|您好|在[吗么嘛]|在不在|嗨|哈[喽啰]|hi|hello|hey)[\s。！!？?～~.]*", re.I)

DATA_SOURCES = (
    ("deepseek", "DeepSeek", "DeepSeek Harness", "DSH_HOME", ".dsh"),
    ("claude", "Claude Code", "Claude Code", "CLAUDE_CONFIG_DIR", ".claude"),
    ("codex", "Codex", "Codex", "CODEX_HOME", ".codex"),
    ("workbuddy", "WorkBuddy", "WorkBuddy", "WORKBUDDY_HOME", ".workbuddy"),
)


def data_path(value):
    return Path(os.path.expandvars(value)).expanduser().absolute()


def default_data_directories():
    return {key: data_path(os.environ.get(env) or str(Path.home() / folder))
            for key, _, _, env, folder in DATA_SOURCES}


def milliseconds(value):
    if isinstance(value, (int, float)):
        return value if value > 10**11 else int(value * 1000)
    try:
        return int(datetime.fromisoformat(value.replace("Z", "+00:00")).timestamp() * 1000)
    except (AttributeError, ValueError, OSError, OverflowError):
        return 0


def emit(row, when, kind, **fields):
    row.accept({"type": kind, "data": fields, "time": when})


def identify(row, agent, sid, cwd, when):
    if sid and not row.id:
        row.id = f"{agent}:{sid}"
        row.agent = agent
        row.stamp = when / 1000
    if cwd:
        row.cwd = cwd


def text_parts(content):
    if isinstance(content, str):
        return [{"type": "text", "text": content}]
    return [{"type": "text", "text": part.get("text")} for part in content or []
            if isinstance(part, dict) and part.get("type") in ("text", "input_text", "output_text")]


def clean_workbuddy(text):
    text = WORKBUDDY_REMINDER.sub("", text).strip()
    queries = WORKBUDDY_QUERY.findall(text)
    if queries:
        return "\n".join(query.strip() for query in queries)
    return re.sub(r"</?user_query\b[^>]*>", "", text, flags=re.I).strip()


def clean_codex_request(text):
    text = text.strip()
    if text.startswith("# Files mentioned by the user:"):
        heading = CODEX_REQUEST.search(text)
        text = text[heading.end():] if heading else ""
    if text.startswith(("# AGENTS.md instructions", "<environment_context>", "<permissions instructions>")):
        return ""
    return CODEX_IMAGE.sub("", text).strip()


def visible_parts(content, clean):
    text = "\n".join(part["text"] for part in text_parts(content) if isinstance(part["text"], str))
    cleaned = clean(text)
    return text_parts(cleaned) if cleaned else []


def request_message(row, when, content, clean):
    parts = visible_parts(content, clean)
    if parts:
        emit(row, when, "user/message", content=parts)


def local_progress(row, now):
    """Prefer the task and concrete status over transcript excerpts."""
    detail = row.describe(now)
    if row.agent not in ("WorkBuddy", "Codex"):
        return detail
    if row.agent == "WorkBuddy" and GREETING.fullmatch(row.request):
        return "已回应问候，等待你的任务。" if row.phase == "本轮完成" else "正在回应问候。"
    goal = re.split(r"[。！？!?\n]", row.request, maxsplit=1)[0].strip(" ：:")
    if row.phase == "本轮完成":
        if detail and detail != "这一轮任务已完成" and not detail.startswith(("好的", "收到", "你好", "在呢")):
            return detail
        return f"已就「{brief(goal, 27)}」给出回复。" if goal and row.reply else detail
    if not goal:
        return detail
    activity = detail.removeprefix("最近记录：")
    generic = ("正在调用", "正在运行终端命令", "正在分析任务", "已开始处理这一轮任务",
               "已收到结果：调用", "正在分析上一步结果：调用")
    if activity.startswith(generic):
        when = "最近在处理" if row.display_phase(now) == "暂无新事件" else "正在处理"
        return f"{when}「{brief(goal, 31)}」。"
    if row.phase in ("进行中", "等待确认", "等待答复") and not goal.startswith(detail) and goal not in detail:
        return f"{brief(goal, 19)}。{brief(detail, 26)}"
    return detail


def tool(row, when, name, args, call_id):
    if not row.active:
        emit(row, when, "turn/start")
    name = str(name or "工具")
    aliases = {"readfile": "read", "writefile": "write", "editfile": "edit",
               "multiedit": "edit", "shell_command": "bash", "exec_command": "bash",
               "apply_patch": "edit", "request_user_input": "ask_user_question",
               "askuserquestion": "ask_user_question", "update_plan": "todo_write",
               "todowrite": "todo_write", "websearch": "web_search", "webfetch": "web_fetch"}
    name = aliases.get(name.casefold(), name.casefold())
    if name == "todo_write":
        try:
            plan_args = json.loads(args) if isinstance(args, str) else args
        except ValueError:
            plan_args = None
        todos = (plan_args.get("todos") or plan_args.get("plan")) if isinstance(plan_args, dict) else None
        if isinstance(todos, list):
            emit(row, when, "todo/write", todos=[
                {"content": item.get("content") or item.get("step"), "status": item.get("status")}
                for item in todos if isinstance(item, dict)])
            return
    emit(row, when, "tool/call", name=name, arguments=args, callId=call_id)


def result(row, when, call_id, failed=False):
    if call_id in row.calls:
        emit(row, when, "tool/result", message={"toolCallId": call_id, "isError": failed})


def public_reply(row, when, parts):
    if parts and row.active:
        emit(row, when, "assistant/message", message={"content": parts})


def claude(row, event):
    if event.get("isSidechain"):
        return
    when = milliseconds(event.get("timestamp"))
    identify(row, "Claude Code", event.get("sessionId"), event.get("cwd"), when)
    if event.get("aiTitle") or event.get("customTitle"):
        row.title = brief(event.get("customTitle") or event.get("aiTitle"), 75)
    kind = event.get("type")
    if kind not in ("user", "assistant") or event.get("isMeta"):
        return
    message = event.get("message") or {}
    content = message.get("content") or []
    parts = text_parts(content)
    blocks = [p for p in content if isinstance(p, dict)] if isinstance(content, list) else []
    if kind == "user":
        returned = [p for p in blocks if p.get("type") == "tool_result"]
        for part in returned:
            result(row, when, part.get("tool_use_id"), part.get("is_error"))
        if returned or not parts or str(parts[0].get("text")).startswith(("<local-command-", "<system-reminder", "<command-name>")):
            return
        emit(row, when, "turn/start")
        emit(row, when, "user/message", content=parts)
    else:
        public_reply(row, when, parts)
        for part in blocks:
            if part.get("type") == "tool_use":
                tool(row, when, part.get("name"), part.get("input"), part.get("id"))
        stop = message.get("stop_reason")
        if row.active and stop in ("end_turn", "stop_sequence", "max_tokens", "refusal"):
            emit(row, when, "turn/end", reason="completed" if stop in ("end_turn", "stop_sequence") else "interrupted")


def codex(row, event):
    kind = event.get("type")
    p = event.get("payload") or {}
    when = milliseconds(event.get("timestamp"))
    tag = p.get("type")
    if kind == "session_meta":
        if isinstance(p.get("source"), dict) and "subagent" in p["source"]:
            return
        identify(row, "Codex", p.get("id") or p.get("session_id"), p.get("cwd"), when)
    if not row.id:
        return
    if kind == "turn_context" and p.get("cwd"):
        row.cwd = p["cwd"]
    elif kind == "event_msg":
        if tag in ("task_started", "turn_started"):
            emit(row, when, "turn/start")
        elif tag == "task_complete":
            public_reply(row, when, text_parts(p.get("last_agent_message")))
            emit(row, when, "turn/end", reason="completed")
        elif tag == "turn_aborted":
            emit(row, when, "turn/end", reason="aborted")
        elif tag == "user_message":
            request_message(row, when, p.get("message"), clean_codex_request)
        elif tag == "agent_message":
            public_reply(row, when, text_parts(p.get("message")))
    elif kind == "response_item":
        if tag in ("function_call", "custom_tool_call"):
            tool(row, when, p.get("name"), p.get("arguments"), p.get("call_id"))
        elif tag in ("function_call_output", "custom_tool_call_output"):
            result(row, when, p.get("call_id"), p.get("status") == "failed")
        elif tag == "message" and p.get("role") == "user" and row.active:
            request_message(row, when, p.get("content"), clean_codex_request)
        elif tag == "message" and p.get("role") == "assistant":
            public_reply(row, when, text_parts(p.get("content")))


def workbuddy(row, event):
    when = milliseconds(event.get("timestamp"))
    identify(row, "WorkBuddy", event.get("sessionId"), event.get("cwd"), when)
    kind = event.get("type")
    if kind == "ai-title":
        row.title = brief(clean_workbuddy(event.get("aiTitle") or ""), 75)
    elif kind == "message":
        parts = visible_parts(event.get("content"), clean_workbuddy)
        if event.get("role") == "user" and parts:
            emit(row, when, "turn/start")
            emit(row, when, "user/message", content=parts)
        elif event.get("role") == "assistant":
            public_reply(row, when, parts)
    elif kind == "function_call":
        tool(row, when, event.get("name"), event.get("arguments"), event.get("callId"))
    elif kind == "function_call_result":
        result(row, when, event.get("callId"), event.get("status") in ("failed", "error"))


def workbuddy_sessions(home):
    path = home / "workbuddy.db"
    if not path.is_file():
        return {}
    with closing(sqlite3.connect(path.as_uri() + "?mode=ro", uri=True, timeout=.3)) as db:
        return {sid: (cwd, title, status, milliseconds(stamp))
                for sid, cwd, title, status, stamp in db.execute(
                    "SELECT id,cwd,coalesce(nullif(custom_title,''),title),status,"
                    "max(coalesce(updated_at,0),coalesce(last_activity_at,0)) FROM sessions WHERE deleted_at IS NULL")}


class AgentCatalog:
    def __init__(self, directories=None):
        directories = directories if directories is not None else default_data_directories()
        self.workbuddy = directories["workbuddy"]
        self.sources = (
            (directories["claude"] / "projects", "*/*.jsonl", claude),
            (directories["codex"] / "sessions", "*/*/*/rollout-*.jsonl", codex),
            (self.workbuddy / "projects", "*/*", workbuddy),
        )
        self.readers = {}

    def scan(self):
        found = set()
        rows = {}
        failed = 0
        try:
            metadata = workbuddy_sessions(self.workbuddy)
        except (OSError, sqlite3.Error):
            metadata = {}
            failed += 1
        for folder, pattern, adapter in self.sources:
            for path in folder.expanduser().glob(pattern):
                if path.suffix not in (".jsonl", ".ndjson") or not path.is_file():
                    continue
                found.add(path)
                if path not in self.readers:
                    self.readers[path] = LogReader(adapter)
                reader = self.readers[path]
                try:
                    reader.update(path)
                except (OSError, ValueError):
                    self.readers.pop(path, None)
                    failed += 1
                    continue
                row = reader.session
                if row.id and (row.id not in rows or row.stamp > rows[row.id].stamp):
                    rows[row.id] = row
        for path in self.readers.keys() - found:
            del self.readers[path]
        for sid, (cwd, title, status, when) in metadata.items():
            key = "WorkBuddy:" + sid
            if key not in rows:
                continue
            row = rows[key] = copy(rows[key])
            row.cwd = row.cwd or cwd
            row.title = brief(clean_workbuddy(title or ""), 75) or row.title
            if status in ("completed", "terminated", "error") and row.active and when >= row.stamp * 1000:
                emit(row, when, "turn/end", reason={
                    "completed": "completed", "terminated": "aborted", "error": "error"}[status])
        return list(rows.values()), failed
