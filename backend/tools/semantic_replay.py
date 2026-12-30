"""Replay the private v2 corpus through generate(). Both network boundaries are mocked."""

import argparse
import hashlib
import json
import os
from datetime import UTC, datetime, timedelta
from pathlib import Path
from unittest.mock import patch

import presentation_ml as ml
from app.presentations.source_blocks import SOURCE_ADAPTER, source_text
from presentation_ml.source_document import text_blocks
from tools.graph_experiment import digest


def replay(pack, responses):
    metrics = Path(__file__).resolve().parents[2] / "docs" / "metrics"
    protocol = json.loads((metrics / "semantic-extraction.json").read_bytes())["protocol"]
    raw = pack.read_bytes()
    if hashlib.sha256(raw).hexdigest() != protocol["prior_source_pack_sha256"]:
        raise ValueError("Unexpected source pack")
    sources = {c["id"]: c["source"] for c in json.loads(raw)}
    archive = json.loads((metrics / "teamorouter-v2.json").read_bytes())
    rows = []
    for doc in archive["documents"]:
        source = text_blocks(source_text(SOURCE_ADAPTER.validate_python(sources[doc["id"]])))
        response = (responses / (doc["request_sha256"] + ".response")).read_bytes()
        baseline, current = [
            capture(source, response, doc["request_sha256"], enabled) for enabled in (False, True)
        ]
        focus = current.pop("semantic_focus", [])
        if baseline != current:
            raise ValueError("Existing evidence was modified")
        ids = {f["id"] for f in current.get("source_facts", [])}
        blocks = {b.id: b for b in source.blocks}
        pointers = 0
        for hint in focus:
            if "fact_id" in hint:
                if hint["fact_id"] not in ids:
                    raise ValueError("Unknown evidence")
                pointers += 1
            else:
                ref = hint["source"]
                block = blocks[ref["block_id"]]
                if (
                    block.page != ref["page"]
                    or block.text[ref["start"] : ref["stop"]] != hint["quote"]
                ):
                    raise ValueError("Mismatched citation")
        rows.append(
            dict(
                id=doc["id"],
                original_facts=len(ids),
                fact_links=pointers,
                literal_passages=len(focus) - pointers,
            )
        )
    return rows


def capture(source, response, request_hash, enabled):
    class Stop(Exception):
        pass

    env = dict(
        PM_ML_PROMPT_VERSION="v4",
        PM_ML_PROVIDER="deepseek",
        PM_ML_SEMANTIC="on" if enabled else "off",
        TEAMOROUTER_API_KEY="offline",
    )
    with (
        patch.dict(os.environ, env),
        patch("presentation_ml.providers.deepseek.complete", return_value=response) as extract,
        patch.object(ml, "request_document", side_effect=Stop) as send,
    ):
        try:
            ml.generate(
                text="",
                source=source,
                slideCount=8,
                job_id="offline",
                deadline=(datetime.now(UTC) + timedelta(minutes=5)).isoformat(),
            )
        except Stop:
            pass
    if enabled:
        extract.assert_called_once()
        req = {k: extract.call_args.kwargs[k] for k in ("payload", "system", "schema")}
        if digest(req) != request_hash:
            raise ValueError("Extraction request differs from the original")
    else:
        extract.assert_not_called()
    send.assert_called_once()
    return send.call_args.kwargs["payload"]


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("pack", type=Path)
    parser.add_argument("responses", type=Path)
    args = parser.parse_args()
    print(json.dumps(replay(args.pack, args.responses), indent=2))
