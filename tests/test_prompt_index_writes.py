"""PF12: every write to a prompt or an experiment in MLflow goes through the index helper.

``prompt_index.changes.changing`` (and ``changing_experiment``) marks the prompt, lets the write run and reads it again, so
the index never lags behind a change made in Nebula. This fails on a call that writes to MLflow outside such a block, so
that a new caller cannot forget it; the one place that may not use it is the helper's own package, which only reads.
"""

import ast
from pathlib import Path

SRC = Path(__file__).resolve().parents[1] / "src" / "lighthouse_poc"
WRITES = {
    "register_prompt",
    "set_prompt_version_tag",
    "delete_prompt_version_tag",
    "set_prompt_alias",
    "delete_prompt_alias",
    "delete_prompt_version",
    "delete_prompt",
    "set_prompt_tag",
    "delete_prompt_tag",
    "create_experiment",
    "rename_experiment",
    "delete_experiment",
    "restore_experiment",
    "set_experiment",
    "set_experiment_tag",
    "delete_experiment_tag",
}
HELPERS = {"changing", "changing_experiment"}
# ``SeedImporter`` calls its port (``MlflowPort``); the implementation behind the port writes inside the helper
PORT_CALLERS = {("platform/seed_pack.py", "SeedImporter")}


def _helper_block(node: ast.With) -> bool:
    for item in node.items:
        call = item.context_expr
        if isinstance(call, ast.Call):
            name = call.func.id if isinstance(call.func, ast.Name) else getattr(call.func, "attr", "")
            if name in HELPERS:
                return True
    return False


def _unguarded(path: Path, root: Path = SRC) -> list[str]:
    tree, found = ast.parse(path.read_text()), []
    relative = str(path.relative_to(root))

    def walk(node: ast.AST, inside: bool, klass: str | None) -> None:
        if isinstance(node, ast.ClassDef):
            klass = node.name
        if isinstance(node, ast.With) and _helper_block(node):
            inside = True
        if isinstance(node, ast.Call):
            name = node.func.id if isinstance(node.func, ast.Name) else getattr(node.func, "attr", "")
            if name in WRITES and not inside and (relative, klass) not in PORT_CALLERS:
                found.append(f"{relative}:{node.lineno} {name}")
        for child in ast.iter_child_nodes(node):
            walk(child, inside, klass)

    walk(tree, False, None)
    return found


def test_every_write_to_a_prompt_or_an_experiment_is_inside_the_helper():
    found = [
        line for path in sorted(SRC.rglob("*.py")) if "prompt_index" not in path.parts for line in _unguarded(path)
    ]
    assert not found, "wrap these in `with changing(name):` or `with changing_experiment(id):` (PF12):\n" + "\n".join(
        found
    )


def test_the_scan_sees_an_unwrapped_write(tmp_path):
    """The guard is only worth something if it fails on what it is meant to catch."""
    source = tmp_path / "bad.py"
    source.write_text("def f(client):\n    client.set_prompt_alias('p', 'a', 1)\n")
    assert _unguarded(source, tmp_path) == ["bad.py:2 set_prompt_alias"]
    source.write_text("def f(client):\n    with changing('p'):\n        client.set_prompt_alias('p', 'a', 1)\n")
    assert _unguarded(source, tmp_path) == []
