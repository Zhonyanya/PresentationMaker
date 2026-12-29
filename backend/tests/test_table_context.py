from dataclasses import replace

import pytest

from app.presentations.source_blocks import SourceDocument, TableBlock, TextBlock
from presentation_ml.source_document import prepare_evidence
from tools.input_audit import capture

TABLE = TableBlock(
    "grid",
    (
        (None, "Выручка за март 2024 г.", None, "Расходы на 01.04.2024"),
        (None, "всего", "в том числе экспорт", None),
        (None, "45 млн руб.", "45 млн руб.", "80 млн руб."),
        ("Прирост, м/м", "3%", "3%", "-01%"),
        ("Прирост, г/г", "9%", "9%", "1,0%"),
    ),
    7,
)
TEXT = TextBlock(
    "intro", "Выручка выросла относительно февраля на 3% и составила 45 млн рублей.", 7
)


def changes(text=TEXT, table=TABLE):
    graph, _ = prepare_evidence(SourceDocument((text, table)), limit=None)
    return [edge for edge in graph.edges if edge.table_column]


def test_only_corroborated_change_reaches_request_with_both_headers():
    payload, _ = capture(SourceDocument((TEXT, TABLE)))
    (fact,) = [f for f in payload["source_facts"] if f["source"]["block_id"] == TABLE.id]
    assert fact["source"] == dict(block_id="grid", page=7, row=4, column=2)
    assert fact["subject"] == fact["target"] == "Выручка"
    assert fact["qualifiers"] == dict(
        delta="3", unit="%", direction="increase", period="за март 2024 г.", basis="м/м"
    )
    assert fact["header_path"] == [
        dict(row=1, column=2, text=TABLE.rows[0][1]),
        dict(row=2, column=2, text="всего"),
    ]
    assert fact["support"] == dict(
        block_id="intro", page=7, start=0, stop=len(TEXT.text), quote=TEXT.text
    )
    assert fact["source_row"] == ["Прирост, м/м", "3%", None, None]
    assert fact["source_header"] == list(TABLE.rows[0])


def test_inline_prose_and_negative_change_preserve_original_coordinates():
    quote = "Расходы за год снизились на 1,0% и составили 80 млн руб."
    rows = ((quote, None, None, None), *TABLE.rows[:-1], (*TABLE.rows[-1][:-1], "−1,0%"))
    table = replace(TABLE, rows=rows)
    payload, _ = capture(SourceDocument((table,)))
    (fact,) = payload["source_facts"]
    assert fact["source"]["row"] == 6 and fact["source"]["column"] == 4
    assert fact["source_header"] == list(TABLE.rows[0])
    assert fact["support"] == dict(
        block_id="grid", page=7, row=1, column=1, quote=quote, start=0, stop=len(quote)
    )
    assert fact["qualifiers"] == dict(
        delta="1,0", unit="%", direction="decrease", period="на 01.04.2024", basis="г/г"
    )


@pytest.mark.parametrize(
    ("old", "new"),
    [
        ("выросла", "снизилась"),
        ("выросла", "не выросла"),
        ("выросла", "вырастет"),
        ("выросла", "предположительно выросла"),
        ("февраля", "января"),
        ("относительно февраля ", ""),
        ("февраля", "февраля 2022 года"),
        ("3%", "13%"),
        ("3%", "3 п.п."),
        ("3%", "3% или 4%"),
        ("45 млн", "45 млрд"),
        ("45 млн", "145 млн"),
        ("Выручка", "Выручка филиала"),
        ("Выручка", "Прибыль"),
        ("Выручка", "Выручка и прибыль"),
        ("Выручка", "По прогнозу выручка"),
        ("и составила", "а прибыль составила"),
    ],
)
def test_near_matches_are_not_confirmation(old, new):
    assert not changes(replace(TEXT, text=TEXT.text.replace(old, new)))


def test_no_borrowing_across_pages_missing_signs_or_untrusted_grids():
    assert not changes(replace(TEXT, page=8))
    assert not changes(table=replace(TABLE, comparable=False))
    assert not changes(
        replace(TEXT, text="Расходы за год снизились на 1,0% и составили 80 млн руб.")
    )
    assert not changes(
        replace(TEXT, text="Расходы выросли относительно марта на 1% и составили 80 млн руб.")
    )
    assert not changes(table=replace(TABLE, rows=(*TABLE.rows, TABLE.rows[3])))
    assert not changes(
        table=replace(TABLE, rows=(TABLE.rows[0], (None, None, "экспорт", None), *TABLE.rows[2:]))
    )


