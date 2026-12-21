#!/usr/bin/env python3
"""A small, strict YAML reader for DLC training plans.

The skill must be usable on hosts that only have the Python standard library.
This module intentionally supports the YAML subset used by the skill:

* block mappings and block sequences;
* plain, single-quoted and double-quoted scalars;
* literal (``|``) and folded (``>``) block scalars;
* one-line flow lists/mappings;
* comments and ``---`` document markers.

Anchors, aliases, tags, merge keys, multiple documents and tabs used for
indentation are rejected with a clear error instead of being silently
misinterpreted.  JSON files are valid input too.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any, List, Optional, Sequence, Tuple


class YamlSubsetError(ValueError):
    """Raised when a document uses YAML outside the supported subset."""


@dataclass(frozen=True)
class _Token:
    indent: int
    content: str
    raw_idx: int


_BLOCK_SCALAR_RE = re.compile(r"^[|>][+-]?$")
_INT_RE = re.compile(r"^[-+]?\d+$")
_FLOAT_RE = re.compile(
    r"^[-+]?(?:(?:\d+\.\d*)|(?:\.\d+)|(?:\d+(?:[eE][-+]?\d+))|(?:\d+\.\d*(?:[eE][-+]?\d+)))$"
)
_FORBIDDEN_TOP = ("&", "*", "!", "%", "@", "`")
_UNRESOLVED_PLACEHOLDER_RE = re.compile(r"^\s*<[^<>]+>\s*$")


def is_placeholder(value: Any) -> bool:
    """Return True for values that still look like template placeholders."""
    if not isinstance(value, str):
        return False
    text = value.strip()
    if not text:
        return False
    if _UNRESOLVED_PLACEHOLDER_RE.match(text):
        return True
    if "{{" in text and "}}" in text:
        return True
    return text.upper() in {"TODO", "TBD", "FIXME"}


def _strip_comment(line: str) -> str:
    """Remove an inline YAML comment while respecting quoted strings."""
    in_single = False
    in_double = False
    escaped = False
    skip_single = False
    for idx, char in enumerate(line):
        if in_double:
            if escaped:
                escaped = False
            elif char == "\\":
                escaped = True
            elif char == '"':
                in_double = False
            continue
        if in_single:
            if skip_single:
                skip_single = False
                continue
            if char == "'":
                # YAML escapes a quote by doubling it.
                if idx + 1 < len(line) and line[idx + 1] == "'":
                    skip_single = True
                    continue
                in_single = False
            continue
        if char == '"':
            in_double = True
        elif char == "'":
            in_single = True
        elif char == "#" and (idx == 0 or line[idx - 1].isspace()):
            return line[:idx]
    return line


def _check_leading_tabs(raw: str) -> None:
    idx = 0
    while idx < len(raw) and raw[idx] in " \t":
        if raw[idx] == "\t":
            raise YamlSubsetError("tab indentation is not supported; use spaces")
        idx += 1


def _tokenize(text: str) -> List[_Token]:
    raw_lines = text.replace("\r\n", "\n").replace("\r", "\n").split("\n")
    tokens: List[_Token] = []
    document_started = False
    document_ended = False
    for raw_idx, raw in enumerate(raw_lines):
        _check_leading_tabs(raw)
        stripped = raw.strip()
        if stripped == "---":
            if tokens:
                raise YamlSubsetError("multiple YAML documents are not supported")
            document_started = True
            continue
        if stripped == "...":
            document_ended = True
            continue
        if document_ended:
            if stripped and not stripped.startswith("#"):
                raise YamlSubsetError("content after document end marker is not supported")
            continue
        clean = _strip_comment(raw)
        if not clean.strip():
            continue
        indent = len(clean) - len(clean.lstrip(" "))
        tokens.append(_Token(indent, clean.strip(), raw_idx))
    return tokens


def _unquote_key(key: str) -> str:
    key = key.strip()
    if not key:
        raise YamlSubsetError("empty mapping key")
    if key.startswith(("&", "*", "!", "<<", "?")):
        raise YamlSubsetError(f"unsupported or unsafe mapping key: {key!r}")
    if key[0] in ("'", '"'):
        parsed = _parse_scalar(key)
        if not isinstance(parsed, str) or not parsed:
            raise YamlSubsetError(f"mapping key must be a non-empty string: {key!r}")
        return parsed
    return key


def _split_mapping_entry(content: str) -> Optional[Tuple[str, str]]:
    """Split ``key: value`` at a top-level colon."""
    in_single = False
    in_double = False
    escaped = False
    skip_single = False
    depth = 0
    for idx, char in enumerate(content):
        if in_double:
            if escaped:
                escaped = False
            elif char == "\\":
                escaped = True
            elif char == '"':
                in_double = False
            continue
        if in_single:
            if skip_single:
                skip_single = False
                continue
            if char == "'":
                if idx + 1 < len(content) and content[idx + 1] == "'":
                    skip_single = True
                    continue
                in_single = False
            continue
        if char == '"':
            in_double = True
        elif char == "'":
            in_single = True
        elif char in "[{":
            depth += 1
        elif char in "]}":
            depth = max(0, depth - 1)
        elif char == ":" and depth == 0:
            if idx + 1 == len(content) or content[idx + 1].isspace():
                key = _unquote_key(content[:idx].strip())
                rest = content[idx + 1 :].strip()
                return key, rest
    return None


def _split_flow_items(inner: str) -> List[str]:
    items: List[str] = []
    start = 0
    in_single = False
    in_double = False
    escaped = False
    skip_single = False
    depth = 0
    for idx, char in enumerate(inner):
        if in_double:
            if escaped:
                escaped = False
            elif char == "\\":
                escaped = True
            elif char == '"':
                in_double = False
            continue
        if in_single:
            if skip_single:
                skip_single = False
                continue
            if char == "'":
                if idx + 1 < len(inner) and inner[idx + 1] == "'":
                    skip_single = True
                    continue
                in_single = False
            continue
        if char == '"':
            in_double = True
        elif char == "'":
            in_single = True
        elif char in "[{":
            depth += 1
        elif char in "]}":
            if depth == 0:
                raise YamlSubsetError("unbalanced flow collection")
            depth -= 1
        elif char == "," and depth == 0:
            items.append(inner[start:idx])
            start = idx + 1
    if in_single or in_double:
        raise YamlSubsetError("unterminated quoted string in flow collection")
    if depth != 0:
        raise YamlSubsetError("unbalanced flow collection")
    tail = inner[start:]
    if tail.strip() or items:
        items.append(tail)
    return items


def _split_flow_pair(item: str) -> Tuple[str, str]:
    in_single = False
    in_double = False
    escaped = False
    skip_single = False
    depth = 0
    for idx, char in enumerate(item):
        if in_double:
            if escaped:
                escaped = False
            elif char == "\\":
                escaped = True
            elif char == '"':
                in_double = False
            continue
        if in_single:
            if skip_single:
                skip_single = False
                continue
            if char == "'":
                if idx + 1 < len(item) and item[idx + 1] == "'":
                    skip_single = True
                    continue
                in_single = False
            continue
        if char == '"':
            in_double = True
        elif char == "'":
            in_single = True
        elif char in "[{":
            depth += 1
        elif char in "]}":
            depth = max(0, depth - 1)
        elif char == ":" and depth == 0:
            return item[:idx].strip(), item[idx + 1 :].strip()
    raise YamlSubsetError(f"invalid flow mapping entry: {item!r}")


def _parse_scalar(text: str) -> Any:
    value = text.strip()
    if not value:
        return None
    if value[0] in _FORBIDDEN_TOP:
        raise YamlSubsetError(f"unsupported YAML feature in scalar: {value!r}")
    if value.startswith("'"):
        if len(value) < 2 or not value.endswith("'"):
            raise YamlSubsetError(f"unterminated single-quoted string: {value!r}")
        return value[1:-1].replace("''", "'")
    if value.startswith('"'):
        try:
            parsed = json.loads(value)
        except json.JSONDecodeError as exc:
            raise YamlSubsetError(f"invalid double-quoted string {value!r}: {exc}") from exc
        if not isinstance(parsed, str):
            raise YamlSubsetError(f"double-quoted value is not a string: {value!r}")
        return parsed
    if value.startswith("["):
        if not value.endswith("]"):
            raise YamlSubsetError(f"unclosed flow list: {value!r}")
        inner = value[1:-1].strip()
        if not inner:
            return []
        return [_parse_scalar(item.strip()) for item in _split_flow_items(inner)]
    if value.startswith("{"):
        if not value.endswith("}"):
            raise YamlSubsetError(f"unclosed flow mapping: {value!r}")
        inner = value[1:-1].strip()
        if not inner:
            return {}
        result = {}
        for item in _split_flow_items(inner):
            key_raw, val_raw = _split_flow_pair(item.strip())
            key = _unquote_key(key_raw)
            if key in result:
                raise YamlSubsetError(f"duplicate mapping key: {key!r}")
            result[key] = _parse_scalar(val_raw)
        return result
    lowered = value.lower()
    if lowered in {"null", "~"}:
        return None
    if lowered in {"true", "false"}:
        return lowered == "true"
    if _INT_RE.match(value):
        return int(value)
    if _FLOAT_RE.match(value):
        return float(value)
    return value


def _fold_block(lines: Sequence[str]) -> str:
    paragraphs: List[str] = []
    current: List[str] = []
    for line in lines:
        if not line.strip():
            if current:
                paragraphs.append(" ".join(current))
                current = []
            paragraphs.append("")
        else:
            current.append(line.strip())
    if current:
        paragraphs.append(" ".join(current))
    return "\n".join(paragraphs)


def _consume_block_scalar(
    raw_lines: Sequence[str],
    tokens: Sequence[_Token],
    token_idx: int,
    parent_indent: int,
    marker: str,
    start_raw_idx: int,
) -> Tuple[str, int]:
    collected: List[str] = []
    end_raw = start_raw_idx + 1
    while end_raw < len(raw_lines):
        line = raw_lines[end_raw]
        if not line.strip():
            collected.append("")
            end_raw += 1
            continue
        indent = len(line) - len(line.lstrip(" "))
        if indent <= parent_indent:
            break
        collected.append(line)
        end_raw += 1

    nonempty = [line for line in collected if line.strip()]
    if nonempty:
        min_indent = min(len(line) - len(line.lstrip(" ")) for line in nonempty)
        lines = [line[min_indent:] if line.strip() else "" for line in collected]
    else:
        lines = ["" for _ in collected]

    if marker.startswith("|"):
        text = "\n".join(lines)
    else:
        text = _fold_block(lines)

    chomp = marker[-1] if marker[-1] in "+-" else ""
    if chomp == "-":
        text = text.rstrip("\n")
    elif chomp == "+":
        text = text + "\n"
    else:
        text = text.rstrip("\n") + "\n"

    token_idx = token_idx
    while token_idx < len(tokens) and tokens[token_idx].raw_idx < end_raw:
        token_idx += 1
    return text, token_idx


def _parse_block(
    tokens: Sequence[_Token], raw_lines: Sequence[str], idx: int, indent: int
) -> Tuple[Any, int]:
    if tokens[idx].content == "-" or tokens[idx].content.startswith("- "):
        return _parse_sequence(tokens, raw_lines, idx, indent)
    return _parse_mapping(tokens, raw_lines, idx, indent)


def _parse_mapping(
    tokens: Sequence[_Token], raw_lines: Sequence[str], idx: int, indent: int
) -> Tuple[dict, int]:
    result: dict = {}
    while idx < len(tokens) and tokens[idx].indent == indent:
        content = tokens[idx].content
        if content == "-" or content.startswith("- "):
            break
        entry = _split_mapping_entry(content)
        if entry is None:
            raise YamlSubsetError(
                f"expected 'key: value' at line {tokens[idx].raw_idx + 1}: {content!r}"
            )
        key, rest = entry
        if key == "<<":
            raise YamlSubsetError("YAML merge keys are not supported")
        if key in result:
            raise YamlSubsetError(f"duplicate mapping key: {key!r}")
        current = tokens[idx]
        idx += 1
        if _BLOCK_SCALAR_RE.match(rest):
            value, idx = _consume_block_scalar(
                raw_lines, tokens, idx, indent, rest, current.raw_idx
            )
        elif rest:
            value = _parse_scalar(rest)
        else:
            if idx < len(tokens) and (
                tokens[idx].indent > indent
                or (
                    tokens[idx].indent == indent
                    and (tokens[idx].content == "-" or tokens[idx].content.startswith("- "))
                )
            ):
                child_indent = tokens[idx].indent
                if tokens[idx].content == "-" or tokens[idx].content.startswith("- "):
                    value, idx = _parse_sequence(tokens, raw_lines, idx, child_indent)
                else:
                    value, idx = _parse_mapping(tokens, raw_lines, idx, child_indent)
            else:
                value = None
        result[key] = value
    return result, idx


def _parse_sequence(
    tokens: Sequence[_Token], raw_lines: Sequence[str], idx: int, indent: int
) -> Tuple[list, int]:
    result: list = []
    while idx < len(tokens) and tokens[idx].indent == indent:
        content = tokens[idx].content
        if not (content == "-" or content.startswith("- ")):
            break
        rest = content[1:].lstrip()
        current = tokens[idx]
        idx += 1
        if _BLOCK_SCALAR_RE.match(rest):
            value, idx = _consume_block_scalar(
                raw_lines, tokens, idx, indent, rest, current.raw_idx
            )
        elif not rest:
            if idx < len(tokens) and tokens[idx].indent > indent:
                child_indent = tokens[idx].indent
                if tokens[idx].content == "-" or tokens[idx].content.startswith("- "):
                    value, idx = _parse_sequence(tokens, raw_lines, idx, child_indent)
                else:
                    value, idx = _parse_mapping(tokens, raw_lines, idx, child_indent)
            else:
                value = None
        else:
            entry = _split_mapping_entry(rest)
            if entry is not None:
                synthetic = [_Token(indent + 2, rest, current.raw_idx)] + list(tokens[idx:])
                value, consumed = _parse_mapping(synthetic, raw_lines, 0, indent + 2)
                idx += consumed - 1
            else:
                value = _parse_scalar(rest)
        result.append(value)
    return result, idx


def loads_yaml(text: str) -> Any:
    """Parse a YAML document from **text** using the supported subset."""
    if text.startswith("\ufeff"):
        text = text[1:]
    stripped = text.lstrip()
    if not stripped:
        return None
    if stripped.startswith(("{", "[")):
        try:
            return json.loads(stripped)
        except json.JSONDecodeError:
            # Fall through to the YAML parser for one-line flow documents.
            pass
    tokens = _tokenize(text)
    if not tokens:
        return None
    root_indent = tokens[0].indent
    if root_indent != 0:
        raise YamlSubsetError(
            f"top-level content must start at column 0 (line {tokens[0].raw_idx + 1})"
        )
    raw_lines = text.replace("\r\n", "\n").replace("\r", "\n").split("\n")
    value, idx = _parse_block(tokens, raw_lines, 0, root_indent)
    if idx != len(tokens):
        token = tokens[idx]
        raise YamlSubsetError(
            f"unexpected content at line {token.raw_idx + 1}: {token.content!r}"
        )
    return value


def load_yaml(path: str | Path) -> Any:
    """Load a YAML file using the supported subset."""
    file_path = Path(path)
    return loads_yaml(file_path.read_text(encoding="utf-8"))
