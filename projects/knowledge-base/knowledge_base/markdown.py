"""Render a small Markdown subset and collect wikilinks from it.

The renderer understands ATX headings, paragraphs, fenced code blocks,
unordered lists, inline code, emphasis, strong emphasis, ordinary links, and
wikilinks. Every other character, including raw HTML, is escaped and shown as
text. Inline code and fenced code blocks do not produce wikilinks. Image
syntax and ``![[embeds]]`` stay escaped text.
"""

from __future__ import annotations

import html
import re
from collections.abc import Callable, Iterable, Sequence
from dataclasses import dataclass

HEADING_RE = re.compile(r"^(#{1,6})[ \t]+(.+?)\s*$")
LIST_RE = re.compile(r"^[ \t]*[-*+][ \t]+(.*)$")
FENCE_RE = re.compile(r"^ {0,3}```(.*)$")
LINK_RE = re.compile(r"\[([^\]\n]+)\]\(([^)\n]+)\)")
TRAILING_HASHES_RE = re.compile(r"\s+#+\s*$")
LANGUAGE_RE = re.compile(r"[^A-Za-z0-9_+#.-]")


@dataclass(frozen=True, slots=True)
class Text:
    value: str


@dataclass(frozen=True, slots=True)
class CodeSpan:
    value: str


@dataclass(frozen=True, slots=True)
class Strong:
    inlines: tuple[Node, ...]


@dataclass(frozen=True, slots=True)
class Emphasis:
    inlines: tuple[Node, ...]


@dataclass(frozen=True, slots=True)
class Link:
    inlines: tuple[Node, ...]
    href: str


@dataclass(frozen=True, slots=True)
class WikiLink:
    target: str
    display: str


Node = Text | CodeSpan | Strong | Emphasis | Link | WikiLink
WikiRenderer = Callable[[WikiLink], str]


@dataclass(frozen=True, slots=True)
class Heading:
    level: int
    inlines: tuple[Node, ...]


@dataclass(frozen=True, slots=True)
class Paragraph:
    inlines: tuple[Node, ...]


@dataclass(frozen=True, slots=True)
class BulletList:
    items: tuple[tuple[Node, ...], ...]


@dataclass(frozen=True, slots=True)
class CodeBlock:
    language: str
    text: str


Block = Heading | Paragraph | BulletList | CodeBlock


def parse_note(text: str, fallback_title: str) -> tuple[str, list[tuple[str, str]]]:
    """Return ``(title, wikilinks)`` for a Markdown note.

    Each wikilink is ``(target, display)``. ``display`` is the alias when the
    link has one, otherwise the target text. Links inside code are omitted.
    The title is the plain text of the first ATX heading, or ``fallback_title``.
    """

    blocks = parse_blocks(text)
    title = first_heading_text(blocks)
    if title is None:
        title = fallback_title
    return title, wikilinks_in(blocks)


def render_markdown(text: str, wikilink: WikiRenderer | None = None) -> str:
    """Render ``text`` to an HTML fragment."""

    return render_blocks(parse_blocks(text), wikilink or default_wikilink)


def render_document(
    text: str,
    wikilink: WikiRenderer | None = None,
    *,
    fallback_title: str,
) -> tuple[str, str]:
    """Render a note body and return ``(html, title)``.

    When the note has no ATX heading, the HTML starts with an ``h1`` of
    ``fallback_title`` so the exported page still names itself.
    """

    blocks = parse_blocks(text)
    title = first_heading_text(blocks)
    renderer = wikilink or default_wikilink
    body = render_blocks(blocks, renderer)
    if title is None:
        title = fallback_title
        if fallback_title:
            heading = f"<h1>{html.escape(fallback_title)}</h1>"
            body = heading if not body else f"{heading}\n{body}"
    return body, title


