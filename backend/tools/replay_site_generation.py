"""Replay a local v4 generation with an uploaded source and a saved website deck on stdin."""

import hashlib
import json
import os
import sys
import time
from datetime import UTC, datetime, timedelta
from unittest.mock import patch


def main():
    os.environ["PM_ML_SEMANTIC"] = "local"
    source, saved = map(json.loads, sys.stdin.buffer.read().split(b"\n@@@\n"))
    start = time.perf_counter()
    import presentation_ml as ml
    from app.presentations.source_blocks import SOURCE_ADAPTER

    def elapsed(since=start):
        return round((time.perf_counter() - since) * 1000)

    doc = SOURCE_ADAPTER.validate_python(source)
    metrics = {"load": elapsed()}

    def profile(func):
        def wrapper(*args, **kwargs):
            since = time.perf_counter()
            try:
                return func(*args, **kwargs)
            finally:
                metrics[func.__name__] = elapsed(since)

        return wrapper

    def provide(**kwargs):
        metrics["pre"] = elapsed()
        payload = json.dumps(kwargs["payload"], sort_keys=True).encode()
        metrics["request"] = hashlib.sha256(payload).hexdigest()[:16]
        return {"title": saved["title"], "slides": saved["slides"]}

    with (
        patch.object(ml, "request_document", provide),
        patch.object(ml, "prepare_evidence", profile(ml.prepare_evidence)),
        patch.object(ml, "diagnose", profile(ml.diagnose)),
    ):
        result = ml.generate(
            text="",
            source=doc,
            slideCount=8,
            job_id="offline",
            deadline=(datetime.now(UTC) + timedelta(minutes=5)).isoformat(),
        )
    metrics["total"] = elapsed()
    metrics["marked"] = sum(s.get("body", "").count("[…]") for s in result["slides"])
    metrics["count"] = len(result["slides"])
    print(json.dumps(metrics))


if __name__ == "__main__":
    main()
