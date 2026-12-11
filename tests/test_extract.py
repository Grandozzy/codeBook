from bookofcode.extract import read_file
from bookofcode.extract.others import extract_prisma, extract_sql
from bookofcode.extract.typescript import extract, normalise_call


def units(info):
    return {u.name: u for u in info.units}


def test_typescript_units_and_metrics():
    src = (
        "export const useThing = (id: string) => {\n  if (id && id.length) { return fetchIt(id); }\n  return rows.length ? 1 : 2;\n};\n"
        "export function Card({ a }: { a: string }) { return <div><Badge/>{a}</div>; }\n"
        "export const getX = baseProcedure.input(z.object({})).query(async () => { await go(); });\n"
        "export type Row = { a: string };\n"
        "class Svc { async run(x: number): Promise<void> { for (const y of [1]) { try { await go(y); } catch { throw new Error('x'); } } } }\n"
    )
    u = units(extract("a.tsx", src, "tsx", False))
    assert u["useThing"].kind == "hook" and u["useThing"].exported
    assert u["useThing"].metrics.cyclomatic == 4  # base + if + && + ternary
    assert "fetchIt" in u["useThing"].calls
    assert u["Card"].kind == "component" and u["Card"].renders == ["Badge"]
    assert u["getX"].kind == "procedure"
    assert u["Row"].kind == "type" and u["Row"].trivial
    assert u["Svc"].container and u["Svc.run"].kind == "method" and not u["Svc.run"].exported
    assert u["Svc.run"].metrics.max_nesting == 3 and {b.kind for b in u["Svc.run"].branches} >= {"loop", "try", "catch", "throw"}


def test_signature_keeps_generics():
    src = "export function f(a: number): Promise<Array<string>> { return g(a); }"
    assert extract("a.ts", src, "typescript", False).units[0].signature.endswith("Promise<Array<string>>")


def test_call_normalisation():
    assert normalise_call("q.data.filter((r) => r.ok).map") == "q.data.filter.map"
    assert normalise_call("a?.b(c, d)") == "a.b"


def test_imports_and_reexports_and_dynamic():
    info = extract("a.ts", "import d, { a, b as c } from './x';\nimport * as ns from '../y';\nexport { z } from './z';\nconst m = await import('./lazy');\nconst r = require('./cjs');\n", "typescript", False)
    kinds = {(i.module, i.kind) for i in info.imports}
    assert ("./x", "static") in kinds and ("./z", "reexport") in kinds and ("./lazy", "dynamic") in kinds and ("./cjs", "require") in kinds
    first = next(i for i in info.imports if i.module == "./x")
    assert first.default == "d" and first.names == ["a", "b"]


def test_test_files_become_one_spec_unit():
    info = extract("a.test.ts", "describe('thing', () => { it('does a', () => {}); it('does b', () => {}); });", "typescript", True)
    assert len(info.units) == 1 and info.units[0].kind == "test"
    assert [s.strip() for s in info.units[0].spec] == ["group: thing", "does a", "does b"]


def test_python_units(tmp_path):
    (tmp_path / "m.py").write_text('def f(a, b):\n    """Adds."""\n    if a and b:\n        return g(a)\n    return 0\n\nclass K:\n    def m(self):\n        try:\n            x()\n        except ValueError:\n            raise\n', "utf-8")
    info = read_file(tmp_path, "m.py")
    u = {x.name: x for x in info.units}
    assert u["f"].metrics.cyclomatic == 3 and u["f"].doc == "Adds." and "g" in u["f"].calls
    assert u["K"].container and u["K.m"].kind == "method"


def test_prisma_models_and_relations():
    info = extract_prisma("s.prisma", "model A {\n  id String @id\n  b B[]\n}\nmodel B {\n  id String\n  a A @relation(fields: [aId])\n  aId String\n}\nenum E { X Y }\n")
    names = {u.name: u for u in info.units}
    assert set(names) == {"A", "B", "E"} and names["A"].calls == ["B"] and names["E"].kind == "enum"


def test_sql_statements_with_semicolons_in_strings_and_dollar_quotes():
    info = extract_sql("m.sql", "CREATE TABLE \"A\" (x text DEFAULT 'a;b');\nALTER TABLE \"A\" ADD COLUMN y int;\nCREATE FUNCTION f() RETURNS int AS $$ BEGIN RETURN 1; END; $$ LANGUAGE plpgsql;\n")
    assert [u.name for u in info.units][:2] == ["create table A", "alter table A"] and len(info.units) == 3


def test_translation_tables_are_data_not_code(tmp_path):
    rows = "\n".join(f'  "key{i}": "This is a fairly long translated sentence number {i} for the table",' for i in range(400))
    (tmp_path / "translations.ts").write_text("export const messages = {\n" + rows + "\n};\n", "utf-8")
    assert read_file(tmp_path, "translations.ts").is_data
