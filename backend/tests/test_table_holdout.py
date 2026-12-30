from dataclasses import replace

import pytest

from app.presentations.source_blocks import SourceDocument, TableBlock, TextBlock, source_text
from tools.table_holdout import norm, score, summary


@pytest.fixture
def sample():
    intro = TextBlock("intro", "Оборот за год вырос на 3% и составил 80 млн рублей.", 1)
    table = TableBlock(
        "grid",
        (
            ("Справка", None, None),
            (None, "Оборот на 01.02.2025", None),
            (None, "всего", "в том числе экспорт"),
            (None, "80 млн руб.", "20 млн руб."),
            ("Прирост, г/г", "3%", "-0,3%"),
        ),
        1,
    )
    doc = SourceDocument((intro, table))
    case = dict(
        cols=3,
        probes=[
            dict(
                row=4,
                col=2,
                locator=[1, "Прирост, г/г"],
                value="3%",
                path=[[1, 2, "Оборот на 01.02.2025"], [2, 2, "всего"]],
                change=["Оборот", "на 01.02.2025", "г/г"],
            ),
            dict(
                row=4,
                col=3,
                locator=[1, "Прирост, г/г"],
                value="-0,3%",
                path=[[1, 2, "Оборот на 01.02.2025"], [2, 3, "в том числе экспорт"]],
            ),
        ],
    )
    top = dict(row=2, column=2, text=table.rows[1][1])
    paths = [
        dict(column=c, path=[top, dict(row=3, column=c, text=table.rows[2][c - 1])]) for c in (2, 3)
    ]
    payload = dict(
        text=source_text(doc),
        table_headers=[dict(block_id="grid", columns=paths)],
        source_facts=[
            dict(
                source=dict(block_id="grid", page=1, row=5, column=2),
                source_row=["Прирост, г/г", "3%", None],
                subject="Оборот",
                target="Оборот",
                status="reported",
                relation="metric_change",
                header_path=paths[0]["path"],
                support=dict(
                    block_id="intro", page=1, start=0, stop=len(intro.text), quote=intro.text
                ),
                qualifiers=dict(
                    period="на 01.02.2025", basis="г/г", direction="increase", delta="3", unit="%"
                ),
            )
        ],
    )
    return case, doc, payload


def test_separate_prompt_and_cell_coordinates_from_literal_value(sample):
    case, doc, payload = sample
    result = summary({"x": score(case, doc, payload)})
    assert result["linked"] == 2 and result["confirmed"] == 1
    assert result["swapped"] == 0
    payload["text"] = ""
    result = summary({"x": score(case, doc, payload)})
    assert result["values"] == 2 and result["linked"] == 0


def test_swapped_roles_are_not_valid_even_if_values_are_intact(sample):
    case, doc, payload = sample
    a, b = payload["table_headers"][0]["columns"]
    a["path"], b["path"] = b["path"], a["path"]
    result = summary({"x": score(case, doc, payload)})
    assert result["swapped"] == result["wrong_paths"] == 2
    assert result["values"] == 2 and result["linked"] == 0


@pytest.mark.parametrize(
    ("section", "key", "invalid"),
    [
        ("source", "row", 4),
        ("support", "start", 1),
        ("support", "quote", "Другое"),
        ("qualifiers", "delta", "30"),
        ("qualifiers", "basis", "м/м"),
        ("qualifiers", "direction", "decrease"),
        ("qualifiers", "period", "2024"),
    ],
)
def test_bad_proof_or_wrong_qualifiers_fail(sample, section, key, invalid):
    case, doc, payload = sample
    payload["source_facts"][0][section][key] = invalid
    result = summary({"x": score(case, doc, payload)})
    assert result["linked"] == 2 and not result["confirmed"] and result["unreviewed"] == 1


def test_missing_table_and_ambiguous_label_stay_in_denominator(sample):
    case, doc, payload = sample
    intro, table = doc.blocks
    duplicate = replace(table, rows=(*table.rows, table.rows[-1]))
    for d in (SourceDocument((intro,)), SourceDocument((intro, duplicate))):
        result = summary({"x": score(case, d, payload)})
        assert result["cells"] == 2 and not result["values"] and not result["passed"]


def test_spelling_retains_bound_minus_and_decimal_separator():
    assert norm("− 0,3%") == norm("-0,3%")
    assert norm("≥95") == norm(">= 95")
    assert norm("≥95") != norm("95")
    assert norm("-0,3%") != norm("0,3%")
    assert norm("1,7%") != norm("17%")
