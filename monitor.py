"""Read the append-only session logs written by DeepSeek Harness."""
from __future__ import annotations

import json
import re
import time
from dataclasses import dataclass, field
from pathlib import PureWindowsPath

import zstandard


def brief(value, limit=54):
    if not isinstance(value, str):
        return ""
    line = " ".join(value.split()).strip()
    return line if len(line) <= limit else line[:limit - 1] + "…"


def leaf(value):
    return brief(PureWindowsPath(value).name, 36) if isinstance(value, str) and value else ""


def first_text(parts):
    if not isinstance(parts, list):
        return ""
    text = next((brief(p.get("text")) for p in parts
                 if isinstance(p, dict) and p.get("type") == "text" and p.get("text")), "")
    return "".join(re.split(r"(?<=[。！？!?])|(?<=\.)(?=\s)", text, maxsplit=2)[:2]).strip()


def context_text(parts, limit):
    if not isinstance(parts, list):
        return ""
    return brief(" ".join(p["text"] for p in parts if isinstance(p, dict)
                          and p.get("type") == "text" and isinstance(p.get("text"), str)), limit)


def tool_activity(name, arguments):
    try:
        args = json.loads(arguments) if isinstance(arguments, str) else arguments
    except ValueError:
        args = {}
    args = args if isinstance(args, dict) else {}
    desc = brief(args.get("description"), 48)
    target = leaf(args.get("file_path") or args.get("path"))
    verbs = {"read": "正在读取", "read_image": "正在查看", "write": "正在写入",
             "edit": "正在修改", "ops_replace": "正在修改",
             "ops_inspect_local_file": "正在检查", "glob": "正在查找文件",
             "ops_glob": "正在查找文件", "grep": "正在搜索", "ops_grep": "正在搜索"}
    if name in verbs:
        return verbs[name] + (" " + target if target else "文件" if name not in ("glob", "ops_glob") else "")
    if desc:
        return "正在执行：" + desc
    actions = {"pwsh": "正在运行 PowerShell 命令", "bash": "正在运行终端命令",
               "ops_bash": "正在运行终端命令", "web_search": "正在搜索网页",
               "web_fetch": "正在读取网页", "todo_write": "正在更新任务计划",
               "present": "正在整理交付文件", "skill": "正在加载技能",
               "ops_read_files": "正在读取项目文件", "ask_user_question": "正在等待你的答复"}
    return actions.get(name, "正在调用 " + brief(name, 35))


