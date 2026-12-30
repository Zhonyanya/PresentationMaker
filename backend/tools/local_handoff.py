"""Replay the frozen proof reserve against the current one-call v4 pipeline, offline."""

import argparse
import json
import os
from datetime import UTC, datetime, timedelta
from pathlib import Path
from unittest.mock import patch

import presentation_ml as ml
from app.presentations.source_blocks import SOURCE_ADAPTER
from presentation_ml.providers import deepseek
from tools.proof_check import SPEC, digest, stamp


def generation_payload(source, slides=6):
    """Stop at the transport boundary and require one generation with no selection call."""

    class Stop(Exception):
        pass

    with (
        patch.dict(
            os.environ,
            PM_ML_PROVIDER="deepseek",
            PM_ML_PROMPT_VERSION="v4",
            TEAMOROUTER_API_KEY="offline",
            PM_ML_SEMANTIC="local",
        ),
        patch.object(deepseek, "complete", side_effect=Stop) as calls,
    ):
        try:
            ml.generate(
                source=source,
                text="",
                slideCount=slides,
                job_id="offline",
                deadline=(datetime.now(UTC) + timedelta(minutes=5)).isoformat(),
            )
        except Stop:
            pass
    calls.assert_called_once()
    request = calls.call_args.kwargs
    payload = request["payload"]
    if (
        request["phase"] != "completion"
        or payload.get("operation") != "generate"
        or "semantic_focus" in payload
    ):
        raise ValueError("Unexpected extraction or focus hints")
    return payload


def replay(folder):
    spec = json.loads(SPEC.read_bytes())
    original = json.loads((SPEC.parents[2] / "docs/metrics/proof-reserve.json").read_bytes())
    result = {}
    for name, case in spec["cases"].items():
        raw = (folder / (name + ".src")).read_bytes()
        archive = json.loads((folder / (name + ".candidate")).read_bytes())
        baseline = original["cases"][name]
        if (
            digest(raw) != case["source_sha256"]
            or archive["stats"]["response"] != baseline["response"]
        ):
            raise ValueError("Unrecognized input or receipt")
        payload = generation_payload(SOURCE_ADAPTER.validate_json(raw))
        facts = payload.get("source_facts", [])
        n = baseline["existing"]
        result[name] = dict(
            before=baseline["after"]["total"],
            after=len(facts),
            before_quotes=baseline["after"]["quotes"],
            after_quotes=0,
            all_equal=(
                len(facts) == baseline["after"]["total"]
                and stamp(facts[:n]) == baseline["original"]
                and facts[n:] == archive["additions"]
            ),
        )
    return result


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("folder", type=Path)
    args = parser.parse_args()
    print(json.dumps(replay(args.folder), indent=2))
