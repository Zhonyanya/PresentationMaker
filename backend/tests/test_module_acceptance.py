from app.presentations.source_blocks import SourceDocument, TableBlock
from tools.module_acceptance import control, trace


def test_known_shape_reaches_request_with_period_and_address():
    result = control(0)
    assert result["facts"] == 4
    for check in result["checks"]:
        assert all(check[k] for k in ("imported", "text", "anchor", "graph", "selected", "fact"))


def test_identical_values_do_not_override_label_address_or_period():
    table = TableBlock("values", (
        ("Показатель", "2024 г., млн руб.", "в % к 2023 г."),
        ("Объём", "110", "110"), ("Доход", "135", "110"),
    ), 2)
    result = trace(SourceDocument((table,)), table, [
        (2, 3, "Объём", "110", {"unit": "%"}),
        (2, 2, "Объём", "110", {"unit": "%"}),
        (3, 3, "Объём", "110", {"unit": "%"}),
        (2, 3, "Объём", "110", {"period": "2021 г."}),
        (2, 4, "Объём", "110", {}),
    ])
    for key in ("graph", "selected", "fact"):
        assert [c[key] for c in result["checks"]] == [True, False, False, False, False]


def test_complex_table_preserves_text_but_has_no_addressed_observations():
    table = TableBlock("grouped", (
        (None, "Продажи", "Отгрузка", None, "Запасы"),
        (None, None, "всего", "в том числе экспорт", None),
        ("Изменение", "2%", "11%", "3%", "4%"),
    ), 1)
    result = trace(SourceDocument((table,)), table, [(3, 3, "Изменение", "11%", {})])
    check, = result["checks"]
    assert result["preserved"] and result["comparable"]
    assert check["imported"] and check["text"] and check["anchor"]
    assert result["edges"] == result["selected"] == result["facts"] == 0


def test_distinguish_selection_budget_from_missing_graph_edges():
    names = ("Доход", "Расход", "Продажи", "Отгрузка", "Выручка", "Закупки", "Выпуск")
    data = tuple((name, str(100+i), str(120+i)) for i, name in enumerate(names))
    table = TableBlock("many", (("Показатель", "2024 г., млн руб.", "в % к 2023 г."), *data), 1)
    probes = [(i, j, row[0], row[j-1], {"value": row[j-1]})
              for i, row in enumerate(data, 2) for j in (2, 3)]
    result = trace(SourceDocument((table,)), table, probes)
    assert sum(c["graph"] for c in result["checks"]) == 14
    assert sum(c["selected"] for c in result["checks"]) == 12
    assert all(c["fact"] == c["selected"] for c in result["checks"])
