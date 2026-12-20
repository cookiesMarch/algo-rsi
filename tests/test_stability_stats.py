import pytest

from algo_rsi.projects.stability_stats import group


def _rows(distance, vehicles=3):
    return [
        {"name": f"i{index}", "valid": True, "distance": distance, "vehicles": vehicles}
        for index in range(6)
    ]


def test_paired_statistics_use_tenths_and_count_seeds():
    result = group(
        [
            (42, _rows(10.1), _rows(9.1)),
            (43, _rows(10.1), _rows(10.1)),
            (44, _rows(10.1), _rows(11.1)),
        ]
    )
    assert result["rows"][0]["baseline"] == 60.6
    assert result["rows"][0]["candidate"] == 54.6
    gain = 600 / 60.6
    assert result["rows"][0]["gain"] == pytest.approx(gain)
    assert result["mean"] == 0
    assert result["median"] == 0
    assert result["std"] == pytest.approx(gain * (2 / 3) ** 0.5)
    assert (result["wins"], result["ties"], result["losses"], result["invalid"]) == (
        1,
        1,
        1,
        0,
    )
    assert (result["passed"], result["total"]) == (18, 18)


def test_failed_pair_preserves_distances_vehicles_and_reason():
    faster = _rows(9.0)
    faster[0]["vehicles"] = 4
    failed = _rows(9.0)
    failed[1].update(valid=False, distance=None, vehicles=None, feedback="求解超时")
    result = group([(42, _rows(10.0), faster), (43, _rows(10.0), failed)])
    assert (result["mean"], result["median"], result["std"]) == (None, None, None)
    assert result["invalid"] == 2
    assert result["wins"] == result["ties"] == result["losses"] == 0
    assert (result["passed"], result["total"]) == (10, 12)
    first, second = result["rows"]
    assert (first["baseline"], first["candidate"], first["gain"]) == (60.0, 54.0, None)
    assert first["instances"][0] == {
        "name": "i0",
        "baseline": 10.0,
        "candidate": 9.0,
        "cap": 3,
        "vehicles": 4,
        "passed": False,
        "reason": "车次 4 超过原版上限 3",
    }
    assert (second["baseline"], second["candidate"], second["gain"]) == (
        60.0,
        None,
        None,
    )
    assert "i1 · 候选：求解超时" == second["reason"]
    assert second["instances"][1]["vehicles"] is None


def test_empty_and_out_of_order_pairs():
    assert group([]) == {
        "mean": None,
        "median": None,
        "std": None,
        "wins": 0,
        "ties": 0,
        "losses": 0,
        "invalid": 0,
        "passed": 0,
        "total": 0,
        "rows": [],
    }
    with pytest.raises(ValueError, match="名称或顺序"):
        group([(42, _rows(10.0), _rows(10.0)[::-1])])
