"""Short, self-contained copy for the progress cards."""
import re


ROUTINE = re.compile(r"^(?:新版|新版桌宠|更新后|桌宠)(?:已)?(?:正在运行|启动|上线|重启)"
                     r"|^(?:已在完整桌面|已重启桌宠|截图[里中]|你可以|\d+\s*项测试)"
                     r"|^(?:好的|收到|明白|本轮完成|任务已完成)$")


def plain_copy(text):
    text = re.sub(r"!?\[([^\]\n]+)\]\([^\n)]*\)", r"\1", text)
    text = re.sub(r"(?:^|\n|(?<=\s))\s*(?:[-+•]\s+|#{1,6}\s+|\d+[.)、]\s+)", "\n", text)
    return text.replace("**", "").replace("__", "").replace("`", "").strip()


def sentences(text):
    parts = re.split(r"\n+|(?<=[。！？!?])\s*|(?<=\.)\s+(?=[A-Z])", plain_copy(text))
    return [part.strip(" \t。！？，；;") for part in parts if part.strip(" \t。！？，；;")]


def as_sentence(text):
    text = " ".join(text.split()).strip(" ，、：:；;…")
    return text if not text or text.endswith(("。", "？", "！", ".", "?", "!")) else text + "。"


def shorter_forms(text):
    """Offer complete sentences and then complete clauses, longest first."""
    clauses = [part.strip() for part in re.split(r"[，,；;]", text) if part.strip()]
    if len(clauses) > 1:
        for count in range(len(clauses) - 1, 0, -1):
            yield as_sentence("，".join(clauses[:count]))


def local_options(row, body, phase):
    if row is None:
        yield " ".join(plain_copy(body).split())
        yield "请在设置中检查本地会话。"
        return
    if body in ("已回应问候，等待你的任务。", "正在回应问候。"):
        yield body
        return
    if phase == "本轮完成":
        report = sentences(row.public_update or body)
        outcomes = []
        for sentence in report:
            if ROUTINE.match(sentence):
                continue
            clauses = re.split(r"[，；]", sentence)
            useful = [clause for clause in clauses if not ROUTINE.match(clause.strip())]
            if useful:
                outcomes.append("，".join(useful))
        # A broad result comes first. Add one concrete detail when they fit together.
        if outcomes:
            lead = outcomes[0]
            if len(outcomes) > 1 and not lead.endswith("…"):
                yield as_sentence(lead) + as_sentence(outcomes[1])
            if not lead.endswith("…"):
                yield as_sentence(lead)
            yield from shorter_forms(lead)
            for outcome in outcomes[1:]:
                if not outcome.endswith("…"):
                    yield as_sentence(outcome)
    else:
        if "…" not in body:
            yield " ".join(plain_copy(body).split())
        if row.plan and phase == "进行中":
            yield as_sentence(row.plan)
            yield from shorter_forms(row.plan)
        for sentence in sentences(body):
            if not sentence.endswith("…"):
                yield as_sentence(sentence)
            yield from shorter_forms(sentence)
    goal = next(iter(sentences(row.request)), "")
    if goal and not goal.endswith("…"):
        if phase == "本轮完成" and row.reply:
            yield f"已回复「{goal}」。"
        elif phase == "进行中":
            yield f"正在处理「{goal}」。"
    yield {
        "本轮完成": "已完成本轮任务。",
        "进行中": "任务进行中。",
        "等待确认": "等待你确认后继续。",
        "等待答复": "等待你的答复。",
        "出错": "本轮遇到错误。",
        "暂无新事件": "暂时没有新的进展。",
        "正在重试": "正在等待重试。",
    }.get(phase, phase + "。")


def ai_options(text):
    for line in text.splitlines():
        line = " ".join(plain_copy(line).split())
        if line and "…" not in line:
            yield line
