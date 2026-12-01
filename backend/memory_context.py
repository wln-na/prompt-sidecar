"""Bounded retrieval over indexed project and global memory Markdown files."""

from __future__ import annotations

import os
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any
from urllib.parse import unquote, urldefrag, urlsplit


MAX_FILE_BYTES = 512 * 1024
MAX_INDEX_LINKS = 128
MAX_TOTAL_READ_BYTES = 2 * 1024 * 1024
MAX_SUMMARY_CHARS = 500
MAX_ITEMS = 3
MAX_RECENT_MESSAGES = 6
MAX_DRAFT_QUERY_CHARS = 12_000
MAX_MESSAGE_QUERY_CHARS = 12_000
INDEX_TRUNCATED_MESSAGE = "记忆索引链接达到上限，已截断"
SCAN_LIMIT_MESSAGE = "记忆扫描达到上限"
CJK = r"\u3400-\u4dbf\u4e00-\u9fff\uf900-\ufaff"
MARKDOWN_LINK = re.compile(r"(?<!!)\[([^\]]+)\]\(([^)\s]+)(?:\s+[\"'][^\"']*[\"'])?\)")
HEADING = re.compile(r"^(#{1,6})\s+(.+?)\s*#*\s*$")
LAST_VERIFIED = re.compile(
    r"(?im)^\s*(?:[-*]\s*)?(?:\*\*)?last_verified(?:\*\*)?\s*[:：]\s*([^\n]+)"
)
INFERRED = re.compile(
    r"(?i)\[inferred\]|\binferred\b|\bunverified\b|\bnot\s+verified\b|未验证|推断|假设|"
    r"confidence\s*[:：]\s*low|status\s*[:：]\s*inferred"
)
VERIFIED = re.compile(
    r"(?i)\[verified[^\]]*\]|\bverified(?:_in_session)?\b\s*[:：]?\s*(?:true|yes)?|"
    r"confidence\s*[:：]\s*high|status\s*[:：]\s*verified"
)
GENERIC_TERMS = frozenset("""
一个 一下 一些 这个 那个 什么 怎么 如何 以及 并且 而且 但是 因为
所以 如果 还是 就是 没有 不是 可能 应该 可以 需要 通过 关于 对于
这样 那样 这种 那种 目前 当前 现在 之后 之前 时候 时间 历史 相关
内容 问题 结果 信息 状态 工作 项目 文件 代码 配置 系统 平台 用户
助手 任务 会话 记忆 记录 蒸馏 总结 管理 处理 执行 实现 支持 提供
查看 显示 设置 使用 进行 帮我 我润 色汇 报记 记得 得好 时用 用好
好好 好说 报时
the and for with this that from into your you user project memory context
session agent prompt file files code test tests config configuration status
task tasks work working use using used need needs should can could would
please help about after before when where what how why all any one two new
old make change update check
""".split())


class MemoryPathError(ValueError):
    """An indexed memory path escaped its configured root."""


@dataclass(frozen=True)
class IndexLink:
    label: str
    relative: str
    anchor: str
    index_text: str
    order: int


@dataclass(frozen=True)
class MemorySection:
    title: str
    body: str
    slug: str


@dataclass(frozen=True)
class QuerySignals:
    draft_terms: frozenset[str]
    draft_phrases: frozenset[str]
    message_terms: frozenset[str]
    message_phrases: frozenset[str]


@dataclass
class RootSnapshot:
    status: str
    path: str
    message: str
    root: Path | None
    index_text: str = ""
    links: tuple[IndexLink, ...] = ()