@dataclass
class Session:
    id: str = ""
    cwd: str = ""
    title: str = ""
    prompt: str = ""
    phase: str = "空闲"
    detail: str = "正在等待第一条任务记录"
    stamp: float = 0
    plan: str = ""
    progress: str = ""
    last_action: str = ""
    reply: str = ""
    turn: int = 0
    request: str = ""
    previous_request: str = ""
    public_update: str = ""
    recent: tuple[str, ...] = ()
    completed_steps: tuple[str, ...] = ()
    pending_step: str = ""
    depth: int = 0
    agent: str = "DeepSeek"
    calls: dict = field(default_factory=dict)
    approvals: set = field(default_factory=set)

    @property
    def project(self):
        return leaf(self.cwd) or self.cwd or "未命名项目"

    @property
    def label(self):
        return self.title or self.prompt or "未命名会话"

    @property
    def active(self):
        return self.phase in ("进行中", "等待确认", "等待答复", "正在重试")

    def display_phase(self, now):
        if self.phase in ("进行中", "正在重试") and now - self.stamp > 300:
            return "暂无新事件"
        return self.phase

    def describe(self, now):
        if self.display_phase(now) == "暂无新事件":
            return "最近记录：" + self.detail.removeprefix("最近记录：")
        return self.detail

    def summary_context(self, now):
        facts = {
            "状态": self.display_phase(now),
            "会话标题": self.title,
            "本轮用户要求": self.request,
            "上一条用户要求": self.previous_request,
            "当前计划步骤": self.plan or self.pending_step,
            "计划进度": self.progress,
            "计划中已完成的步骤": self.completed_steps,
            "最近公开进展或回复": self.public_update[:300],
            "最近操作与结果（从早到晚）": self.recent,
            "当前记录": self.describe(now),
        }
        return {key: value for key, value in facts.items() if value}

    def note(self, action):
        if action and (not self.recent or self.recent[-1] != action):
            self.recent = (*self.recent[-4:], action)

    def accept(self, event):
        kind = event.get("type")
        data = event.get("data") or {}
        if kind == "session":
            self.id = str(event.get("id") or "")
            self.cwd = event.get("cwd") or ""
            self.depth = event.get("delegationDepth") or 0
            self.stamp = (event.get("createdAt") or 0) / 1000
            return
        if kind == "session/title":
            self.title = brief(data.get("title"), 75)
            return
        if kind == "working-directory/change":
            self.cwd = data.get("cwd") or self.cwd
            return
        if kind == "turn/start":
            self.phase, self.detail = "进行中", "已开始处理这一轮任务"
            self.turn += 1
            self.public_update = self.pending_step = ""
            self.recent = self.completed_steps = ()
            self.last_action = self.reply = self.plan = self.progress = ""
            self.calls.clear()
            self.approvals.clear()
        elif kind == "user/message":
            if not self.prompt:
                self.prompt = first_text(data.get("content"))
            source = (data.get("source") or {}).get("kind")
            if source in (None, "user"):
                text = context_text(data.get("content"), 240)
                if text and text != self.request:
                    self.previous_request, self.request = self.request, text
            return
        elif kind == "turn/end":
            reason = data.get("reason") or {}
            end = reason.get("kind") if isinstance(reason, dict) else reason
            self.phase, self.detail = {
                "completed": ("本轮完成", self.reply or "这一轮任务已完成"),
                "error": ("出错", f"这一轮遇到错误，请到 {'Harness' if self.agent == 'DeepSeek' else self.agent} 查看详情"),
                "interrupted": ("已中断", "这一轮任务已中断"),
                "aborted": ("已停止", "这一轮任务已停止"),
            }.get(end, ("已结束", "这一轮任务已结束"))
            self.calls.clear()
            self.approvals.clear()
        elif not self.active:
            return
        elif kind == "todo/write":
            items = [x for x in data.get("todos", []) if isinstance(x, dict)]
            self.plan = next((brief(x.get("content"), 46) for x in items
                              if x.get("status") == "in_progress"), "")
            self.progress = f"{sum(x.get('status') == 'completed' for x in items)}/{len(items)} 步" if items else ""
            self.completed_steps = tuple(brief(x.get("content"), 70) for x in items
                                         if x.get("status") == "completed")[-3:]
            self.pending_step = next((brief(x.get("content"), 70) for x in items
                                      if x.get("status") == "pending"), "")
            if self.plan:
                self.detail = "当前步骤：" + self.plan
        elif kind == "approval/asked":
            self.approvals.add(data.get("id"))
            self.phase = "等待确认"
            self.detail = "需要你在 Harness 批准 " + brief(data.get("toolName") or "工具调用", 32)
        elif kind == "approval/decided":
            self.approvals.discard(data.get("id"))
            if not self.approvals:
                self.phase, self.detail = "进行中", "已收到审批结果，正在继续处理"
        elif self.approvals:
            return
        elif kind == "tool/call":
            name = data.get("name") or "工具"
            action = tool_activity(name, data.get("arguments"))
            self.calls[data.get("callId")] = (name, action)
            self.last_action = self.detail = action
            self.note(action)
            self.phase = "等待答复" if name == "ask_user_question" else "进行中"
        elif kind == "tool/result":
            msg = data.get("message") or {}
            _, action = self.calls.pop(msg.get("toolCallId"), ("", self.last_action))
            if action:
                outcome = "工具报告失败：" if msg.get("isError") else "工具已返回："
                self.note(outcome + action.removeprefix("正在"))
            if self.calls:
                name, self.detail = next(reversed(self.calls.values()))
                self.phase = "等待答复" if name == "ask_user_question" else "进行中"
            else:
                self.phase = "进行中"
                if msg.get("isError"):
                    self.detail = "上一步工具调用出错，正在处理结果"
                elif action:
                    self.detail = "已收到结果：" + action.removeprefix("正在").removeprefix("执行：")
        elif kind == "assistant/message":
            content = (data.get("message") or {}).get("content")
            public_text = first_text(content)
            self.reply = public_text
            if public_text:
                self.public_update = "\n".join(p["text"] for p in content if isinstance(p, dict)
                                               and p.get("type") == "text" and isinstance(p.get("text"), str))[:380]
            if public_text and not self.calls:
                self.detail = public_text
        elif kind == "llm/retry":
            self.phase, self.detail = "正在重试", "模型请求暂时失败，正在等待重试"
        elif kind in ("step/start", "llm/retry-started") and not self.calls:
            self.phase = "进行中"
            if self.plan:
                self.detail = "当前步骤：" + self.plan
            elif not self.last_action:
                self.detail = "正在分析任务，准备下一步操作"
            elif not self.detail.startswith("上一步工具调用出错"):
                self.detail = "正在分析上一步结果：" + self.last_action.removeprefix("正在").removeprefix("执行：")
        else:
            return
        self.stamp = (event.get("time") or self.stamp * 1000) / 1000


