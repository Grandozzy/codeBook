"""TypeScript, TSX and JavaScript. Every unit is measured from the syntax tree, so the numbers are exact."""

from __future__ import annotations

import re
from collections.abc import Iterator
from functools import lru_cache

import tree_sitter_javascript as _js
import tree_sitter_typescript as _ts
from tree_sitter import Language, Node, Parser

from ..models import Branch, FileInfo, Import, Metrics, Unit
from .common import clean_comment, collapse, sha

FUNCTION_NODES = {"arrow_function", "function_expression", "function", "generator_function"}
CONTROL_NODES = {"if_statement", "for_statement", "for_in_statement", "while_statement", "do_statement", "switch_statement", "try_statement", "catch_clause"}
LOOP_NODES = {"for_statement", "for_in_statement", "while_statement", "do_statement"}
LOGICAL = {"&&", "||", "??"}
PROCEDURE_MARKERS = (".query(", ".mutation(", ".subscription(")
TEST_CALLS = {"describe", "it", "test", "describe.each", "it.each", "test.each", "describe.skip", "it.skip", "test.skip", "it.only", "test.only", "describe.only"}


@lru_cache(maxsize=4)
def _parser(language: str) -> Parser:
    grammar = {"typescript": _ts.language_typescript, "tsx": _ts.language_tsx, "javascript": _js.language}[language]
    return Parser(Language(grammar()))


class _Source:
    def __init__(self, text: str) -> None:
        self.bytes = text.encode("utf-8", "replace")

    def text(self, node: Node | None) -> str:
        return "" if node is None else self.bytes[node.start_byte : node.end_byte].decode("utf-8", "replace")


def _walk(node: Node) -> Iterator[Node]:
    stack = [node]
    while stack:
        current = stack.pop()
        yield current
        stack.extend(reversed(current.children))


def _doc_before(node: Node, src: _Source) -> str:
    parts: list[str] = []
    prev = node.prev_sibling
    expected_row = node.start_point.row
    while prev is not None and prev.type == "comment" and prev.end_point.row >= expected_row - 1:
        parts.append(src.text(prev))
        expected_row = prev.start_point.row
        prev = prev.prev_sibling
    return clean_comment("\n".join(reversed(parts))) if parts else ""


def _signature(decl: Node, body: Node | None, src: _Source) -> str:
    if body is not None and body.start_byte > decl.start_byte:
        head = src.bytes[decl.start_byte : body.start_byte].decode("utf-8", "replace")
        return collapse(re.sub(r"\s*(=>|=|\{)\s*$", "", head.rstrip()), 240)
    return collapse(src.text(decl).splitlines()[0] if src.text(decl) else "", 160)


def _params(fn: Node, src: _Source) -> list[str]:
    params = fn.child_by_field_name("parameters")
    if params is not None:
        return [collapse(src.text(p), 60) for p in params.named_children if p.type != "comment"]
    single = fn.child_by_field_name("parameter")
    return [collapse(src.text(single), 60)] if single is not None else []


def normalise_call(text: str) -> str:
    """'q.data.filter((r) => r.ok).map' -> 'q.data.filter.map': drop argument lists, keep the path of names."""
    previous = None
    while previous != text:
        previous = text
        text = re.sub(r"\([^()]*\)", "", text)
    text = re.sub(r"\s+", "", text).replace("?.", ".")
    return text[:70]


def _call_name(node: Node, src: _Source) -> str:
    fn = node.child_by_field_name("function") if node.type == "call_expression" else node.child_by_field_name("constructor")
    return normalise_call(src.text(fn))


