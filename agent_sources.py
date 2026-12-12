"""Incremental readers for built-in and custom Agent directories."""
import json
import os
import re
import sqlite3
from contextlib import closing
from copy import copy
from datetime import datetime
from pathlib import Path
from urllib.parse import unquote, urlparse

from monitor import Catalog, LogReader, brief


WORKBUDDY_REMINDER = re.compile(r"<system-reminder\b[^>]*>.*?(?:</system-reminder\s*>|\Z)",
                                re.DOTALL | re.IGNORECASE)
WORKBUDDY_QUERY = re.compile(r"<user_query\b[^>]*>(.*?)</user_query\s*>", re.DOTALL | re.IGNORECASE)
ANTIGRAVITY_REQUEST = re.compile(r"<USER_REQUEST\b[^>]*>(.*?)</USER_REQUEST\s*>", re.DOTALL | re.IGNORECASE)
ANTIGRAVITY_META = re.compile(
    r"<(?:ADDITIONAL_METADATA|USER_SETTINGS_CHANGE|SYSTEM_MESSAGE|MEMORY)\b[^>]*>.*?"
    r"(?:</(?:ADDITIONAL_METADATA|USER_SETTINGS_CHANGE|SYSTEM_MESSAGE|MEMORY)\s*>|\Z)",
    re.DOTALL | re.IGNORECASE,
)
CODEX_REQUEST = re.compile(r"(?im)^#{1,4}\s*(?:my request|我的请求)[：:]\s*")
CODEX_IMAGE = re.compile(r"<image\b[^>]*(?:/>|>.*?(?:</image\s*>|\Z))", re.DOTALL | re.IGNORECASE)
GREETING = re.compile(r"(?:你好|您好|在[吗么嘛]|在不在|嗨|哈[喽啰]|hi|hello|hey)[\s。！!？?～~.]*", re.I)