def test_plan_and_actual_keep_their_own_parent_without_inventing_facts():
    table = TableBlock(
        "budget",
        (
            ("Показатель", "2024", None, "2025", None),
            (None, "План", "Факт", "План", "Факт"),
            ("Спрос, шт.", "80", "70", "90", "91"),
        ),
        2,
    )
    payload, _ = capture(SourceDocument((table,)))
    assert not payload.get("source_facts")
    (context,) = payload["table_headers"]
    assert context["block_id"] == "budget"
    assert context["columns"][-1] == dict(
        column=5,
        role="actual",
        path=[
            dict(row=1, column=4, text="2025"),
            dict(row=2, column=5, text="Факт"),
        ],
    )
    broken = replace(table, rows=(table.rows[0], (None, "План", None, "План", None), table.rows[2]))
    assert not capture(SourceDocument((broken,)))[0].get("table_headers")


def test_common_heading_preserves_scale_sign_and_both_column_addresses():
    table = TableBlock("pair", (("Баланс,\nтыс. евро", None), ("План", "Факт"),
                                ("−51,3", "-6,2")), 4)
    payload, _ = capture(SourceDocument((TextBlock("lead", "Данные.", 4), table)))
    header, = payload["table_headers"]
    assert header["fragment"] == "block-2" and header["page"] == 4
    assert header["leading_columns"] == [] and header["first_data_row"] == 3
    assert [c["role"] for c in header["columns"]] == ["plan", "actual"]
    assert header["columns"][1]["path"][0] == dict(row=1, column=1, text=table.rows[0][0])
    assert "−51,3\t-6,2" in payload["text"]
    assert not payload.get("source_facts")


def test_multiple_identifiers_and_percentage_are_distinct_from_actual():
    table = TableBlock("activity", (
        ("Код", "Показатель", "II квартал", None, None),
        (None, None, "План", "Факт", "% выполнения"),
        ("07", "Охват, %", "≥80", "88", "110%"),
    ), 8)
    payload, _ = capture(SourceDocument((table,)))
    header, = payload["table_headers"]
    assert header["leading_columns"] == [
        dict(row=1, column=1, text="Код"), dict(row=1, column=2, text="Показатель"),
    ]
    assert [c["role"] for c in header["columns"]] == ["plan", "actual", "percent"]
    assert header["columns"][-1]["path"] == [
        dict(row=1, column=3, text="II квартал"), dict(row=2, column=5, text="% выполнения"),
    ]
    assert "07\tОхват, %\t≥80\t88\t110%" in payload["text"]
    assert not payload.get("source_facts")


@pytest.mark.parametrize("sub", [
    ("План", None, "%"), ("Факт", "План", "%"), ("План", "Факт", "Отклонение"),
    ("План", "Факт", "Ставка, %"), ("План", "Факт", None),
])
def test_uncertain_column_owner_is_not_guessed(sub):
    table = TableBlock("bad", (("Статья", "Год", None, None),
                               (None, *sub), ("А", "4", "5", "6")), 1)
    assert not capture(SourceDocument((table,)))[0].get("table_headers")


def test_prior_period_remains_a_separate_column_after_intro():
    table = TableBlock("annual", (
        ("Приложение", None, None, None),
        ("Показатель", "2023, шт.", "2024", None),
        (None, None, "План", "Факт"),
        ("Заказы", "84", "90", "91"),
    ), 1)
    header, = capture(SourceDocument((table,)))[0]["table_headers"]
    assert header["first_data_row"] == 4
    assert header["leading_columns"][1] == dict(row=2, column=2, text="2023, шт.")
    assert header["columns"][0]["path"][0] == dict(row=2, column=3, text="2024")


def test_one_sentence_cannot_choose_between_years():
    rows = tuple((*row, row[1]) for row in TABLE.rows)
    rows = ((*rows[0][:-1], "Выручка за март 2025 г."), (None, *rows[1][1:-1], None), *rows[2:])
    assert not changes(table=replace(TABLE, rows=rows))


@pytest.mark.parametrize(("before", "accepted"), [
    ("73,4", True), ("90", False), ("25", False),
])
def test_annual_rate_must_agree_with_printed_levels(before, accepted):
    rows = (*TABLE.rows[:-1], (*TABLE.rows[-1][:-1], "9%"))
    quote = (f"Расходы за год возросли с {before} до 80 млн руб. "
             "(годовой темп прироста составил 9%).")
    edges = changes(replace(TEXT, text=quote), replace(TABLE, rows=rows))
    assert bool(edges) == accepted


def test_header_metadata_is_limited_to_visible_tables_and_bounded():
    from presentation_ml.source_document import table_headers

    tables = tuple(replace(TABLE, id=f"tab-{i}") for i in range(20))
    source = SourceDocument(tables)
    assert table_headers(source, set()) == []
    assert [h["block_id"] for h in table_headers(source, {"tab-4"})] == ["tab-4"]
    headers = table_headers(source, {t.id for t in tables})
    assert sum(len(h["columns"]) for h in headers) == 30