def build_memory_context(
    project_space: dict[str, Any],
    draft: str,
    messages: list[dict[str, Any]] | None = None,
    *,
    recent_dialogue: list[dict[str, Any]] | None = None,
    global_root: Path | None = None,
) -> dict[str, Any]:
    """Return only indexed, bounded memory excerpts relevant to the draft."""
    project_root = _project_memory_root(project_space)
    project = _inspect_root(project_root)
    global_path = global_root or _global_memory_root()
    global_snapshot = _inspect_root(global_path)

    clean_draft = draft.strip() if isinstance(draft, str) else ""
    dialogue_users = _user_messages(recent_dialogue or [])
    query_messages = dialogue_users if dialogue_users else (messages or [])
    signals = _query_signals(clean_draft, query_messages)
    has_raw_query = bool(
        clean_draft
        or _recent_user_text(query_messages).strip()
    )
    project_items: list[dict[str, Any]] = []
    global_items: list[dict[str, Any]] = []
    has_signals = any((
        signals.draft_terms,
        signals.draft_phrases,
        signals.message_terms,
        signals.message_phrases,
    ))
    if has_raw_query and has_signals:
        project_items = _matching_items(project, signals, "project")
        if not project_items:
            global_items = _matching_items(global_snapshot, signals, "global")

    items = project_items[:MAX_ITEMS] if project_items else global_items[:MAX_ITEMS]
    fallback = bool(not project_items and (has_raw_query or project.status != "ready"))
    global_result = {
        "status": global_snapshot.status,
        "path": global_snapshot.path,
        "message": global_snapshot.message,
        "fallback": fallback,
    }
    project_result = {
        "status": project.status,
        "path": project.path,
        "message": project.message,
    }

    if items:
        status = "ready"
        message = f"已读取 {len(items)} 条与当前查询相关的索引记忆"
    elif not has_raw_query:
        status = _availability_status(project, global_snapshot)
        message = (
            "草稿为空，仅返回记忆可用性"
            if status == "ready"
            else _availability_message(project, global_snapshot)
        )
    else:
        status = _no_match_status(project, global_snapshot)
        message = "未找到与当前查询相关的索引记忆"

    return {
        "status": status,
        "project": project_result,
        "global": global_result,
        "items": items,
        "message": message,
    }


def _project_memory_root(project_space: dict[str, Any]) -> Path | None:
    project = project_space.get("project")
    if not isinstance(project, dict):
        return None
    root = project.get("root")
    if not isinstance(root, str) or not root.strip():
        return None
    try:
        return Path(root).expanduser().resolve(strict=True) / "memory"
    except (OSError, RuntimeError, ValueError):
        return None


def _global_memory_root() -> Path:
    configured = os.environ.get("PROMPT_SIDECAR_GLOBAL_MEMORY", "").strip()
    root = Path(configured).expanduser() if configured else Path.home() / ".agents" / "memory"
    try:
        return root.resolve(strict=False)
    except (OSError, RuntimeError, ValueError):
        return root.absolute()


def _inspect_root(root: Path | None) -> RootSnapshot:
    if root is None:
        return RootSnapshot("not_found", "", "未识别项目记忆根目录", None)
    path = str(root)
    try:
        if not root.exists():
            return RootSnapshot("not_found", path, "记忆根目录不存在", root)
        if not root.is_dir():
            return RootSnapshot("unavailable", path, "记忆根路径不是目录", root)
        index_path = root / "MEMORY.md"
        text = _read_secure_markdown(index_path, root)
    except MemoryPathError:
        return RootSnapshot("unavailable", path, "MEMORY.md 超出记忆根目录", root)
    except OSError as error:
        return RootSnapshot("unavailable", path, _bounded(str(error), 160), root)
    except (UnicodeError, ValueError) as error:
        return RootSnapshot("error", path, _bounded(str(error), 160), root)
    if text is None:
        return RootSnapshot("not_found", path, "未找到 MEMORY.md", root)
    links, truncated = _index_links(text)
    return RootSnapshot(
        "ready",
        path,
        INDEX_TRUNCATED_MESSAGE if truncated else "",
        root,
        text,
        tuple(links),
    )


def _read_secure_markdown(path: Path, root: Path) -> str | None:
    resolved = _secure_markdown_path(path, root)
    if resolved is None:
        return None
    size = resolved.stat().st_size
    if size > MAX_FILE_BYTES:
        raise ValueError("记忆文件超过读取上限")
    return resolved.read_text(encoding="utf-8")


def _secure_markdown_path(path: Path, root: Path) -> Path | None:
    if not path.exists():
        return None
    root_resolved = root.resolve(strict=True)
    resolved = path.resolve(strict=True)
    if not resolved.is_relative_to(root_resolved):
        raise MemoryPathError("Markdown path escaped its memory root")
    if not resolved.is_file() or resolved.suffix.lower() != ".md":
        raise ValueError("记忆路径不是 Markdown 文件")
    return resolved


def _index_links(text: str) -> tuple[list[IndexLink], bool]:
    links: list[IndexLink] = []
    order = 0
    for line in text.splitlines():
        for match in MARKDOWN_LINK.finditer(line):
            target = _index_target(match.group(2))
            if target is None:
                continue
            relative, anchor = target
            links.append(
                IndexLink(
                    label=_plain_text(match.group(1))[:160] or Path(relative).stem,
                    relative=relative,
                    anchor=anchor,
                    index_text=_plain_text(line),
                    order=order,
                )
            )
            order += 1
            if len(links) >= MAX_INDEX_LINKS:
                return links, True
    return links, False


