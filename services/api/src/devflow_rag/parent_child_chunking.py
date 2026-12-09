"""Structure-aware, source-relative spans for the experimental hierarchy."""
from dataclasses import dataclass, asdict
from hashlib import sha256
import json
import re

from devflow_rag.knowledge import _sections

CONFIG_VERSION = "pc-markdown-v1"
FENCE = re.compile(r"^ {0,3}(`{3,}|~{3,})(.*)$")
ATX = re.compile(r"^ {0,3}(#{1,6})[ \t]+(.+?)\s*$")
SETEXT = re.compile(r"^ {0,3}(=+|-+)\s*$")
LIST = re.compile(r"^\s*(?:[-*+]|\d+[.)])\s+")
TABLE_DIVIDER = re.compile(r"^\s*\|?\s*:?-{3,}:?\s*(?:\|\s*:?-{3,}:?\s*)+\|?\s*$")


@dataclass(frozen=True)
class Profile:
    parent_max: int
    child_target: int
    child_max: int
    overlap: int
    minimum: int = 80
    embedding_heading: bool = True
    oversize: str = "lines_then_whitespace"

    def __post_init__(self):
        if not 32 <= self.minimum <= self.child_target <= self.child_max <= self.parent_max <= 8192:
            raise ValueError("Invalid chunk size profile")
        if not 0 <= self.overlap < self.minimum or self.oversize != "lines_then_whitespace":
            raise ValueError("Invalid overlap or oversize strategy")


PROFILES = {
    "pc-small": Profile(2048, 512, 640, 64),
    "pc-medium": Profile(4096, 1024, 1280, 79),
    "pc-large": Profile(6144, 1536, 1920, 79, minimum=96),
}


