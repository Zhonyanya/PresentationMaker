import json
from unittest.mock import Mock

import pytest

from tools import proof_check as trial


def test_replay_does_not_send_and_checks_request_identity(tmp_path, monkeypatch):
    send = Mock(return_value='{"version":"semantic-v2","facts":[]}')
    monkeypatch.setattr(trial.deepseek, "complete", send)
    req = dict(phase="semantic", payload={"sentences": [{"id": 7, "text": "fixture"}]}, timeout=20)
    assert trial.exchange(tmp_path, "sample", req, True) == send.return_value
    assert trial.exchange(tmp_path, "sample", req | {"timeout": 12}, False) == send.return_value
    with pytest.raises(FileExistsError):
        trial.exchange(tmp_path, "sample", req, True)
    with pytest.raises(ValueError):
        trial.exchange(tmp_path, "sample", req | {"payload": {}}, False)
    with pytest.raises(RuntimeError):
        trial.exchange(tmp_path, "new", req | {"phase": "completion"}, True)
    send.assert_called_once()


def test_reserve_results_are_paired_and_local_gain_is_separate():
    spec = json.loads(trial.SPEC.read_bytes())
    report = json.loads((trial.SPEC.parents[2] / "docs/metrics/proof-reserve.json").read_bytes())
    assert spec["baseline"] == report["baseline"]
    assert report["candidate"] == trial.CANDIDATE
    assert report["cases"].keys() == spec["cases"].keys()
    rows = list(report["cases"].values())
    for row in rows:
        assert sum(row["decisions"].values()) == row["proposed"]
        assert sum(row["normalized"].values()) == row["proposed"]
        for variant in ["before", "after"]:
            data = row[variant]
            assert data["total"] == row["existing"] + data["matched"] + data["local"]
            assert data["total"] <= 12
            assert data["matched"] <= data["links"]
        assert row["control"]["identical"]
        assert row["control"]["added"] == row["after"]["local"]
    assert sum(r["proposed"] for r in rows) == 48
    assert sum(r["after"]["matched"] for r in rows) == 0
    assert [sum(r[v]["total"] for r in rows) for v in ("before", "after")] == [5, 7]
    assert [sum(r[v]["total"] > 0 for r in rows) for v in ("before", "after")] == [3, 4]
    assert sum(r["multiple"] for r in rows) == 15
