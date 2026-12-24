"""The pages "Golden Datasets" and "Prompt Scorers" have one name everywhere a person reads it: headings, tabs, table
headers, buttons, tooltips. The kinds of golden datasets are *Main*, *Additional* and *Seed file*."""

import re
from pathlib import Path

import pytest

COMPONENTS = Path(__file__).parents[1] / "apps/lighthouse_demo/web/src/components"
OLD = re.compile(
    r"""(?:title|label|aria-label|placeholder|action)[=:]\s*"(?:(?:All|Open|Create|New|Search|Evaluation)\ )?(?:[Ss]corers?|[Dd]atasets?)\b[^"]*"
      | \b(?:All|Open|Create|Loading|No|Search)\ (?:custom\ )?(?:[Ss]corers?|[Dd]atasets?)\b(?=[^=(]*["<….])
      | \["(?:Scorer|Dataset)",
      | >\s*(?:Scorers?|Datasets?)(?:\ name|\ version)?\s*[<.]
      | (?<!Golden\ )(?<!Prompt\ )\b(?:Scorers|Datasets)\ page""",
    re.X,
)


def old_names(text: str) -> list[str]:
    return [
        m.group()
        for line in text.splitlines()
        if not line.strip().startswith(("//", "/*", "*", "import"))
        for m in OLD.finditer(line)
    ]


@pytest.mark.parametrize("path", sorted(COMPONENTS.rglob("*.tsx")), ids=lambda p: p.name)
def test_pages_use_the_current_names(path):
    assert old_names(path.read_text(encoding="utf-8")) == []


def test_the_rule_finds_an_old_name():
    for text in (
        '<Page title="Datasets"',
        '{ label: "Scorers" }',
        "/> All scorers<",
        '["Scorer", "Kind"]',
        ">Dataset name<",
        "on the Datasets page",
        "Loading datasets…",
    ):
        assert old_names(text), text
    assert not old_names('<Page title="Golden Datasets"') and not old_names("/> All prompt scorers<")