def _index_target(target: str) -> tuple[str, str] | None:
    target = target.strip("<>")
    url, fragment = urldefrag(target)
    parsed = urlsplit(url)
    if parsed.scheme or parsed.netloc or parsed.query or not url:
        return None
    decoded = unquote(url).replace("\\", "/")
    path = Path(decoded)
    if path.is_absolute() or ".." in path.parts or path.suffix.lower() != ".md":
        return None
    if not path.parts or path.parts[0] not in {"notes", "topics"}:
        return None
    return path.as_posix(), unquote(fragment).strip()


def _matching_items(
    snapshot: RootSnapshot,
    signals: QuerySignals,
    scope: str,
) -> list[dict[str, Any]]:
    if snapshot.status != "ready" or snapshot.root is None:
        return []
    messages_are_primary = not signals.draft_terms and not signals.draft_phrases
    primary_terms = (
        signals.message_terms if messages_are_primary else signals.draft_terms
    )
    primary_phrases = (
        signals.message_phrases if messages_are_primary else signals.draft_phrases
    )
    auxiliary_terms = signals.message_terms if not messages_are_primary else frozenset()
    auxiliary_phrases = (
        signals.message_phrases if not messages_are_primary else frozenset()
    )
    if not primary_terms and not primary_phrases:
        return []

    matches: list[tuple[float, int, dict[str, Any]]] = []
    rejected: list[str] = []
    file_cache: dict[str, str | None] = {}
    seen: set[str] = set()
    total_read_bytes = 0
    scan_limited = False
    for link in snapshot.links:
        try:
            if link.relative not in file_cache:
                resolved = _secure_markdown_path(
                    snapshot.root / link.relative, snapshot.root
                )
                if resolved is None:
                    continue
                size = resolved.stat().st_size
                if size > MAX_FILE_BYTES:
                    raise ValueError("记忆文件超过读取上限")
                if total_read_bytes + size > MAX_TOTAL_READ_BYTES:
                    scan_limited = True
                    break
                file_cache[link.relative] = resolved.read_text(encoding="utf-8")
                total_read_bytes += size
            text = file_cache[link.relative]
        except MemoryPathError:
            rejected.append(link.relative)
            continue
        except (OSError, UnicodeError, ValueError):
            continue
        if not text:
            continue
        sections = _sections(text, link.anchor)
        preface = _file_preface(text)
        for section in sections:
            searchable = "\n".join((
                link.label, link.index_text, section.title, preface, section.body,
            ))
            text_terms = set(_effective_terms(searchable))
            primary_hits = sorted(text_terms & set(primary_terms))
            auxiliary_hits = sorted(text_terms & set(auxiliary_terms))
            primary_phrase_hits = _matched_phrases(searchable, primary_phrases)
            auxiliary_phrase_hits = _matched_phrases(searchable, auxiliary_phrases)
            if not primary_hits and not primary_phrase_hits:
                continue
            term_hits = set(primary_hits) | set(auxiliary_hits)
            phrase_hits = primary_phrase_hits + auxiliary_phrase_hits
            if not phrase_hits and len(term_hits) < 2:
                continue
            direct_text = "\n".join((link.label, link.index_text, section.title))
            direct_term_hits = set(_effective_terms(direct_text)) & term_hits
            direct_phrase_hits = [
                phrase for phrase in phrase_hits if phrase in direct_text.casefold()
            ]
            direct_hit = bool(direct_term_hits or direct_phrase_hits)
            source = link.relative + (f"#{link.anchor}" if link.anchor else "")
            if source in seen:
                continue
            seen.add(source)
            all_terms = set(primary_terms) | set(auxiliary_terms) | set(phrase_hits)
            item = {
                "name": _bounded(section.title or link.label, 160),
                "summary": _summary(section.body or section.title, all_terms),
                "scope": scope,
                "source": source,
                "last_verified": _last_verified(text),
                "reason": _match_reason(
                    primary_hits,
                    auxiliary_hits,
                    primary_phrase_hits,
                    auxiliary_phrase_hits,
                    messages_are_primary,
                ),
                "status": _item_status(
                    "\n".join((section.title, section.body)),
                    preface,
                    link.index_text,
                    text,
                ),
            }
            score = float(
                len(primary_hits) * 20
                + len(auxiliary_hits) * 5
                + len(primary_phrase_hits) * 25
                + len(auxiliary_phrase_hits) * 8
            )
            if direct_hit:
                score += 10
            if set(_effective_terms(link.index_text)) & direct_term_hits:
                score += 2
            if set(_effective_terms(section.title)) & direct_term_hits:
                score += 2
            if direct_phrase_hits:
                score += 5
            matches.append((-score, link.order, item))

    if rejected:
        note = "已拒绝越界索引：" + "、".join(rejected[:3])
        snapshot.message = "；".join(part for part in (snapshot.message, note) if part)
    if scan_limited:
        snapshot.message = "；".join(
            part for part in (snapshot.message, SCAN_LIMIT_MESSAGE) if part
        )
    matches.sort(key=lambda entry: (entry[0], entry[1]))
    return [item for _, _, item in matches[:MAX_ITEMS]]


