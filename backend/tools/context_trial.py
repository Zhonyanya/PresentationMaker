"""Blind synthetic placement check. No network calls or report text in the results."""
import argparse
import hashlib
import json
from collections import Counter, defaultdict
from pathlib import Path
from random import Random

from app.presentations.source_blocks import SOURCE_ADAPTER, SourceDocument, TextBlock, source_text
from presentation_ml.deck_plan import plan_evidence

CASES = Path(__file__).parents[1] / "tests/fixtures/context-trial.json"


def documents(cases):
    groups = defaultdict(list)
    for case in cases:
        groups[case["genre"]].append(case)
    assert len(groups) == 4 and all(len(group) == 3 for group in groups.values())
    for index, (genre, group) in enumerate(groups.items()):
        rng = Random(7240 + index)
        blocks = []
        targets = []
        placements = {rng.randrange(i, i + 40): j for j, i in enumerate((6, 62, 121))}
        for page in range(1, 166):
            lines = [item["distractor"] for item in rng.sample(cases, 10)]
            lines.insert(0, f"Материалы подразделения {page}.")
            number = placements.get(page)
            if number is not None:
                case = group[number]
                triple = [case[key] for key in ("before", "core", "after")]
                targets.append(triple)
                if number == 0:
                    lines[:3] = triple
                elif number == 1:
                    lines[4:7] = triple
                else:
                    lines[-3:] = triple
            chunks = [" ".join(lines)]
            if number == 1:
                chunks = [" ".join(lines[:4]), *lines[4:7], " ".join(lines[7:])]
            for j, value in enumerate(chunks):
                blocks.append(TextBlock(f"p{page}-{j}", value, page))
        yield genre, SOURCE_ADAPTER.validate_python(SourceDocument(tuple(blocks))), targets


def measure(cases):
    results = {}
    for genre, source, targets in documents(cases):
        report = []
        text, anchors, refs, _ = plan_evidence(source, [], coverage=report)
        excerpts = [a["excerpt"] for a in anchors]
        addresses = {b.id: b for b in source.blocks}
        for a in anchors:
            ref = refs[a["id"]]
            assert a["source"]["block_id"] == ref.block_id
            raw = addresses[ref.block_id].text[ref.start:ref.end]
            assert a["excerpt"] in " ".join(raw.split())
        def present(triple, channels):
            return all(any(sentence in part for part in channels) for sentence in triple)

        results[genre] = {
            "input": len(source_text(source)),
            "size_utf16": len(text.encode("utf-16-le")) // 2,
            "targets": len(targets),
            "core_only_or_better": sum(t[1] in text for t in targets),
            "complete_text": sum(present(t, [text]) for t in targets),
            "complete_with_anchors": sum(present(t, [text, *excerpts]) for t in targets),
            "status": dict(Counter(item.status for item in report)),
        }
    return results


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--cases", type=Path, default=CASES)
    args = parser.parse_args()
    cases = json.loads(args.cases.read_text(encoding="utf-8"))
    digest = hashlib.sha256(json.dumps(cases, sort_keys=True).encode()).hexdigest()
    print(json.dumps({"cases_sha256": digest, "results": measure(cases)}, ensure_ascii=False))


if __name__ == "__main__":
    main()
