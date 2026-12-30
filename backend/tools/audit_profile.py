"""Offline scale probe for repeated statements. No document or provider arguments."""

import gc
import json
import tracemalloc
from statistics import median
from time import perf_counter

from presentation_ml.extraction import linguistic
from presentation_ml.source_document import prepare_evidence, text_blocks
from presentation_ml.verification import verify_document


def measure():
    rows = [f"В {2010 + i} году прибыль составила {4 + i} млн рублей." for i in range(10)]
    deck = {"slides": [{"id": "test", "body": rows[0]}]}
    result = {}
    for repeats in (1, 5, 15):
        source = text_blocks("\n\n".join(rows * repeats))
        if repeats == 1:
            start = perf_counter()
            prepare_evidence(source, limit=12)
            result["first_prepare_ms"] = round((perf_counter() - start) * 1000)
        builds, checks = [], []
        for _ in range(3):
            start = perf_counter()
            graph, packet = prepare_evidence(source, limit=12)
            stop = perf_counter()
            verdicts = verify_document(source, deck, graph=graph)
            builds.append((stop - start) * 1000)
            checks.append((perf_counter() - stop) * 1000)
        gc.collect()
        tracemalloc.start()
        prepare_evidence(source, limit=12)
        _, peak = tracemalloc.get_traced_memory()
        tracemalloc.stop()
        result[len(source.blocks)] = {
            "build_ms": round(median(builds), 2),
            "verify_one_ms": round(median(checks), 2),
            "peak_traced_kib": round(peak / 1024),
            "edges": len(graph.edges),
            "selected": len(packet),
            "verdicts": [v.verdict for v in verdicts],
        }
    result["syntax_cache"] = linguistic._models.cache_info()._asdict()
    return result


if __name__ == "__main__":
    print(json.dumps(measure(), indent=2))
