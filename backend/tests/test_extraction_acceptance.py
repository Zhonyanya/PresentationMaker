import json
from pathlib import Path

from tools.extraction_acceptance import evaluate


def test_scores_separate_evidence_and_prompt_budget():
    names = [f"Программа {number}" for number in range(13)]
    score = evaluate([{
        "id": "budget",
        "pages": [" ".join(f"ООО «Маяк» участвует в программе «{name}»." for name in names)],
        "entities": [[1, "organization", "ООО «Маяк»"] for _ in names],
        "relations": [
            ["ООО «Маяк»", "participates_in", name, "reported", 1] for name in names
        ],
    }])
    assert score["micro"]["graph_relations"]["tp"] == 13
    assert score["micro"]["addressable_relations"]["tp"] == 13
    assert score["micro"]["prompt_facts"]["tp"] == 12
    assert score["by_type"]["prompt_facts"]["participates_in"]["fn"] == 1


def test_checks_numeric_attributes_independently_of_relation():
    score = evaluate([{
        "id": "value",
        "pages": ["ООО «Маяк» увеличило охват с 62% до 71%."],
        "entities": [[1, "organization", "ООО «Маяк»"]],
        "relations": [["ООО «Маяк»", "metric_change", "охват", "reported", 1,
                       {"before": "62", "after": "17", "unit": "%"}]],
    }])
    assert score["micro"]["prompt_facts"]["tp"] == 1
    assert score["micro"]["qualified_prompt_facts"]["tp"] == 0
    assert score["micro"]["qualified_prompt_facts"]["fn"] == 1


def test_education_corpus_keeps_exact_mentions_and_qualified_facts():
    corpus = Path(__file__).parent / 'fixtures' / 'extraction_acceptance_education_ru.json'
    scores = evaluate(json.loads(corpus.read_text(encoding='utf-8')))["micro"]
    for category, expected in [("entities", 24), ("qualified_prompt_facts", 11)]:
        assert tuple(scores[category][key] for key in ("tp", "fp", "fn")) == (expected, 0, 0)