def _query_signals(
    draft: str,
    messages: list[dict[str, Any]],
) -> QuerySignals:
    draft_terms = set(_effective_terms(draft[:MAX_DRAFT_QUERY_CHARS]))
    draft_phrases = set(_chinese_phrases(draft[:MAX_DRAFT_QUERY_CHARS]))
    message_text = _recent_user_text(messages)
    message_terms = set(_effective_terms(message_text[:MAX_MESSAGE_QUERY_CHARS]))
    message_phrases = set(_chinese_phrases(message_text[:MAX_MESSAGE_QUERY_CHARS]))
    return QuerySignals(
        frozenset(draft_terms),
        frozenset(draft_phrases),
        frozenset(message_terms - draft_terms),
        frozenset(message_phrases - draft_phrases),
    )


def _user_messages(messages: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return [
        message
        for message in messages
        if isinstance(message, dict)
        and str(message.get("role", "")).lower() == "user"
        and _message_text(message).strip()
    ]


def _recent_user_text(messages: list[dict[str, Any]]) -> str:
    parts: list[str] = []
    for message in _user_messages(messages)[-MAX_RECENT_MESSAGES:]:
        text = _message_text(message)
        if text:
            parts.append(text)
    return "\n".join(parts)


def _message_text(message: dict[str, Any]) -> str:
    value = message.get("text")
    if isinstance(value, str):
        return value
    content = message.get("content")
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        return " ".join(
            str(part.get("text", "")) for part in content if isinstance(part, dict)
        )
    return ""


def _terms(text: str) -> list[str]:
    lowered = text.casefold()
    terms: list[str] = []
    for match in re.finditer(r"[a-z0-9][a-z0-9_.:/-]*", lowered):
        term = match.group(0).strip(".:/-")
        if len(term) >= 2:
            terms.append(term)
    for run in re.findall(f"[{CJK}]+", lowered):
        terms.extend(run[index:index + 2] for index in range(max(0, len(run) - 1)))
    return list(dict.fromkeys(terms))


def _effective_terms(text: str) -> list[str]:
    return [term for term in _terms(text) if term not in GENERIC_TERMS]


def _chinese_phrases(text: str) -> list[str]:
    phrases: list[str] = []
    for run in re.findall(f"[{CJK}]+", text.casefold()):
        for index in range(max(0, len(run) - 2)):
            phrase = run[index:index + 3]
            pairs = (phrase[:2], phrase[1:])
            if len(run) == 3 or any(pair not in GENERIC_TERMS for pair in pairs):
                phrases.append(phrase)
    return list(dict.fromkeys(phrases))


def _matched_phrases(text: str, phrases: frozenset[str]) -> list[str]:
    lowered = text.casefold()
    return sorted(phrase for phrase in phrases if phrase in lowered)


def _match_reason(
    primary_hits: list[str],
    auxiliary_hits: list[str],
    primary_phrase_hits: list[str],
    auxiliary_phrase_hits: list[str],
    messages_are_primary: bool,
) -> str:
    parts = []
    if messages_are_primary:
        parts.append("近期对话命中：" + "、".join(primary_hits[:6]))
    elif primary_hits:
        parts.append("草稿命中：" + "、".join(primary_hits[:6]))
    if primary_phrase_hits:
        parts.append("连续短语：" + "、".join(primary_phrase_hits[:4]))
    if auxiliary_hits:
        parts.append("近期对话加分：" + "、".join(auxiliary_hits[:4]))
    if auxiliary_phrase_hits:
        parts.append("近期对话短语：" + "、".join(auxiliary_phrase_hits[:3]))
    return "；".join(parts)


def _sections(text: str, anchor: str) -> list[MemorySection]:
    lines = text.splitlines()
    headings: list[tuple[int, int, str]] = []
    for index, line in enumerate(lines):
        match = HEADING.match(line)
        if match:
            headings.append((index, len(match.group(1)), _plain_text(match.group(2))))
    if not headings:
        title = _plain_text(next((line for line in lines if line.strip()), Path("Memory").stem))
        return [MemorySection(title[:160] or "Memory", "\n".join(lines), _slug(title))]

    sections: list[MemorySection] = []
    for heading_index, (start, _, title) in enumerate(headings):
        end = headings[heading_index + 1][0] if heading_index + 1 < len(headings) else len(lines)
        body = "\n".join(lines[start + 1:end]).strip()
        sections.append(MemorySection(title, body, _slug(title)))
    anchor_key = anchor.casefold()
    if anchor_key:
        selected = [section for section in sections if section.slug == anchor_key]
        if selected:
            return selected
    return sections


def _file_preface(text: str) -> str:
    lines = text.splitlines()
    headings = [index for index, line in enumerate(lines) if HEADING.match(line)]
    if not headings:
        return ""
    first = headings[0]
    second = headings[1] if len(headings) > 1 else None
    if second is None:
        return ""
    return "\n".join(lines[first + 1:second]).strip()


def _slug(value: str) -> str:
    slug = re.sub(r"[^\w\u3400-\u4dbf\u4e00-\u9fff-]+", "-", value.casefold())
    return re.sub(r"-+", "-", slug).strip("-")


def _last_verified(text: str) -> str:
    match = LAST_VERIFIED.search(text)
    return _plain_text(match.group(1))[:60] if match else ""


def _item_status(body: str, preface: str, index_text: str, text: str) -> str:
    combined = "\n".join((preface, body, index_text))
    if INFERRED.search(combined):
        return "inferred"
    if _last_verified(text) or VERIFIED.search(combined):
        return "verified"
    return "inferred"


def _summary(text: str, query_terms: set[str]) -> str:
    cleaned = _plain_text(text)
    if len(cleaned) <= MAX_SUMMARY_CHARS:
        return cleaned
    lowered = cleaned.casefold()
    positions = [lowered.find(term) for term in query_terms if lowered.find(term) >= 0]
    center = min(positions) if positions else 0
    start = max(0, center - MAX_SUMMARY_CHARS // 3)
    end = min(len(cleaned), start + MAX_SUMMARY_CHARS)
    if end - start < MAX_SUMMARY_CHARS:
        start = max(0, end - MAX_SUMMARY_CHARS)
    excerpt = cleaned[start:end]
    if start:
        excerpt = "…" + excerpt[1:]
    if end < len(cleaned):
        excerpt = excerpt[:-1] + "…"
    return excerpt


def _plain_text(text: str) -> str:
    value = MARKDOWN_LINK.sub(lambda match: match.group(1), text)
    value = re.sub(r"(?m)^\s*(?:[-*+]\s*|\d+\.\s*|>+\s*)", "", value)
    value = re.sub(r"(?m)^\s*#{1,6}\s*", "", value)
    value = re.sub(r"(?im)^\s*(?:\*\*)?(?:last_verified|source_thread|captured_at|confidence)"
                   r"(?:\*\*)?\s*[:：].*$", "", value)
    value = re.sub(r"[`*_~]", "", value)
    return re.sub(r"\s+", " ", value).strip()


def _bounded(value: str, limit: int) -> str:
    value = _plain_text(value)
    return value if len(value) <= limit else value[:limit - 1] + "…"


def _availability_status(project: RootSnapshot, global_memory: RootSnapshot) -> str:
    statuses = {project.status, global_memory.status}
    if "ready" in statuses:
        return "ready"
    if "error" in statuses:
        return "error"
    if "unavailable" in statuses:
        return "unavailable"
    return "not_found"


def _no_match_status(project: RootSnapshot, global_memory: RootSnapshot) -> str:
    statuses = {project.status, global_memory.status}
    if "ready" in statuses:
        return "not_found"
    if "error" in statuses:
        return "error"
    if "unavailable" in statuses:
        return "unavailable"
    return "not_found"


def _availability_message(project: RootSnapshot, global_memory: RootSnapshot) -> str:
    if project.status != "not_found" and project.message:
        return project.message
    if global_memory.status != "not_found" and global_memory.message:
        return global_memory.message
    return "未找到可读取的项目或全局记忆索引"