def parse_blocks(text: str) -> list[Block]:
    """Parse ``text`` into blocks. Fenced code is not interpreted further."""

    lines = text.splitlines()
    blocks: list[Block] = []
    index = 0
    count = len(lines)
    while index < count:
        line = lines[index]
        if not line.strip():
            index += 1
            continue

        fence = FENCE_RE.match(line)
        if fence:
            language = _fence_language(fence.group(1))
            index += 1
            body: list[str] = []
            while index < count and FENCE_RE.match(lines[index]) is None:
                body.append(lines[index])
                index += 1
            if index < count:
                index += 1
            blocks.append(CodeBlock(language, "\n".join(body)))
            continue

        heading = HEADING_RE.match(line)
        if heading:
            raw = TRAILING_HASHES_RE.sub("", heading.group(2).strip())
            blocks.append(Heading(len(heading.group(1)), parse_inlines(raw)))
            index += 1
            continue

        if LIST_RE.match(line):
            items: list[tuple[Node, ...]] = []
            while index < count:
                item = LIST_RE.match(lines[index])
                if item is None:
                    break
                items.append(parse_inlines(item.group(1).strip()))
                index += 1
            blocks.append(BulletList(tuple(items)))
            continue

        paragraph: list[str] = []
        while index < count and lines[index].strip() and not _starts_block(lines[index]):
            paragraph.append(lines[index].strip())
            index += 1
        blocks.append(Paragraph(parse_inlines(" ".join(paragraph))))
    return blocks


def parse_inlines(text: str) -> tuple[Node, ...]:
    """Parse inline markup in a single block of text."""

    nodes: list[Node] = []
    start = 0
    index = 0
    length = len(text)

    def flush(to: int) -> None:
        nonlocal start
        if to > start:
            nodes.append(Text(text[start:to]))
        start = to

    while index < length:
        taken = _take_token(text, index)
        if taken is None:
            index += 1
            continue
        end, node = taken
        flush(index)
        nodes.append(node)
        index = end
        start = end
    flush(length)
    return tuple(nodes)


def render_blocks(blocks: Sequence[Block], wikilink: WikiRenderer) -> str:
    return "\n".join(render_block(block, wikilink) for block in blocks)


def render_block(block: Block, wikilink: WikiRenderer) -> str:
    if isinstance(block, Heading):
        inner = render_inlines(block.inlines, wikilink)
        return f"<h{block.level}>{inner}</h{block.level}>"
    if isinstance(block, Paragraph):
        return f"<p>{render_inlines(block.inlines, wikilink)}</p>"
    if isinstance(block, BulletList):
        items = "".join(
            f"<li>{render_inlines(item, wikilink)}</li>" for item in block.items
        )
        return f"<ul>{items}</ul>"
    if isinstance(block, CodeBlock):
        css = f' class="language-{block.language}"' if block.language else ""
        return f"<pre><code{css}>{html.escape(block.text)}</code></pre>"
    raise TypeError(f"Unknown block: {type(block)!r}")


def render_inlines(nodes: Sequence[Node], wikilink: WikiRenderer) -> str:
    return "".join(render_node(node, wikilink) for node in nodes)


def render_node(node: Node, wikilink: WikiRenderer) -> str:
    if isinstance(node, Text):
        return html.escape(node.value)
    if isinstance(node, CodeSpan):
        return f"<code>{html.escape(node.value)}</code>"
    if isinstance(node, Strong):
        return f"<strong>{render_inlines(node.inlines, wikilink)}</strong>"
    if isinstance(node, Emphasis):
        return f"<em>{render_inlines(node.inlines, wikilink)}</em>"
    if isinstance(node, Link):
        href = _clean_href(node.href)
        inner = render_inlines(node.inlines, wikilink)
        if not href:
            return inner
        return f'<a href="{html.escape(href, quote=True)}">{inner}</a>'
    if isinstance(node, WikiLink):
        return wikilink(node)
    raise TypeError(f"Unknown inline node: {type(node)!r}")


def default_wikilink(node: WikiLink) -> str:
    label = node.display or node.target or "[[ ]]"
    return f'<span class="wikilink">{html.escape(label)}</span>'


def first_heading_text(blocks: Sequence[Block]) -> str | None:
    """Plain text of the first non-empty ATX heading, ignoring code fences."""

    for block in blocks:
        if not isinstance(block, Heading):
            continue
        text = " ".join(plain_text(block.inlines).split())
        if text:
            return text
    return None


def plain_text(nodes: Sequence[Node]) -> str:
    parts: list[str] = []
    for node in nodes:
        if isinstance(node, Text):
            parts.append(node.value)
        elif isinstance(node, CodeSpan):
            parts.append(node.value)
        elif isinstance(node, WikiLink):
            parts.append(node.display)
        elif isinstance(node, (Strong, Emphasis, Link)):
            parts.append(plain_text(node.inlines))
    return "".join(parts)


