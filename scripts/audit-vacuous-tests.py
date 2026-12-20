"""find assertions that pass when the thing under test never ran.

a test that loops over a collection asserting things about each element also
passes when that collection is empty — so it proves nothing on the day the
code under test stops producing anything. same for `all()` over a possibly
empty generator, and for assertions on a dict key that may be absent.

this is a HEURISTIC. it tracks names, not values, so it reports false positives
wherever a guard exists that it cannot see through (`assert a and b`, a counter
asserted after the loop, `range(N)`). triage the output; do not treat a
non-zero count as failure.

usage:  uv run python scripts/audit-vacuous-tests.py
"""
import ast, pathlib, sys

def base_name(node):
    """the root name of an expression: events.get(x) -> events, a[b] -> a"""
    while isinstance(node, (ast.Attribute, ast.Subscript, ast.Call)):
        node = node.func if isinstance(node, ast.Call) else node.value
    return node.id if isinstance(node, ast.Name) else None

class FnAudit(ast.NodeVisitor):
    def __init__(self, path, fn):
        self.path, self.fn = path, fn
        self.findings = []
        # names proven non-empty by an assert, and the line it happened
        self.proven = {}

    def prove(self, node):
        """record names an assert proves non-empty."""
        t = node.test
        for sub in ast.walk(t):
            if isinstance(sub, ast.Name):
                pass
        # assert x            /  assert x, "..."
        if isinstance(t, ast.Name):
            self.proven[t.id] = node.lineno
        # assert len(x) > 0 / assert len(x) == N / assert x.size > 0 / assert len(x) >= 1
        if isinstance(t, ast.Compare):
            n = base_name(t.left)
            if n and isinstance(t.left, (ast.Call, ast.Attribute)):
                src = ast.unparse(t.left)
                if src.startswith("len(") or src.endswith(".size") or ".shape" in src:
                    self.proven[n] = node.lineno
            if n and isinstance(t.left, ast.Name):
                self.proven[n] = node.lineno
        # assert x in y / assert set(...) == ...
        if isinstance(t, ast.Call) and t.func.__class__ is ast.Name:
            n = base_name(t)
            if n:
                self.proven[n] = node.lineno

    def visit_Assert(self, node):
        self.prove(node)
        t = node.test
        src = ast.unparse(t)
        # assert all(...) / assert not any(...) over an unproven iterable
        if isinstance(t, ast.Call) and getattr(t.func, "id", None) == "all":
            for gen in [g for a in t.args for g in getattr(a, "generators", [])]:
                n = base_name(gen.iter)
                if n and n not in self.proven:
                    self.findings.append((node.lineno, "all() over possibly-empty " + n, src))
        # assert <something>.get(...) <op> ... -- absent key yields None
        if ".get(" in src and ("not in" in src or "is None" in src or "!=" in src):
            self.findings.append((node.lineno, "assertion on a possibly-absent key", src))
        self.generic_visit(node)

    def visit_For(self, node):
        n = base_name(node.iter)
        asserts = [d for d in ast.walk(node) if isinstance(d, ast.Assert)]
        if asserts and n and n not in self.proven:
            self.findings.append(
                (node.lineno, f"loop over possibly-empty {n} containing {len(asserts)} assert(s)",
                 ast.unparse(node.iter)))
        self.generic_visit(node)

out = []
for path in sorted(pathlib.Path("tests").glob("*.py")):
    tree = ast.parse(path.read_text())
    for fn in [n for n in ast.walk(tree) if isinstance(n, ast.FunctionDef)]:
        a = FnAudit(path, fn)
        for stmt in fn.body:
            a.visit(stmt)
        for lineno, why, src in a.findings:
            out.append(f"{path}:{lineno}  [{fn.name}]\n    {why}\n    {src}")
print("\n".join(out))
print(f"\n=== {len(out)} suspicious assertion sites ===")