def _measure(node: Node, src: _Source) -> tuple[Metrics, list[str], list[str], list[Branch], bool]:
    calls: list[str] = []
    seen_calls: set[str] = set()
    renders: list[str] = []
    seen_renders: set[str] = set()
    branches: list[Branch] = []
    decisions = 0
    has_jsx = False
    max_nesting = 0
    stack: list[tuple[Node, int]] = [(node, 0)]
    while stack:
        current, depth = stack.pop()
        kind = current.type
        line = current.start_point.row + 1
        child_depth = depth
        if kind in CONTROL_NODES:
            child_depth = depth + 1
            max_nesting = max(max_nesting, child_depth)
        if kind == "if_statement":
            decisions += 1
            branches.append(Branch("if", line))
            alt = current.child_by_field_name("alternative")
            if alt is not None:
                branches.append(Branch("else", alt.start_point.row + 1))
        elif kind == "switch_statement":
            branches.append(Branch("switch", line))
        elif kind == "switch_case":
            decisions += 1
            branches.append(Branch("case", line))
        elif kind in LOOP_NODES:
            decisions += 1
            branches.append(Branch("loop", line))
        elif kind == "ternary_expression":
            decisions += 1
            branches.append(Branch("ternary", line))
        elif kind == "try_statement":
            branches.append(Branch("try", line))
        elif kind == "catch_clause":
            decisions += 1
            branches.append(Branch("catch", line))
        elif kind == "throw_statement":
            branches.append(Branch("throw", line))
        elif kind == "return_statement":
            branches.append(Branch("return", line))
        elif kind == "binary_expression":
            op = current.child_by_field_name("operator")
            if op is not None and src.text(op) in LOGICAL:
                decisions += 1
                branches.append(Branch("logical", line))
        elif kind in {"call_expression", "new_expression"}:
            name = _call_name(current, src)
            if name and name not in seen_calls and len(calls) < 80:
                seen_calls.add(name)
                calls.append(name)
        elif kind in {"jsx_opening_element", "jsx_self_closing_element"}:
            has_jsx = True
            name_node = current.child_by_field_name("name")
            name = src.text(name_node)
            if name and (name[0].isupper() or "." in name) and name not in seen_renders:
                seen_renders.add(name)
                renders.append(name)
        elif kind in {"jsx_element", "jsx_fragment"}:
            has_jsx = True
        for child in reversed(current.children):
            stack.append((child, child_depth))
    loc = node.end_point.row - node.start_point.row + 1
    metrics = Metrics(loc=loc, cyclomatic=1 + decisions, max_nesting=max_nesting, calls=len(calls), branches=len(branches))
    return metrics, calls, renders, branches, has_jsx


def _classify(name: str, has_jsx: bool, procedure: bool, is_route: bool) -> str:
    if procedure:
        return "procedure"
    if is_route:
        return "route"
    if has_jsx and name[:1].isupper():
        return "component"
    if re.match(r"^use[A-Z0-9]", name):
        return "hook"
    return "function"


def _is_trivial(unit: Unit) -> bool:
    m = unit.metrics
    if unit.kind in {"type", "constant"}:
        return True
    if unit.kind == "declaration":
        return m.loc <= 8
    return m.loc <= 4 and m.cyclomatic == 1 and m.calls <= 1 and not unit.renders


def _unit(path: str, qualified: str, kind: str, outer: Node, body: Node, fn: Node | None, src: _Source, exported: bool) -> Unit:
    metrics, calls, renders, branches, has_jsx = _measure(body, src)
    metrics.loc = outer.end_point.row - outer.start_point.row + 1
    name = qualified.split(".")[-1]
    procedure = kind == "declaration" and any(marker in src.text(body) for marker in PROCEDURE_MARKERS)
    if kind in {"function", "declaration"}:
        kind = _classify(name, has_jsx, procedure, name == "Route" and "createFileRoute" in src.text(body))
    params = _params(fn, src) if fn is not None else []
    metrics.params = len(params)
    unit = Unit(
        id=f"{path}::{qualified}", path=path, kind=kind, name=qualified,
        start_line=outer.start_point.row + 1, end_line=outer.end_point.row + 1,
        source=src.text(outer), exported=exported, params=params, calls=calls, renders=renders, branches=branches, metrics=metrics,
        doc=_doc_before(outer, src),
    )
    body_node = fn.child_by_field_name("body") if fn is not None else None
    decl_for_sig = outer.child_by_field_name("declaration") or outer
    unit.signature = _signature(decl_for_sig, body_node, src) if body_node is not None else collapse(src.text(decl_for_sig).splitlines()[0], 160)
    unit.trivial = _is_trivial(unit)
    return unit


