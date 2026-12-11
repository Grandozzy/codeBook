"""Python files, read with tree-sitter."""

from __future__ import annotations

from collections.abc import Iterator
from functools import lru_cache

import tree_sitter_python as _py
from tree_sitter import Language, Node, Parser

from ..models import Branch, FileInfo, Import, Metrics, Unit
from .common import clean_comment, collapse, sha

CONTROL = {"if_statement", "for_statement", "while_statement", "try_statement", "except_clause", "match_statement", "with_statement"}


@lru_cache(maxsize=1)
def _parser() -> Parser:
    return Parser(Language(_py.language()))


def _text(src: bytes, node: Node | None) -> str:
    return "" if node is None else src[node.start_byte : node.end_byte].decode("utf-8", "replace")


def _measure(node: Node, src: bytes) -> tuple[Metrics, list[str], list[Branch]]:
    calls: list[str] = []
    seen: set[str] = set()
    branches: list[Branch] = []
    decisions = 0
    max_nesting = 0
    stack: list[tuple[Node, int]] = [(node, 0)]
    while stack:
        current, depth = stack.pop()
        kind = current.type
        line = current.start_point.row + 1
        child_depth = depth
        if kind in CONTROL:
            child_depth = depth + 1
            max_nesting = max(max_nesting, child_depth)
        if kind in {"if_statement", "elif_clause"}:
            decisions += 1
            branches.append(Branch("if", line))
        elif kind == "else_clause":
            branches.append(Branch("else", line))
        elif kind in {"for_statement", "while_statement", "for_in_clause"}:
            decisions += 1
            branches.append(Branch("loop", line))
        elif kind == "try_statement":
            branches.append(Branch("try", line))
        elif kind == "except_clause":
            decisions += 1
            branches.append(Branch("catch", line))
        elif kind == "raise_statement":
            branches.append(Branch("throw", line))
        elif kind == "return_statement":
            branches.append(Branch("return", line))
        elif kind == "conditional_expression":
            decisions += 1
            branches.append(Branch("ternary", line))
        elif kind == "boolean_operator":
            decisions += 1
            branches.append(Branch("logical", line))
        elif kind == "case_clause":
            decisions += 1
            branches.append(Branch("case", line))
        elif kind == "call":
            name = collapse(_text(src, current.child_by_field_name("function")), 70).replace(" ", "")
            if name and name not in seen and len(calls) < 80:
                seen.add(name)
                calls.append(name)
        for child in reversed(current.children):
            stack.append((child, child_depth))
    metrics = Metrics(loc=node.end_point.row - node.start_point.row + 1, cyclomatic=1 + decisions, max_nesting=max_nesting, calls=len(calls), branches=len(branches))
    return metrics, calls, branches


def _docstring(body: Node | None, src: bytes) -> str:
    if body is None or not body.named_children:
        return ""
    first = body.named_children[0]
    if first.type == "expression_statement" and first.named_children and first.named_children[0].type == "string":
        return clean_comment(_text(src, first.named_children[0]).strip("'\" \n"))
    return ""


def _functions(path: str, node: Node, outer: Node, src: bytes, prefix: str, in_class: bool) -> Iterator[Unit]:
    name = _text(src, node.child_by_field_name("name"))
    qualified = f"{prefix}.{name}" if prefix else name
    body = node.child_by_field_name("body")
    metrics, calls, branches = _measure(node, src)
    params_node = node.child_by_field_name("parameters")
    params = [collapse(_text(src, p), 60) for p in (params_node.named_children if params_node else []) if p.type != "comment"]
    metrics.params = len(params)
    metrics.loc = outer.end_point.row - outer.start_point.row + 1
    head = src[outer.start_byte : (body.start_byte if body is not None else outer.end_byte)].decode("utf-8", "replace")
    unit = Unit(
        id=f"{path}::{qualified}", path=path, kind="method" if in_class else "function", name=qualified,
        start_line=outer.start_point.row + 1, end_line=outer.end_point.row + 1, source=_text(src, outer),
        signature=collapse(head.rstrip().rstrip(":"), 240), exported=not name.startswith("_") and not in_class,
        params=params, calls=calls, branches=branches, metrics=metrics, doc=_docstring(body, src),
    )
    unit.trivial = metrics.loc <= 4 and metrics.cyclomatic == 1 and metrics.calls <= 1
    yield unit


def _walk_defs(path: str, node: Node, src: bytes, prefix: str = "", in_class: bool = False) -> Iterator[Unit]:
    for child in node.named_children:
        target = child
        outer = child
        if child.type == "decorated_definition":
            target = child.child_by_field_name("definition") or child
        if target.type == "function_definition":
            yield from _functions(path, target, outer, src, prefix, in_class)
        elif target.type == "class_definition":
            name = _text(src, target.child_by_field_name("name"))
            qualified = f"{prefix}.{name}" if prefix else name
            metrics, calls, branches = _measure(target, src)
            body = target.child_by_field_name("body")
            unit = Unit(
                id=f"{path}::{qualified}", path=path, kind="class", name=qualified, start_line=outer.start_point.row + 1,
                end_line=outer.end_point.row + 1, source=_text(src, outer), signature=collapse(_text(src, target).split(":", 1)[0], 160),
                exported=not name.startswith("_"), calls=calls, branches=branches, metrics=metrics, doc=_docstring(body, src), container=True,
            )
            yield unit
            if body is not None:
                yield from _walk_defs(path, body, src, qualified, True)


def _imports(root: Node, src: bytes) -> list[Import]:
    imports: list[Import] = []
    stack = [root]
    while stack:
        node = stack.pop()
        if node.type == "import_statement":
            for part in node.named_children:
                name = _text(src, part.child_by_field_name("name")) if part.type == "aliased_import" else _text(src, part)
                imports.append(Import(module=name, line=node.start_point.row + 1))
        elif node.type == "import_from_statement":
            module = node.child_by_field_name("module_name")
            names = [_text(src, n) for n in node.children_by_field_name("name")]
            imports.append(Import(module=_text(src, module), names=names, line=node.start_point.row + 1))
        else:
            stack.extend(node.children)
    return imports


def extract(path: str, text: str, is_test: bool) -> FileInfo:
    src = text.encode("utf-8", "replace")
    root = _parser().parse(src).root_node
    info = FileInfo(path=path, language="python", loc=text.count("\n") + 1, size=len(src), text_hash=sha(text), is_test=is_test, parse_error=root.has_error)
    info.imports = _imports(root, src)
    info.units = list(_walk_defs(path, root, src))
    for unit in info.units:
        unit.is_test = is_test
        if is_test:
            unit.trivial = unit.trivial or unit.name.startswith("test")
    info.exports = [u.name for u in info.units if u.exported and "." not in u.name]
    return info
