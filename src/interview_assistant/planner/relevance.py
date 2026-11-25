"""本地文本匹配与输入节选。弱匹配用于排序或提醒，不能断言语义无关。"""

import re

from interview_assistant.planner.schemas import Depth, PlanInputs, SnapshotQuestion

_TERMS = re.compile(r"[a-z0-9][a-z0-9+#.\-]*|[\u3400-\u9fff]+")
_COMMON = {"如何", "什么", "为什么", "以及", "中的", "使用", "可以", "技术", "回答", "项目", "题库", "项目经", "目经历"}


def terms(text: str) -> set[str]:
    result: set[str] = set()
    for token in _TERMS.findall(text.casefold()):
        if "\u3400" <= token[0] <= "\u9fff":
            result.update(token[i:i + 2] for i in range(len(token) - 1))
        elif len(token) >= 2:
            result.add(token.rstrip(".-"))
    return result - _COMMON


def focus_text(inputs: PlanInputs) -> str:
    return " ".join((inputs.direction, inputs.target_role))


LEVEL_DEPTH: dict[str, Depth] = {
    "entry": "foundation", "junior": "practice", "mid": "tradeoff", "senior": "operations",
}


def question_score(question: SnapshotQuestion, focus: set[str], depth: str | None) -> tuple[int, int]:
    title = len(focus & terms(question.question_text))
    metadata = len(focus & terms(" ".join([question.category, *question.tags])))
    levels = {
        "foundation": {"easy", "basic", "简单", "基础"},
        "practice": {"medium", "intermediate", "中等", "进阶"},
        "tradeoff": {"hard", "advanced", "困难", "高级"},
        "operations": {"hard", "advanced", "困难", "高级"},
    }
    return title + 2 * metadata, int(question.difficulty.casefold() in levels.get(depth or "", set()))


def excerpt(text: str, focus: set[str], byte_limit: int) -> str:
    """按相关窗口分配 UTF-8 字节预算，兼顾长段落的后半部分；不是模型精确分词数。"""
    raw = text.strip()
    if len(raw.encode()) <= byte_limit:
        return raw
    chunks = [
        match.group().strip() for match in re.finditer(r"[^。！？；\n]+[。！？；]?", raw)
        if match.group().strip()
    ]
    windows = [part[i:i + 180] for part in chunks for i in range(0, len(part), 180)] or [raw]
    ordered = sorted(range(len(windows)), key=lambda i: (-len(terms(windows[i]) & focus), i))
    selected: list[tuple[int, str]] = []
    left = byte_limit - 3
    for index in ordered:
        if left < 12:
            break
        piece = windows[index].encode()[:left].decode(errors="ignore").strip()
        if piece:
            selected.append((index, piece))
            left -= len(piece.encode()) + 3
    return "…".join(piece for _, piece in sorted(selected)) + "…" if selected else ""
