"""Generic KiCad 10 S-expression tokenizer, AST parser, query helpers, and serializer.

Python 3.9+ stdlib-only. Preserves the distinction between bare atoms (:class:`Symbol`)
and quoted strings (:class:`str`) so KiCad ``.kicad_sch``, ``.kicad_pcb``, ``.kicad_sym``,
and ``.net`` files round-trip losslessly.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Any


class SexpError(ValueError):
    """Raised on malformed S-expression input."""


class Symbol(str):
    """A bare (unquoted) S-expression atom such as ``kicad_sch``, ``yes``, or ``1.27``."""


if TYPE_CHECKING:
    SexpAtom = Symbol | str | int | float | bool
    SexpNode = list[Any] | SexpAtom


@dataclass(frozen=True)
class Token:
    """A single lexical token from an S-expression stream."""

    kind: str  # "LPAREN", "RPAREN", "STRING", "ATOM"
    value: str
    line: int
    col: int


_UNESCAPE_MAP = {
    "n": "\n",
    "r": "\r",
    "t": "\t",
    '"': '"',
    "\\": "\\",
}


def tokenize(text: str) -> list[Token]:
    """Tokenize KiCad S-expression text into a list of :class:`Token` objects."""
    tokens: list[Token] = []
    n = len(text)
    i = 0
    line = 1
    col = 1

    while i < n:
        ch = text[i]
        if ch in " \t\r\n":
            if ch == "\n":
                line += 1
                col = 1
            else:
                col += 1
            i += 1
            continue

        if ch == "(":
            tokens.append(Token("LPAREN", "(", line, col))
            i += 1
            col += 1
            continue

        if ch == ")":
            tokens.append(Token("RPAREN", ")", line, col))
            i += 1
            col += 1
            continue

        if ch == '"':
            start_line, start_col = line, col
            i += 1
            col += 1
            chars: list[str] = []
            closed = False
            while i < n:
                c = text[i]
                if c == "\\":
                    i += 1
                    col += 1
                    if i >= n:
                        raise SexpError(
                            f"Unterminated escape in string at line {start_line}, col {start_col}"
                        )
                    esc = text[i]
                    chars.append(_UNESCAPE_MAP.get(esc, esc))
                    if esc == "\n":
                        line += 1
                        col = 1
                    else:
                        col += 1
                    i += 1
                    continue
                if c == '"':
                    i += 1
                    col += 1
                    closed = True
                    break
                chars.append(c)
                if c == "\n":
                    line += 1
                    col = 1
                else:
                    col += 1
                i += 1
            if not closed:
                raise SexpError(
                    f"Unterminated string literal starting at line {start_line}, col {start_col}"
                )
            tokens.append(Token("STRING", "".join(chars), start_line, start_col))
            continue

        # Bare atom
        start_line, start_col = line, col
        start_i = i
        while i < n and text[i] not in ' \t\r\n()"':
            i += 1
            col += 1
        tokens.append(Token("ATOM", text[start_i:i], start_line, start_col))

    return tokens


def parse_all(text: str) -> list[list[Any]]:
    """Parse one or more top-level S-expressions from *text*."""
    tokens = tokenize(text)
    if not tokens:
        raise SexpError("Empty S-expression input")

    expressions: list[list[Any]] = []
    stack: list[list[Any]] = []

    for tok in tokens:
        if tok.kind == "LPAREN":
            new_list: list[Any] = []
            if stack:
                stack[-1].append(new_list)
            stack.append(new_list)
        elif tok.kind == "RPAREN":
            if not stack:
                raise SexpError(f"Unexpected ')' at line {tok.line}, col {tok.col}")
            completed = stack.pop()
            if not stack:
                expressions.append(completed)
        elif tok.kind == "STRING":
            if not stack:
                raise SexpError(
                    f"Unexpected top-level string at line {tok.line}, col {tok.col}"
                )
            stack[-1].append(tok.value)
        elif tok.kind == "ATOM":
            if not stack:
                raise SexpError(
                    f"Unexpected top-level atom {tok.value!r} at line {tok.line}, col {tok.col}"
                )
            stack[-1].append(Symbol(tok.value))

    if stack:
        raise SexpError("Unclosed '(' at end of S-expression input")
    return expressions


def parse(text: str) -> list[Any]:
    """Parse a single top-level S-expression from *text*."""
    expressions = parse_all(text)
    if len(expressions) != 1:
        raise SexpError(f"Expected 1 top-level S-expression, found {len(expressions)}")
    return expressions[0]


def _escape_string(value: str) -> str:
    escaped = (
        value.replace("\\", "\\\\")
        .replace('"', '\\"')
        .replace("\n", "\\n")
        .replace("\r", "\\r")
        .replace("\t", "\\t")
    )
    return f'"{escaped}"'


def _format_atom(value: Any, *, is_head: bool = False) -> str:
    if isinstance(value, Symbol):
        return str(value)
    if isinstance(value, bool):
        return "yes" if value else "no"
    if isinstance(value, (int, float)):
        return str(value)
    if isinstance(value, str):
        if is_head and value and not any(c in value for c in ' \t\r\n()"'):
            return value
        return _escape_string(value)
    return _escape_string(str(value))


def _has_child_list(node: Sequence[Any]) -> bool:
    return any(isinstance(item, list) for item in node)


def _dump_node(node: Any, level: int, indent: str) -> str:
    if not isinstance(node, list):
        return _format_atom(node)
    if not node:
        return "()"

    if not _has_child_list(node):
        parts = [_format_atom(node[0], is_head=True)]
        parts.extend(_format_atom(item) for item in node[1:])
        return "(" + " ".join(parts) + ")"

    # Compound node: emit head + leading scalar atoms on opening line, then indented children
    head_parts = [_format_atom(node[0], is_head=True)]
    idx = 1
    while idx < len(node) and not isinstance(node[idx], list):
        head_parts.append(_format_atom(node[idx]))
        idx += 1

    lines = ["(" + " ".join(head_parts)]
    child_prefix = indent * (level + 1)
    for item in node[idx:]:
        if isinstance(item, list):
            lines.append(child_prefix + _dump_node(item, level + 1, indent))
        else:
            lines.append(child_prefix + _format_atom(item))
    lines.append(indent * level + ")")
    return "\n".join(lines)


def dumps(node: list[Any], *, indent: str = "\t") -> str:
    """Serialize an S-expression AST back to clean KiCad-formatted text."""
    return _dump_node(node, 0, indent) + "\n"


def load_file(path: Path | str) -> list[Any]:
    """Read and parse a KiCad S-expression file."""
    return parse(Path(path).read_text(encoding="utf-8"))


def dump_file(node: list[Any], path: Path | str, *, indent: str = "\t") -> None:
    """Serialize and write an S-expression AST to *path*."""
    Path(path).write_text(dumps(node, indent=indent), encoding="utf-8")


# ---------------------------------------------------------------------------
# Query & mutation helpers
# ---------------------------------------------------------------------------


def is_tagged(node: Any, tag: str) -> bool:
    """Return True if *node* is a non-empty list whose head equals *tag*."""
    return isinstance(node, list) and len(node) > 0 and node[0] == tag


def find_all(node: Any, tag: str, *, recursive: bool = False) -> list[list[Any]]:
    """Find all child S-expression lists starting with *tag*."""
    if not isinstance(node, list):
        return []
    results: list[list[Any]] = []
    for child in node[1:]:
        if isinstance(child, list):
            if is_tagged(child, tag):
                results.append(child)
            if recursive:
                results.extend(find_all(child, tag, recursive=True))
    return results


def find_first(node: Any, tag: str, *, recursive: bool = False) -> list[Any] | None:
    """Return the first child S-expression list starting with *tag*, or None."""
    if not isinstance(node, list):
        return None
    for child in node[1:]:
        if isinstance(child, list):
            if is_tagged(child, tag):
                return child
            if recursive:
                found = find_first(child, tag, recursive=True)
                if found is not None:
                    return found
    return None


def atom(node: Any, tag: str, default: str | None = None) -> str | None:
    """Return the scalar value of a direct child ``(tag value)`` or *default*."""
    child = find_first(node, tag)
    if child is not None and len(child) >= 2 and not isinstance(child[1], list):
        return str(child[1])
    return default


def get_prop(node: Any, name: str, default: str | None = None) -> str | None:
    """Get a KiCad ``(property ...)`` value by *name*.

    Supports both schematic/PCB form ``(property "Name" "Value" ...)`` and
    netlist form ``(property (name "Name") (value "Value"))``.
    """
    for prop in find_all(node, "property"):
        # Form 1: (property "Name" "Value" ...)
        if (
            len(prop) >= 3
            and not isinstance(prop[1], list)
            and not isinstance(prop[2], list)
        ):
            if str(prop[1]) == name:
                return str(prop[2])
        # Form 2: (property (name "Name") (value "Value"))
        elif atom(prop, "name") == name:
            val = atom(prop, "value")
            return "" if val is None else val
    return default


def get_props(node: Any) -> dict[str, str]:
    """Return a dict of all ``(property ...)`` entries on *node*."""
    props: dict[str, str] = {}
    for prop in find_all(node, "property"):
        if (
            len(prop) >= 3
            and not isinstance(prop[1], list)
            and not isinstance(prop[2], list)
        ):
            props[str(prop[1])] = str(prop[2])
        else:
            k = atom(prop, "name")
            if k is not None:
                v = atom(prop, "value")
                props[k] = "" if v is None else v
    return props


def set_prop(node: Any, name: str, value: str) -> bool:
    """Update an existing ``(property "<name>" "<old>" ...)`` in place.

    Returns True if the property was found and updated, False otherwise.
    """
    for prop in find_all(node, "property"):
        if (
            len(prop) >= 3
            and not isinstance(prop[1], list)
            and not isinstance(prop[2], list)
        ):
            if str(prop[1]) == name:
                prop[2] = value
                return True
        elif atom(prop, "name") == name:
            val_node = find_first(prop, "value")
            if val_node is not None and len(val_node) >= 2:
                val_node[1] = value
                return True
    return False


def as_float(val: Any, default: float | None = None) -> float | None:
    """Safely convert an S-expression atom to float."""
    if val is None or isinstance(val, list):
        return default
    try:
        return float(val)
    except (TypeError, ValueError):
        return default


def as_int(val: Any, default: int | None = None) -> int | None:
    """Safely convert an S-expression atom to int."""
    if val is None or isinstance(val, list):
        return default
    try:
        return int(val)
    except (TypeError, ValueError):
        return default