def wikilinks_in(blocks: Sequence[Block]) -> list[tuple[str, str]]:
    found: list[tuple[str, str]] = []
    for block in blocks:
        if isinstance(block, (Heading, Paragraph)):
            found.extend(_pairs(iter_wikilinks(block.inlines)))
        elif isinstance(block, BulletList):
            for item in block.items:
                found.extend(_pairs(iter_wikilinks(item)))
    return found


def iter_wikilinks(nodes: Sequence[Node]) -> Iterable[WikiLink]:
    for node in nodes:
        if isinstance(node, WikiLink):
            yield node
        elif isinstance(node, (Strong, Emphasis, Link)):
            yield from iter_wikilinks(node.inlines)


def split_wikilink(inner: str) -> tuple[str, str]:
    """Split ``Page|alias`` into ``(target, display)``."""

    if "|" in inner:
        target, alias = inner.split("|", 1)
        target = target.strip()
        alias = alias.strip()
        return target, alias if alias else target
    target = inner.strip()
    return target, target


def _pairs(links: Iterable[WikiLink]) -> list[tuple[str, str]]:
    return [(link.target, link.display) for link in links]


def _starts_block(line: str) -> bool:
    return bool(FENCE_RE.match(line) or HEADING_RE.match(line) or LIST_RE.match(line))


def _fence_language(info: str) -> str:
    stripped = info.strip()
    if not stripped:
        return ""
    token = stripped.split()[0]
    return LANGUAGE_RE.sub("", token)


def _clean_href(href: str) -> str:
    cleaned = "".join(char for char in href if char >= " " and char != "\x7f")
    return cleaned.strip()


def _take_token(text: str, index: int) -> tuple[int, Node] | None:
    if text[index] == "`":
        return _match_code(text, index)
    if text.startswith("[[", index) and not _image_marker(text, index):
        return _match_wiki(text, index)
    if text[index] == "[":
        return _match_link(text, index)
    if text.startswith("**", index) or text.startswith("__", index):
        return _match_wrapped(text, index, text[index : index + 2], Strong)
    if text[index] == "*":
        return _match_star(text, index)
    if text[index] == "_":
        return _match_underscore(text, index)
    return None


def _image_marker(text: str, index: int) -> bool:
    return index > 0 and text[index - 1] == "!"


def _match_code(text: str, index: int) -> tuple[int, Node] | None:
    end = text.find("`", index + 1)
    if end == -1 or "\n" in text[index + 1 : end]:
        return None
    return end + 1, CodeSpan(text[index + 1 : end])


def _match_wiki(text: str, index: int) -> tuple[int, Node] | None:
    end = text.find("]]", index + 2)
    if end == -1 or "\n" in text[index + 2 : end]:
        return None
    target, display = split_wikilink(text[index + 2 : end])
    return end + 2, WikiLink(target, display)


def _match_link(text: str, index: int) -> tuple[int, Node] | None:
    if _image_marker(text, index):
        return None
    matched = LINK_RE.match(text, index)
    if matched is None or matched.start() != index:
        return None
    return matched.end(), Link(parse_inlines(matched.group(1)), matched.group(2))


def _match_wrapped(
    text: str,
    index: int,
    delimiter: str,
    factory: type[Strong] | type[Emphasis],
) -> tuple[int, Node] | None:
    if not text.startswith(delimiter, index):
        return None
    end = text.find(delimiter, index + len(delimiter))
    if end == -1 or end == index + len(delimiter):
        return None
    inner = text[index + len(delimiter) : end]
    if "\n" in inner or not inner.strip():
        return None
    return end + len(delimiter), factory(parse_inlines(inner))


def _match_star(text: str, index: int) -> tuple[int, Node] | None:
    if text.startswith("**", index):
        return None
    return _match_wrapped(text, index, "*", Emphasis)


def _match_underscore(text: str, index: int) -> tuple[int, Node] | None:
    if text.startswith("__", index):
        return None
    if index > 0 and text[index - 1].isalnum():
        return None
    end = text.find("_", index + 1)
    if end == -1 or end == index + 1:
        return None
    if end + 1 < len(text) and text[end + 1].isalnum():
        return None
    inner = text[index + 1 : end]
    if "\n" in inner or not inner.strip():
        return None
    return end + 1, Emphasis(parse_inlines(inner))
