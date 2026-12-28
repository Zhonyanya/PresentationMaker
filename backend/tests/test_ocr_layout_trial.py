from tools.ocr_layout_trial import cells, order, words


def test_repetition_does_not_replace_missing_words():
    assert words("A A B", "B B A") == {"found": 2, "expected": 3, "extra": 1}


def test_wrong_cells_with_perfect_text():
    rows = (("A", "B"), ("C", None))
    result = cells(rows, [(rows[1], rows[0])], "C A B")
    assert result["words"]["found"] == 3
    assert result["cells"] == 0
    assert not result["complete"]
    assert cells(rows, [rows], "A B C")["complete"]
    assert not cells(rows, [], "")["complete"]


def test_adjacency_requires_unique_whole_phrases_in_direction():
    lines = ("A B", "C D", "E F")
    assert order(lines, "A B\nC D\nE F")["neighbors"] == 2
    assert order(lines, "A B E F C D")["neighbors"] == 0
    assert order(lines, "A B C D C D E F")["neighbors"] == 0
    assert order(lines, "A B C E D F")["intact"] == 1
