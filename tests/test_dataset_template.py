"""The upload template (X-45): what is downloaded is read back by the upload without a remark but its own."""

import json

import pytest
from test_access_enforcement import Person
from test_saved_datasets import _client_app

from lighthouse_poc import dataset_import as di
from lighthouse_poc.api.dataset_routes import read_upload
from lighthouse_poc.dataset_template import FORMATS, template_file

SHAPES = {
    "fields": {
        "input_variables": ["letter", "product"],
        "output_fields": ["category", "urgent", "topics", "score"],
        "decision_field": None,
    },
    "same name": {"input_variables": ["summary"], "output_fields": ["summary"], "decision_field": None},
    "case id is an input": {"input_variables": ["case_id", "documents"], "output_fields": ["benefit_determination"]},
    "own decision field": {
        "input_variables": ["request"],
        "output_fields": ["reply", "outcome"],
        "decision_field": "outcome",
    },
    "free text": {"input_variables": ["question"], "output_fields": []},
    "nothing defined": {"input_variables": [], "output_fields": []},
}
KNOWN = [
    {
        "inputs": {"documents": ["secret form"]},
        "expectations": {"expected_fields": {"urgent": True, "topics": ["secret"], "score": 3}},
    }
]


@pytest.mark.parametrize("kind", FORMATS)
@pytest.mark.parametrize("name", SHAPES)
def test_the_upload_reads_its_own_template(name, kind):
    shape = SHAPES[name]
    text = template_file(shape, kind, KNOWN)
    assert "secret" not in text  # kinds of values, never content
    records, _, roles = read_upload(text, None, None, shape)
    assert di.IGNORE not in (roles or {}).values()
    reviewed = di.review(records, shape["input_variables"], shape["output_fields"], (), shape.get("decision_field"))
    assert [r["errors"] for r in reviewed] == [[], []]
    assert {w for r in reviewed for w in r["warnings"]} == {
        "still holds example text from the template; replace it with your own"
    }
    assert not any(r["picked"] for r in reviewed)
    assert [r["record"]["tags"]["case_id"] for r in reviewed] == ["EXAMPLE-001", "EXAMPLE-002"]
    for r in records:
        expected = r["expectations"].get("expected_fields", {})
        assert set(expected) == set(shape["output_fields"])
        assert len(r["expectations"]["guidelines"]) == 2 and len(r["expectations"]["expected_facts"]) == 1
        for field, value in (("benefit_determination", "Not determined"), ("outcome", "Not determined")):
            assert expected.get(field, value) == value
        if name == "fields":
            assert (
                isinstance(expected["urgent"], bool)
                and isinstance(expected["topics"], list)
                and isinstance(expected["score"], int)
            )


def test_a_replaced_example_is_picked_and_a_left_over_one_is_not():
    own = {"inputs": {"letter": "Hi"}, "expectations": {"guidelines": ["Polite"]}, "tags": {}}
    left = {
        "inputs": {"letter": "Hello"},
        "expectations": {"guidelines": ["Example 1: replace with a rule a good answer follows"]},
        "tags": {},
    }
    assert [r["picked"] for r in di.review([own, left], ["letter"], [])] == [True, False]


def test_a_developer_downloads_the_template_of_a_use_case_of_their_organization():
    app, _ = _client_app()
    dev = Person(app, "gb-developer", "group-benefits")
    path = "/api/usecases/dental_letters/dataset-template"
    got = dev.get(f"{path}?format=csv").json()
    assert got["filename"] == "dental_letters_template.csv"
    assert got["content"].splitlines()[0] == "case_id,letter,expected_reply,guidelines,expected_facts"
    assert len(json.loads(dev.get(f"{path}?format=json").json()["content"])) == 2
    assert dev.get(f"{path}?format=xlsx").status_code == 422
    assert Person(app, "ap-developer").get(path).status_code in (400, 403, 404)