DATA_SOURCES = (
    ("deepseek", "DeepSeek", "DeepSeek Harness", "DSH_HOME", ".dsh"),
    ("claude", "Claude Code", "Claude Code", "CLAUDE_CONFIG_DIR", ".claude"),
    ("codex", "Codex", "Codex", "CODEX_HOME", ".codex"),
    ("workbuddy", "WorkBuddy", "WorkBuddy", "WORKBUDDY_HOME", ".workbuddy"),
    ("antigravity", "Antigravity", "Antigravity", "ANTIGRAVITY_HOME", ".gemini/antigravity"),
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
        normalized = re.sub(r"(\.\d{6})\d+", r"\1", value.strip().replace("Z", "+00:00"))
        return int(datetime.fromisoformat(normalized).timestamp() * 1000)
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


def clean_antigravity_request(text):
    requests = ANTIGRAVITY_REQUEST.findall(text)
    if requests:
        return "\n".join(part.strip() for part in requests if part.strip())
    return ANTIGRAVITY_META.sub("", text).strip()


def antigravity_cwd(workspace_uris):
    if not workspace_uris:
        return ""
    try:
        uris = json.loads(workspace_uris) if isinstance(workspace_uris, str) else workspace_uris
    except ValueError:
        return ""
    if not isinstance(uris, list):
        return ""
    for uri in uris:
        if not isinstance(uri, str) or not uri:
            continue
        if uri.startswith("file://"):
            path = unquote(urlparse(uri).path)
            if len(path) >= 3 and path[0] == "/" and path[2] == ":":
                path = path[1:]
            return path
        return uri
    return ""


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
    if row.agent not in ("WorkBuddy", "Codex", "Antigravity"):
        return detail
    if row.agent in ("WorkBuddy", "Antigravity") and GREETING.fullmatch(row.request):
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
    aliases = {"readfile": "read", "read_file": "read", "writefile": "write", "write_file": "write",
               "editfile": "edit", "edit_file": "edit", "multiedit": "edit",
               "shell_command": "bash", "exec_command": "bash", "run_command": "bash",
               "apply_patch": "edit", "request_user_input": "ask_user_question",
               "askuserquestion": "ask_user_question", "ask_question": "ask_user_question",
               "update_plan": "todo_write", "update_steps": "todo_write",
               "todowrite": "todo_write", "websearch": "web_search", "search_web": "web_search",
               "webfetch": "web_fetch", "grep_search": "grep", "find_by_name": "glob", "list_dir": "glob"}
    name = aliases.get(name.casefold(), name.casefold())
    if name == "todo_write":
        try:
            plan_args = json.loads(args) if isinstance(args, str) else args
        except ValueError:
            plan_args = None
        todos = (plan_args.get("todos") or plan_args.get("plan") or plan_args.get("steps")) if isinstance(plan_args, dict) else None
        if isinstance(todos, list):
            emit(row, when, "todo/write", todos=[
                {"content": item.get("content") or item.get("step") or item.get("title"),
                 "status": "completed" if item.get("status") == "done" else item.get("status")}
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


def decode_antigravity_args(raw_args):
    if not isinstance(raw_args, dict):
        return {}
    decoded = {}
    for key, value in raw_args.items():
        if isinstance(value, str):
            try:
                decoded[key] = json.loads(value)
            except ValueError:
                decoded[key] = value
        else:
            decoded[key] = value
    if "Path" in decoded and "file_path" not in decoded:
        decoded["file_path"] = decoded["Path"]
    if "toolSummary" in decoded and "description" not in decoded:
        decoded["description"] = decoded["toolSummary"]
    if "Role" in decoded and "description" not in decoded:
        decoded["description"] = f"调用子代理：{decoded['Role']}"
    return decoded


def antigravity(row, event, sid=""):
    when = milliseconds(event.get("created_at"))
    identify(row, "Antigravity", sid or event.get("conversation_id"), "", when)
    if not row.id:
        return
    kind = event.get("type")
    status = event.get("status")
    if kind == "USER_INPUT":
        parts = visible_parts(event.get("content"), clean_antigravity_request)
        if parts:
            emit(row, when, "turn/start")
            emit(row, when, "user/message", content=parts)
    elif kind == "PLANNER_RESPONSE":
        calls = [tc for tc in (event.get("tool_calls") or []) if isinstance(tc, dict)]
        text = event.get("content")
        parts = text_parts(text.strip()) if isinstance(text, str) and text.strip() else []
        if not row.active and (calls or parts):
            emit(row, when, "turn/start")
        # Previous tool calls have finished by the time the planner responds again.
        row.calls.clear()
        if parts:
            public_reply(row, when, parts)
        step = event.get("step_index", 0)
        for idx, tc in enumerate(calls):
            name = str(tc.get("name") or "工具")
            args = decode_antigravity_args(tc.get("args"))
            if name.casefold() == "update_focus":
                focus = brief(args.get("focus"), 80)
                if focus and row.active:
                    row.plan = focus
                    if not row.calls:
                        row.detail = focus
                        row.stamp = (when or row.stamp * 1000) / 1000
                continue
            tool(row, when, name, args, f"ag-{step}-{idx}")
        if not calls and parts and status == "DONE" and row.active:
            emit(row, when, "turn/end", reason="completed")
    elif kind == "GENERIC":
        if status == "DONE" and row.calls:
            content = event.get("content") or ""
            # Skip lightweight acknowledgement outputs from update_focus / update_steps.
            if isinstance(content, str) and content.rstrip().endswith("\nOK"):
                return
            call_id = next(iter(row.calls))
            failed = False
            if isinstance(content, str):
                code = re.search(r"Command exited with code (\d+)", content)
                failed = (code is not None and code.group(1) != "0") or content.lstrip().startswith("Error:")
            result(row, when, call_id, failed)
    elif kind == "ERROR_MESSAGE":
        err = str(event.get("error") or "")
        if not row.active:
            emit(row, when, "turn/start")
        if "attempt " in err.casefold():
            emit(row, when, "llm/retry")
        else:
            emit(row, when, "turn/end", reason="error")


def antigravity_sessions(home):
    path = home / "conversation_summaries.db"
    if not path.is_file():
        return {}
    with closing(sqlite3.connect(path.as_uri() + "?mode=ro", uri=True, timeout=.3)) as db:
        return {
            cid: (antigravity_cwd(uris), title or preview or "", status or "",
                  milliseconds(stamp), int(depth or 0), bool(killed))
            for cid, title, preview, uris, status, stamp, depth, killed in db.execute(
                "SELECT conversation_id, title, preview, workspace_uris, status, "
                "last_modified_time, nesting_depth, killed FROM conversation_summaries"
            )
        }


def workbuddy_sessions(home):
    path = home / "workbuddy.db"
    if not path.is_file():
        return {}
    with closing(sqlite3.connect(path.as_uri() + "?mode=ro", uri=True, timeout=.3)) as db:
        return {sid: (cwd, title, status, milliseconds(stamp))
                for sid, cwd, title, status, stamp in db.execute(
                    "SELECT id,cwd,coalesce(nullif(custom_title,''),title),status,"
                    "max(coalesce(updated_at,0),coalesce(last_activity_at,0)) FROM sessions WHERE deleted_at IS NULL")}


FORMATS = {"jsonl": "通用 JSONL", **{key: name for key, _, name, _, _ in DATA_SOURCES}}


def validate_custom(sources):
    names = {name.casefold() for _, agent, label, _, _ in DATA_SOURCES for name in (agent, label)}
    for name, kind, directory in sources:
        if not name or ":" in name or name.casefold() in names:
            raise ValueError("请为每个自定义 Agent 填写不同的名称，名称不能包含英文冒号。")
        if kind not in FORMATS or not directory:
            raise ValueError(f"请为 {name} 选择格式并填写数据目录。")
        data_path(directory)
        names.add(name.casefold())


def generic(row, event):
    """One JSONL file per session. A run after a terminal event starts a new turn."""
    state = str(event.get("status") or event.get("type")).lower()
    ends = {"completed": "completed", "done": "completed", "failed": "error",
            "error": "error", "aborted": "aborted", "stopped": "aborted"}
    if state not in ends and state not in ("start", "running", "run", "progress", "waiting"):
        return
    when = milliseconds(event.get("timestamp"))
    identify(row, "JSONL", "file", brief(event.get("cwd"), 512), when)
    row.title = brief(event.get("title"), 75) or row.title
    if state == "start" or (not row.active and (not row.turn or state not in ends)):
        emit(row, when, "turn/start")
    if event.get("request"):
        emit(row, when, "user/message", content=text_parts(event["request"]))
    row.phase = "等待答复" if state == "waiting" else "进行中"
    if state == "waiting":
        row.detail = "正在等待你的答复"
    message = brief(event.get("message") or event.get("text"), 380)
    if state in ends:
        row.public_update = message
        row.reply = brief(message)
        emit(row, when, "turn/end", reason=ends[state])
    elif message:
        public_reply(row, when, text_parts(message))
    row.stamp = when / 1000


class Source:
    def __init__(self, kind, root):
        self.kind, self.root = kind, root
        if kind == "deepseek":
            self.catalog = Catalog()
            return
        self.folder, self.pattern, self.adapter = {
            "claude": (root / "projects", "*/*.jsonl", claude),
            "codex": (root / "sessions", "*/*/*/rollout-*.jsonl", codex),
            "workbuddy": (root / "projects", "*/*", workbuddy),
            "antigravity": (root / "brain", "*/.system_generated/logs/transcript.jsonl", antigravity),
            "jsonl": (root, "**/*", generic),
        }[kind]
        self.readers = {}

    def scan(self):
        if self.kind == "deepseek":
            found, error = self.catalog.scan(self.root)
            return found, int(bool(error) and (self.root / 'sessions').is_dir())
        found = set()
        rows = {}
        failed = 0
        metadata, ag_metadata = {}, {}
        try:
            if self.kind == "workbuddy":
                metadata = workbuddy_sessions(self.root)
            elif self.kind == "antigravity":
                ag_metadata = antigravity_sessions(self.root)
        except (OSError, sqlite3.Error):
            failed += 1
        for path in self.folder.glob(self.pattern):
            if path.suffix.lower() not in (".jsonl", ".ndjson") or not path.is_file():
                continue
            found.add(path)
            if path not in self.readers:
                adapter = self.adapter
                if adapter is antigravity:
                    adapter = lambda row, ev, sid=path.parents[2].name: antigravity(row, ev, sid)
                self.readers[path] = LogReader(adapter)
            reader = self.readers[path]
            try:
                reader.update(path)
            except (OSError, ValueError, AttributeError, TypeError, OverflowError):
                self.readers.pop(path, None)
                failed += 1
                continue
            row = reader.session
            if self.kind == "jsonl" and row.id:
                row = copy(row)
                row.id = "JSONL:" + str(path.relative_to(self.root))
                row.cwd = row.cwd or str(path.parent)
                row.stamp = row.stamp or reader.revision[2] / 1e9
            if row.id and (row.id not in rows or row.stamp > rows[row.id].stamp):
                rows[row.id] = row
        for path in self.readers.keys() - found:
            del self.readers[path]
        for sid, (cwd, title, status, when) in metadata.items():
            key = "WorkBuddy:" + sid
            if key not in rows:
                continue
            row = rows[key] = copy(rows[key])
            row.calls = dict(row.calls)
            row.approvals = set(row.approvals)
            row.cwd = row.cwd or cwd
            row.title = brief(clean_workbuddy(title or ""), 75) or row.title
            if status in ("completed", "terminated", "error") and row.active and when >= row.stamp * 1000:
                emit(row, when, "turn/end", reason={
                    "completed": "completed", "terminated": "aborted", "error": "error"}[status])
        for cid, (cwd, title, status, when, depth, killed) in ag_metadata.items():
            key = "Antigravity:" + cid
            if key not in rows:
                continue
            row = rows[key] = copy(rows[key])
            row.calls = dict(row.calls)
            row.approvals = set(row.approvals)
            row.cwd = row.cwd or cwd
            row.title = brief(title, 75) or row.title
            row.depth = depth
            if killed and row.active:
                emit(row, when, "turn/end", reason="aborted")
            elif status == "CASCADE_RUN_STATUS_IDLE" and row.active and when >= row.stamp * 1000:
                emit(row, when, "turn/end", reason="completed")
            elif status == "CASCADE_RUN_STATUS_ERROR" and row.active:
                emit(row, when, "turn/end", reason="error")
            elif status == "CASCADE_RUN_STATUS_CANCELED" and row.active:
                emit(row, when, "turn/end", reason="aborted")
            elif status == "CASCADE_RUN_STATUS_WAITING_FOR_USER" and row.active and row.phase != "等待答复":
                row.phase = "等待确认"
                row.detail = "需要你在 Antigravity 确认后继续"
                row.stamp = max(row.stamp, when / 1000)
        return list(rows.values()), failed


class AgentCatalog:
    def __init__(self, directories=None, custom=()):
        roots = default_data_directories() if directories is None else directories
        self.sources = [(None, Source(key, roots[key])) for key, *_ in DATA_SOURCES]
        self.sources.extend((name, Source(kind, data_path(directory))) for name, kind, directory in custom)

    def scan(self):
        rows, failed = [], 0
        for name, source in self.sources:
            try:
                found, errors = source.scan()
                failed += errors
            except (ValueError, OSError, TypeError, AttributeError):
                failed += 1
                continue
            for row in found:
                row = copy(row)
                if name:
                    sid = row.id if source.kind == "deepseek" else row.id.partition(":")[2]
                    row.id, row.agent = f"{name}:{sid}", name
                rows.append(row)
        return rows, failed
