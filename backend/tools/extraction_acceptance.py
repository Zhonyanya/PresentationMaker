"""Score entity mentions and directed relation/fact assertions against hand labels."""

import argparse
import json
from collections import Counter
from pathlib import Path

from app.presentations.source_blocks import SOURCE_ADAPTER, SourceDocument, TextBlock
from presentation_ml.grounding import recognize_entities
from presentation_ml.source_document import build_source_payload, prepare_evidence


def normalize(value):
    return " ".join(value.casefold().split())


def compare(expected, observed, *, label_index):
    expected, observed = list(expected), list(observed)
    gold, predicted = Counter(expected), Counter(observed)
    labels = sorted({row[label_index] for row in gold | predicted})
    return {
        **compare_counts(gold, predicted),
        "by_type": {
            label: compare_counts(
                Counter({row: n for row, n in gold.items() if row[label_index] == label}),
                Counter({row: n for row, n in predicted.items() if row[label_index] == label}),
            )
            for label in labels
        },
    }


def compare_counts(gold, predicted):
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


def qualified(key, attributes):
    return (*key, tuple(sorted(
        (name, normalize(value)) for name, value in attributes.items()
        if name not in {"table", "row"}
    )))


def score_case(case):
    if "source" in case:
        source = SOURCE_ADAPTER.validate_python(case["source"])
    else:
        source = SourceDocument(tuple(
            TextBlock(id=f"p{page}", text=text, page=page)
            for page, text in enumerate(case["pages"], 1)
        ))
    graph, evidence = prepare_evidence(source, limit=None)
    names = {node.id: node.name for node in graph.nodes}

    def edge_key(edge):
        return relation(names[edge.subject], edge.relation, names[edge.target],
                        edge.status, edge.page)

    def fact_key(fact):
        return relation(fact["subject"], fact["relation"], fact["target"], fact["status"],
                        fact["source"].get("page"))

    gold = [relation(*item[:5]) for item in case["relations"]]
    facts = build_source_payload(source)["source_facts"]
    return {
        "id": case["id"],
        "entities": compare(
            [(page, *entity(kind, text)) for page, kind, text in case["entities"]],
            [(block.page, *entity(kind, match)) for block in source.blocks
             if isinstance(block, TextBlock) for kind, match in recognize_entities(block.text)],
            label_index=1,
        ),
        "graph_relations": compare(gold, (edge_key(edge) for edge in graph.edges), label_index=1),
        "addressable_relations": compare(
            gold, (edge_key(item.edge) for item in evidence), label_index=1,
        ),
        "prompt_facts": compare(gold, map(fact_key, facts), label_index=1),
        "qualified_prompt_facts": compare(
            [qualified(key, item[5] if len(item) == 6 else {})
             for key, item in zip(gold, case["relations"], strict=True)],
            [qualified(fact_key(fact), fact["qualifiers"]) for fact in facts],
            label_index=1,
        ),
    }


def evaluate(cases):
    if not cases or len({case["id"] for case in cases}) != len(cases):
        raise ValueError("Expected a nonempty corpus with unique case IDs")
    results = [score_case(case) for case in cases]
    micro, by_type = {}, {}
    fields = ("tp", "fp", "fn")
    for key in sorted(results[0].keys() - {"id"}):
        scores = [item[key] for item in results]
        counts = {name: sum(score[name] for score in scores) for name in fields}
        micro[key] = {**counts, **metrics(**counts)}
        by_type[key] = {}
        for label in sorted({label for score in scores for label in score["by_type"]}):
            counts = {
                name: sum(score["by_type"].get(label, {}).get(name, 0) for score in scores)
                for name in fields
            }
            by_type[key][label] = {**counts, **metrics(**counts)}
    return {"cases": results, "micro": micro, "by_type": by_type}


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