def _ident(node: Node | None, fallback: str = "anonymous") -> str:
    return (node.text or b"").decode("utf-8", "replace") if node is not None and node.text else fallback


def _declarations(node: Node, outer: Node, exported: bool) -> Iterator[tuple[Node, Node, bool, str, str, Node | None, Node]]:
    """Yield (outer, decl, exported, name, kind, fn, body) for each thing a statement declares."""
    t = node.type
    if t == "export_statement":
        decl = node.child_by_field_name("declaration")
        if decl is not None:
            yield from _declarations(decl, node, True)
        else:
            value = node.child_by_field_name("value")
            if value is not None:
                fn = value if value.type in FUNCTION_NODES else None
                yield node, value, True, "default", "function", fn, value
        return
    if t in {"function_declaration", "generator_function_declaration"}:
        name = node.child_by_field_name("name")
        yield outer, node, exported, _ident(name), "function", node, node
    elif t == "class_declaration":
        name = node.child_by_field_name("name")
        yield outer, node, exported, _ident(name, "AnonymousClass"), "class", None, node
    elif t in {"lexical_declaration", "variable_declaration"}:
        for declarator in node.named_children:
            if declarator.type != "variable_declarator":
                continue
            name_node = declarator.child_by_field_name("name")
            value = declarator.child_by_field_name("value")
            if name_node is None or value is None or name_node.type != "identifier":
                continue
            ident = _ident(name_node)
            if value.type in FUNCTION_NODES:
                yield outer, value, exported, ident, "function", value, value
            elif value.type == "call_expression":
                yield outer, value, exported, ident, "declaration", None, value
            else:
                yield outer, value, exported, ident, "constant", None, value
    elif t in {"interface_declaration", "type_alias_declaration", "enum_declaration"}:
        name = node.child_by_field_name("name")
        yield outer, node, exported, _ident(name), "type", None, node


def _class_methods(path: str, class_name: str, class_node: Node, outer: Node, src: _Source, exported: bool) -> Iterator[Unit]:
    body = class_node.child_by_field_name("body")
    if body is None:
        return
    for member in body.named_children:
        if member.type == "method_definition":
            name_node = member.child_by_field_name("name")
            name = src.text(name_node) or "method"
            unit = _unit(path, f"{class_name}.{name}", "method", member, member, member, src, exported)
            unit.kind = "method"
            yield unit
        elif member.type in {"public_field_definition", "field_definition"}:
            value = member.child_by_field_name("value")
            name_node = member.child_by_field_name("name")
            if value is not None and value.type in FUNCTION_NODES and name_node is not None:
                unit = _unit(path, f"{class_name}.{src.text(name_node)}", "method", member, value, value, src, exported)
                unit.kind = "method"
                yield unit