def fingerprint(value) -> str:
    return sha256(json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


def configuration(profile: Profile) -> dict:
    return {"algorithm": CONFIG_VERSION, "unit": "unicode_characters", **asdict(profile)}


@dataclass(frozen=True)
class Block:
    start: int
    end: int
    kind: str
    split: bool = False


@dataclass(frozen=True)
class Parent:
    page: int
    section: tuple[str, ...]
    span: Block
    children: tuple[Block, ...]


def pages(filename: str, raw: bytes) -> list[tuple[int, str]]:
    if filename.lower().endswith(".pdf"):
        return [(page, text) for _, page, text in _sections(filename, raw)]
    return [(0, raw.decode("utf-8").replace("\r\n", "\n").replace("\r", "\n"))]


def sections(text: str, *, markdown: bool) -> list[tuple[tuple[str, ...], list[Block]]]:
    lines = text.splitlines(keepends=True)
    offsets = [0]
    for line in lines:
        offsets.append(offsets[-1] + len(line))
    result = []
    hierarchy = []
    blocks = []

    def add(start, end, kind):
        blocks.append(Block(offsets[start], offsets[end - 1] + len(lines[end - 1].rstrip("\n\r")), kind))

    def heading(level, title):
        nonlocal blocks
        if blocks:
            result.append((tuple(value for _, value in hierarchy), blocks))
            blocks = []
        while hierarchy and hierarchy[-1][0] >= level:
            hierarchy.pop()
        hierarchy.append((level, title))

    i = 0
    if markdown and lines and lines[0].strip() == "---":
        close = next((j for j in range(1, len(lines)) if lines[j].strip() in {"---", "..."}), None)
        if close is not None:
            add(0, close + 1, "front_matter")
            i = close + 1
    while i < len(lines):
        line = lines[i]
        if not line.strip():
            i += 1
            continue
        start = i
        fence = FENCE.match(line) if markdown else None
        title = ATX.match(line) if markdown else None
        if fence:
            delimiter = fence[1]
            i += 1
            while i < len(lines):
                closing = FENCE.match(lines[i])
                i += 1
                if closing and closing[1][0] == delimiter[0] and len(closing[1]) >= len(delimiter) and not closing[2].strip():
                    break
            add(start, i, "code")
        elif title:
            heading(len(title[1]), re.sub(r"\s+#+$", "", title[2]))
            i += 1
            add(start, i, "heading")
        elif (markdown and i + 1 < len(lines) and SETEXT.fullmatch(lines[i + 1].rstrip("\r\n"))
              and not LIST.match(line) and not line.startswith((" ", "\t", "|"))):
            heading(1 if lines[i + 1].lstrip().startswith("=") else 2, line.strip())
            i += 2
            add(start, i, "heading")
        elif markdown and "|" in line and i + 1 < len(lines) and TABLE_DIVIDER.match(lines[i + 1]):
            i += 2
            while i < len(lines) and "|" in lines[i] and not FENCE.match(lines[i]):
                i += 1
            add(start, i, "table")
        elif markdown and LIST.match(line):
            i += 1
            while i < len(lines) and lines[i].strip() and (LIST.match(lines[i]) or lines[i].startswith(("  ", "\t"))):
                i += 1
            add(start, i, "list")
        elif markdown and line.startswith(("    ", "\t")):
            i += 1
            while i < len(lines) and lines[i].startswith(("    ", "\t")):
                i += 1
            add(start, i, "code")
        else:
            i += 1
            while i < len(lines) and lines[i].strip():
                if markdown and (ATX.match(lines[i]) or FENCE.match(lines[i]) or LIST.match(lines[i])):
                    break
                i += 1
            add(start, i, "paragraph")
    if blocks:
        result.append((tuple(value for _, value in hierarchy), blocks))
    return result


def split_block(text: str, block: Block, limit: int) -> list[Block]:
    if block.end - block.start <= limit:
        return [block]
    start = block.start
    chunks = []
    while block.end - start > limit:
        ceiling = start + limit
        floor = start + limit // 2
        boundary = text.rfind("\n", floor, ceiling)
        if boundary < 0:
            boundary = text.rfind(" ", floor, ceiling)
        end = boundary + 1 if boundary >= 0 else ceiling
        chunks.append(Block(start, end, block.kind, True))
        start = end
    chunks.append(Block(start, block.end, block.kind, True))
    return chunks


def groups(blocks: list[Block], target: int, maximum: int, minimum: int) -> list[list[Block]]:
    result: list[list[Block]] = []
    current: list[Block] = []
    for block in blocks:
        if current and (block.end - current[0].start > maximum or
                        (block.end - current[0].start > target and current[-1].end - current[0].start >= minimum)):
            result.append(current)
            current = []
        current.append(block)
    if current:
        if result and current[-1].end - current[0].start < minimum and current[-1].end - result[-1][0].start <= maximum:
            result[-1].extend(current)
        else:
            result.append(current)
    return result


def chunk_page(page: int, text: str, profile: Profile) -> list[Parent]:
    result = []
    for path, blocks in sections(text, markdown=page == 0):
        parent_parts = [part for block in blocks if block.kind != "front_matter"
                        for part in split_block(text, block, profile.parent_max)]
        for parent_group in groups(parent_parts, profile.parent_max, profile.parent_max, profile.minimum):
            child_parts = [part for block in parent_group for part in split_block(text, block, profile.child_max)]
            children = []
            previous = None
            for group in groups(child_parts, profile.child_target, profile.child_max, profile.minimum):
                start, end = group[0].start, group[-1].end
                if previous and previous.kind == "paragraph" and group[0].kind == "paragraph":
                    left = max(previous.start, start - profile.overlap, end - profile.child_max)
                    whitespace = re.search(r"\s+", text[left:previous.end]) if left < previous.end else None
                    if whitespace and left + whitespace.end() < previous.end:
                        start = left + whitespace.end()
                kinds = sorted({block.kind for block in group})
                children.append(Block(start, end, "+".join(kinds), any(block.split for block in group)))
                previous = group[-1]
            parent = Block(parent_group[0].start, parent_group[-1].end, "section", any(b.split for b in parent_group))
            result.append(Parent(page, path, parent, tuple(children)))
    return result


def embedding_text(excerpt: str, path: tuple[str, ...] | list[str], enabled: bool) -> str:
    return f"{' > '.join(path)[:256]}\n\n{excerpt}" if enabled and path else excerpt
