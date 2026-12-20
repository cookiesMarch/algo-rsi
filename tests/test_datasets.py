"""One dataset is enough. A split must preserve order and isolate whole cases."""

import json

import pytest

from algo_rsi import datasets
from algo_rsi.custom import generalization, runtime
from algo_rsi.projects import child


def test_one_json_object_runs_under_the_same_contract_as_a_one_element_array():
    value = {"route": [0, 2, 3], "cost": 4}
    cases = runtime.parse_data("json", "\ufeff" + json.dumps(value))
    assert cases == runtime.parse_data("json", json.dumps([value]))
    result = runtime.evaluate(
        "def solve(case): return case['cost']",
        "def evaluate(case, result): return result",
        cases,
    )
    assert result["scores"] == [4]
    with pytest.raises(ValueError, match="重合"):
        generalization.prepare(cases, "json", json.dumps(value))


@pytest.mark.parametrize(
    "source", ["{}", '{"key":NaN}', '{"nested":{"x":1,"x":2}}', '{"x":1e999}', "1"]
)
def test_single_object_preserves_validation(source):
    with pytest.raises(ValueError):
        runtime.parse_data("json", source)


@pytest.mark.parametrize("upload", [False, True])
def test_last_rows_in_original_order(upload):
    rows = [{"i": i, "points": [i, i + 3]} for i in range(5)]
    split = datasets.split("json", json.dumps(rows), 2, upload=upload)
    assert split["developmentCount"] == 3 and split["testCount"] == 2
    assert json.loads(split["development"]) == rows[:3]
    assert json.loads(split["test"]) == rows[-2:]


@pytest.mark.parametrize("upload", [False, True])
def test_quoted_csv_preserves_records_and_each_adapters_types(upload):
    text = '\ufeff"key",note\r\n001,"甲\r\n乙"\r\n\r\n002,"a,b"\r\n003,"""c"""'
    split = datasets.split("csv", text, 2, upload=upload)
    assert split["developmentCount"] == 1 and split["testCount"] == 2
    header = text[: text.index("\n") + 1]
    assert split["test"].startswith(header)
    assert split["development"] + split["test"].removeprefix(header) == text
    parse, kind = (runtime.parse_data, "csv") if upload else (child._data, ".csv")
    first = parse(kind, split["development"])
    rest = parse(kind, split["test"])
    assert first + rest == parse(kind, text)
    assert first == [{"key": 1 if upload else "001", "note": "甲\r\n乙"}]
    assert rest[-1]["note"] == '"c"'


@pytest.mark.parametrize("upload", [False, True])
@pytest.mark.parametrize(
    "fmt,source", [("json", '{"points":[1,2]}'), ("json", "[1]"), ("csv", "id\n1")]
)
def test_single_case_remains_usable_without_independent_data(upload, fmt, source):
    with pytest.raises(ValueError, match="单数据集"):
        datasets.split(fmt, source, 1, upload=upload)


@pytest.mark.parametrize("upload", [False, True])
@pytest.mark.parametrize(
    "fmt,source", [("json", '[{"a":1,"b":2},{"b":2,"a":1.0}]'), ("csv", "id\n1\n1.0")]
)
def test_same_case_cannot_be_a_holdout(upload, fmt, source):
    with pytest.raises(ValueError, match="重合|相同实例"):
        datasets.split(fmt, source, 1, upload=upload)


@pytest.mark.parametrize("count", [0, -1, True, 1.2, "1", 2])
def test_no_implicit_or_empty_development_split(count):
    with pytest.raises(ValueError):
        datasets.split("json", "[1,2]", count, upload=False)


def test_bad_or_oversized_inputs_cannot_bypass_original_parsers():
    for upload in (False, True):
        for kind, text in [
            ("json", '[{"a":1,"a":2}, 3]'),
            ("csv", "x,y\n1,2\n3"),
            ("csv", "id\na\n" + "b" * (1024**2)),
            ("json", '[1,"\\ud800"]'),
            ("ini", "[1,2]"),
        ]:
            with pytest.raises(ValueError):
                datasets.split(kind, text, 1, upload=upload)
    many = json.dumps(list(range(21)))
    with pytest.raises(ValueError):
        datasets.split("json", many, 1, upload=True)
    assert datasets.split("json", many, 1, upload=False)["developmentCount"] == 20