def _imports(root: Node, src: _Source) -> tuple[list[Import], list[str]]:
    imports: list[Import] = []
    exports: list[str] = []
    for node in _walk(root):
        t = node.type
        line = node.start_point.row + 1
        if t == "import_statement":
            source = node.child_by_field_name("source")
            if source is None:
                continue
            imp = Import(module=src.text(source).strip("'\"`"), line=line)
            for child in node.named_children:
                if child.type != "import_clause":
                    continue
                for part in child.named_children:
                    if part.type == "identifier":
                        imp.default = src.text(part)
                    elif part.type == "namespace_import":
                        ident = next((c for c in part.named_children if c.type == "identifier"), None)
                        imp.namespace = src.text(ident)
                    elif part.type == "named_imports":
                        for spec in part.named_children:
                            if spec.type == "import_specifier":
                                name = spec.child_by_field_name("name")
                                imp.names.append(src.text(name))
            imports.append(imp)
        elif t == "export_statement":
            source = node.child_by_field_name("source")
            if source is not None:
                imp = Import(module=src.text(source).strip("'\"`"), line=line, kind="reexport")
                for child in node.named_children:
                    if child.type == "export_clause":
                        imp.names = [src.text(s.child_by_field_name("name")) for s in child.named_children if s.type == "export_specifier"]
                imports.append(imp)
            else:
                for child in node.named_children:
                    if child.type == "export_clause":
                        for spec in child.named_children:
                            if spec.type == "export_specifier":
                                alias = spec.child_by_field_name("alias") or spec.child_by_field_name("name")
                                exports.append(src.text(alias))
        elif t == "call_expression":
            fn = node.child_by_field_name("function")
            args = node.child_by_field_name("arguments")
            if fn is None or args is None or not args.named_children:
                continue
            first = args.named_children[0]
            if first.type not in {"string", "template_string"}:
                continue
            if fn.type == "import":
                imports.append(Import(module=src.text(first).strip("'\"`"), line=line, kind="dynamic"))
            elif src.text(fn) == "require":
                imports.append(Import(module=src.text(first).strip("'\"`"), line=line, kind="require"))
    return imports, exports


def _spec_titles(root: Node, src: _Source) -> list[str]:
    titles: list[str] = []
    open_blocks: list[int] = []
    for node in _walk(root):
        while open_blocks and node.start_byte >= open_blocks[-1]:
            open_blocks.pop()
        if node.type != "call_expression":
            continue
        fn = src.text(node.child_by_field_name("function"))
        base = fn.split("(")[0]
        if base not in TEST_CALLS:
            continue
        args = node.child_by_field_name("arguments")
        if args is None or not args.named_children:
            continue
        first = args.named_children[0]
        if first.type not in {"string", "template_string"}:
            continue
        title = src.text(first).strip("'\"`")
        indent = "  " * len(open_blocks)
        titles.append(f"{indent}{'group: ' if base.startswith('describe') else ''}{title}")
        if base.startswith("describe"):
            open_blocks.append(node.end_byte)
    return titles


def extract(path: str, text: str, language: str, is_test: bool) -> FileInfo:
    src = _Source(text)
    tree = _parser(language).parse(src.bytes)
    root = tree.root_node
    info = FileInfo(path=path, language=language, loc=text.count("\n") + 1, size=len(src.bytes), text_hash=sha(text), is_test=is_test, parse_error=root.has_error)
    info.imports, info.exports = _imports(root, src)

    if is_test:
        titles = _spec_titles(root, src)
        stem = path.rsplit("/", 1)[-1]
        unit = Unit(
            id=f"{path}::{stem}", path=path, kind="test", name=stem, start_line=1, end_line=info.loc, source=text, exported=False,
            metrics=Metrics(loc=info.loc), spec=titles, trivial=True, is_test=True,
        )
        info.units.append(unit)
        return info

    export_clause_names = set(info.exports)
    statements = 0
    reexports = 0
    for node in root.named_children:
        if node.type == "comment":
            continue
        statements += 1
        if node.type == "export_statement" and node.child_by_field_name("source") is not None:
            reexports += 1
            continue
        for outer, decl, exported, name, kind, fn, body in _declarations(node, node, False):
            if kind == "class":
                class_unit = _unit(path, name, "class", outer, decl, None, src, exported)
                class_unit.kind = "class"
                class_unit.container = True
                class_unit.trivial = False
                info.units.append(class_unit)
                info.units.extend(_class_methods(path, name, decl, outer, src, exported))
                continue
            unit = _unit(path, name, kind, outer, body, fn, src, exported)
            if name in export_clause_names:
                unit.exported = True
            info.units.append(unit)
    info.is_barrel = reexports > 0 and not [u for u in info.units if not u.trivial] and reexports >= max(1, statements - len(info.imports))
    for unit in info.units:
        if unit.name in export_clause_names:
            unit.exported = True
    return info
