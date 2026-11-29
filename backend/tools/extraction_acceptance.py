"""Score entity mentions and directed relation/fact assertions against hand labels."""

import argparse
import json
from collections import Counter
from pathlib import Path

from app.presentations.source_blocks import SourceDocument, TextBlock
from presentation_ml.grounding import recognize_entities
from presentation_ml.source_document import build_source_payload, prepare_evidence


def normalize(value):
    return " ".join(value.casefold().split())


def compare(expected, observed):
    gold, predicted = Counter(expected), Counter(observed)
    tp = sum((gold & predicted).values())
    fp = sum((predicted - gold).values())
    fn = sum((gold - predicted).values())
    return {
        "tp": tp, "fp": fp, "fn": fn,
        "missing": list((gold - predicted).elements()),
        "unexpected": list((predicted - gold).elements()),
    }


def metrics(tp, fp, fn):
    return {
        "precision": tp / (tp + fp) if tp + fp else None,
        "recall": tp / (tp + fn) if tp + fn else None,
        "f1": 2 * tp / (2 * tp + fp + fn) if 2 * tp + fp + fn else None,
    }


def entity(kind, text):
    return kind, normalize(text)


def relation(subject, predicate, target, status, page):
    return normalize(subject), predicate, normalize(target), status, page


def evaluate(cases):
    if not cases or len({case["id"] for case in cases}) != len(cases):
        raise ValueError("Expected a nonempty corpus with unique case IDs")
    results = []
    for case in cases:
        pages = case["pages"]
        source = SourceDocument(tuple(
            TextBlock(id=f"p{page}", text=text, page=page)
            for page, text in enumerate(pages, 1)
        ))
        graph, _ = prepare_evidence(source, limit=None)
        names = {node.id: node.name for node in graph.nodes}
        gold = [relation(*item) for item in case["relations"]]
        results.append({
            "id": case["id"],
            "entities": compare(
                [(page, *entity(kind, text)) for page, kind, text in case["entities"]],
                [(page, *entity(kind, match)) for page, text in enumerate(pages, 1)
                 for kind, match in recognize_entities(text)],
            ),
            "graph_relations": compare(gold, [
                relation(names[edge.subject], edge.relation, names[edge.target],
                         edge.status, edge.page)
                for edge in graph.edges
            ]),
            "prompt_facts": compare(gold, [
                relation(fact["subject"], fact["relation"], fact["target"],
                         fact["status"], fact["source"].get("page"))
                for fact in build_source_payload(source)["source_facts"]
            ]),
        })
    micro = {}
    for key in ("entities", "graph_relations", "prompt_facts"):
        counts = {name: sum(item[key][name] for item in results) for name in ("tp", "fp", "fn")}
        micro[key] = {**counts, **metrics(**counts)}
    return {"cases": results, "micro": micro}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--cases", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    report = evaluate(json.loads(args.cases.read_text(encoding="utf-8-sig")))
    args.output.write_text(
        json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    print(json.dumps(report["micro"], ensure_ascii=False))


if __name__ == "__main__":
    main()
