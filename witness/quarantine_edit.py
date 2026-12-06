"""D72: the text changes a quarantine PR makes. Pure: text in, text out.

  add_marker(test file, test id, until, issue)
      puts @pytest.mark.quarantined(...) above the test function, and
      `import pytest` at the top if the file has no plain `import pytest`.
  add_plugin_line(root conftest.py or None)
      adds  pytest_plugins = ["witness_quarantine"]
  plugin_file(existing witness_quarantine.py or None)
      the plugin text to write, or None if the same file is already there.

Anything unexpected raises EditError and the PR is not prepared: an existing
pytest_plugins (adding ours would replace it), a test function that cannot be
found, a test already quarantined, a different file named witness_quarantine.py.
A parametrized id (test_x[a]) quarantines the whole function.
"""

import ast
import json
import re
from pathlib import Path

PLUGIN_MODULE = "witness_quarantine"
PLUGIN_FILE = f"{PLUGIN_MODULE}.py"
PLUGIN_LINE = f'pytest_plugins = ["{PLUGIN_MODULE}"]'
PLUGIN_SOURCE = Path(__file__).with_name("quarantine_plugin.py")
SAFE_TEXT = re.compile(r'[^\x00-\x1f"\\]{1,200}')  # goes inside "..." in Python code


class EditError(ValueError):
    """The change cannot be made safely; a person has to do it."""


def split_test_id(test_id: str) -> tuple[str, list[str], str, bool]:
    """'tests/a.py::Cls::test_x[1]' -> ('tests/a.py', ['Cls'], 'test_x', True)."""
    path, *names = test_id.split("::")
    if not path.endswith(".py") or not names:
        raise EditError(f"{test_id!r} does not name a test function in a .py file")
    *classes, function = names
    function, bracket, _ = function.partition("[")
    if not function.isidentifier() or not all(c.isidentifier() for c in classes):
        raise EditError(f"{test_id!r} is not a plain test id")
    return path, classes, function, bool(bracket)


def _find(tree: ast.Module, classes: list[str], function: str) -> ast.FunctionDef | ast.AsyncFunctionDef:
    body: list[ast.stmt] = tree.body
    for name in classes:
        found = [n for n in body if isinstance(n, ast.ClassDef) and n.name == name]
        if len(found) != 1:
            raise EditError(f"class {name} not found once in the file")
        body = found[0].body
    found = [n for n in body if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef))
             and n.name == function]
    if len(found) != 1:
        raise EditError(f"test function {function} not found once in the file")
    return found[0]


def _is_marker(node: ast.expr) -> bool:
    return isinstance(node, ast.Call) and ast.unparse(node.func) == "pytest.mark.quarantined"


def _has_plain_import(tree: ast.Module) -> bool:
    return any(isinstance(n, ast.Import) and any(a.name == "pytest" and a.asname is None
                                                for a in n.names) for n in tree.body)


def _import_line_index(tree: ast.Module) -> int:
    """Index of the line after the docstring and `from __future__` imports."""
    after = 0
    for i, node in enumerate(tree.body):
        is_doc = i == 0 and isinstance(node, ast.Expr) and isinstance(node.value, ast.Constant) \
            and isinstance(node.value.value, str)
        if is_doc or (isinstance(node, ast.ImportFrom) and node.module == "__future__"):
            after = node.end_lineno or node.lineno
        else:
            break
    return after


def add_marker(source: str, test_id: str, until: str, issue: str) -> str:
    if not SAFE_TEXT.fullmatch(issue) or not re.fullmatch(r"\d{4}-\d{2}-\d{2}", until):
        raise EditError("until must be YYYY-MM-DD and issue plain text without quotes")
    _, classes, function, _ = split_test_id(test_id)
    try:
        tree = ast.parse(source)
    except SyntaxError as error:
        raise EditError(f"the test file does not parse: {error}") from error
    node = _find(tree, classes, function)
    if any(_is_marker(d) for d in node.decorator_list):
        raise EditError(f"{function} is already quarantined")
    newline = "\r\n" if "\r\n" in source else "\n"
    lines = source.splitlines(keepends=True)
    if lines and not lines[-1].endswith(("\n", "\r")):
        lines[-1] += newline
    first = node.decorator_list[0].lineno if node.decorator_list else node.lineno
    def_line = lines[node.lineno - 1]
    indent = def_line[: len(def_line) - len(def_line.lstrip())]
    marker = (f"{indent}@pytest.mark.quarantined(until={json.dumps(until)}, "
              f"issue={json.dumps(issue)}){newline}")
    lines.insert(first - 1, marker)
    if not _has_plain_import(tree):
        lines.insert(_import_line_index(tree), f"import pytest{newline}")
    result = "".join(lines)
    _check_result(result, classes, function, until, issue)
    return result


def _check_result(result: str, classes: list[str], function: str, until: str, issue: str) -> None:
    """Parse the new text again and confirm exactly the intended marker is there."""
    tree = ast.parse(result)
    node = _find(tree, classes, function)
    marks = [d for d in node.decorator_list if _is_marker(d)]
    if len(marks) != 1 or not _has_plain_import(tree):
        raise EditError("the edited file does not have exactly one marker and import pytest")
    kwargs = {k.arg: ast.literal_eval(k.value) for k in marks[0].keywords}  # type: ignore[attr-defined]
    if kwargs != {"until": until, "issue": issue} or marks[0].args:  # type: ignore[attr-defined]
        raise EditError("the marker in the edited file is not the intended one")


def add_plugin_line(conftest: str | None) -> str | None:
    """The new root conftest.py text, or None if it already loads the plugin."""
    if conftest is None:
        return PLUGIN_LINE + "\n"
    try:
        tree = ast.parse(conftest)
    except SyntaxError as error:
        raise EditError(f"the root conftest.py does not parse: {error}") from error
    for node in ast.walk(tree):
        targets = (node.targets if isinstance(node, ast.Assign)
                   else [node.target] if isinstance(node, (ast.AnnAssign, ast.AugAssign)) else [])
        if any(isinstance(t, ast.Name) and t.id == "pytest_plugins" for t in targets):
            try:
                value = ast.literal_eval(node.value)  # type: ignore[attr-defined]
            except ValueError:
                value = None
            if value in (PLUGIN_MODULE, [PLUGIN_MODULE], (PLUGIN_MODULE,)):
                return None
            raise EditError("the root conftest.py already sets pytest_plugins; "
                            f"add {PLUGIN_MODULE!r} to it by hand")
    newline = "\r\n" if "\r\n" in conftest else "\n"
    sep = "" if not conftest or conftest.endswith(("\n", "\r")) else newline
    return f"{conftest}{sep}{newline}{PLUGIN_LINE}{newline}"


def plugin_file(existing: str | None) -> str | None:
    """The plugin text to write, or None if the identical file is already there."""
    source = PLUGIN_SOURCE.read_text(encoding="utf-8")
    if existing is None:
        return source
    if existing.replace("\r\n", "\n") == source.replace("\r\n", "\n"):
        return None
    raise EditError(f"{PLUGIN_FILE} already exists in the repo and is different")