class LogReader:
    def __init__(self, adapter=None):
        self.adapter = adapter
        self.session = Session()
        self.offset = 0
        self.revision = None
        self.tail = b""
        self.line = bytearray()
        self.decoder = None

    def feed(self, block):
        parts = block.split(b"\n")
        self.line.extend(parts[0])
        if len(parts) == 1:
            return
        for raw in [self.line, *parts[1:-1]]:
            if raw.strip():
                event = json.loads(raw)
                if isinstance(event, dict):
                    if self.adapter:
                        self.adapter(self.session, event)
                    else:
                        self.session.accept(event)
        self.line = bytearray(parts[-1])

    def update(self, path):
        stat = path.stat()
        revision = (stat.st_ino, stat.st_size, stat.st_mtime_ns)
        if self.revision == revision:
            return
        with path.open("rb") as src:
            src.seek(max(0, self.offset - len(self.tail)))
            if (self.revision and (stat.st_ino != self.revision[0] or
                    stat.st_size <= self.offset or src.read(len(self.tail)) != self.tail)):
                self.__init__(self.adapter)
            src.seek(self.offset)
            while block := src.read(65536):
                self.offset += len(block)
                self.tail = (self.tail + block)[-64:]
                if path.suffix != ".zstd":
                    self.feed(block)
                    continue
                while block:
                    if self.decoder is None:
                        self.decoder = zstandard.ZstdDecompressor().decompressobj()
                    self.feed(self.decoder.decompress(block))
                    block = self.decoder.unused_data
                    if self.decoder.eof:
                        self.decoder = None
        self.revision = revision


class Catalog:
    def __init__(self):
        self.readers = {}

    def scan(self, home):
        folder = home / "sessions"
        if not folder.is_dir():
            self.readers.clear()
            return [], "没有找到会话目录，可在设置中选择 Harness 数据目录。"
        found = set()
        failed = 0
        sessions = {}
        for path in folder.glob("*/*/session*.jsonl*"):
            if path.suffix not in (".jsonl", ".zstd"):
                continue
            found.add(path)
            reader = self.readers.setdefault(path, LogReader())
            try:
                reader.update(path)
            except (OSError, ValueError, zstandard.ZstdError):
                self.readers.pop(path, None)
                failed += 1
                continue
            session = reader.session
            if session.id and (session.id not in sessions or sessions[session.id].stamp <= session.stamp):
                sessions[session.id] = session
        for path in self.readers.keys() - found:
            del self.readers[path]
        now = time.time()
        rows = sorted(sessions.values(), key=lambda s: (
            s.active and now - s.stamp <= 300, s.stamp), reverse=True)
        return rows, f"{failed} 个会话暂时无法读取" if failed else ""
