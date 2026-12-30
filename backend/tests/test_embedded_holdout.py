from app.presentations.source_blocks import SourceDocument, TableBlock, TextBlock
from tools.embedded_holdout import score

EXPECT = {"cols": 2, "pairs": [[0, "Item", 1, "1 234"]], "before": "Above", "after": "Below"}
ROW = ("Item", "1234")


def test_requires_single_table_and_unique_key_in_its_column():
    correct = TableBlock("a", (ROW,))
    for blocks in (
        (TextBlock("x", "Item 1234"),),
        (TableBlock("a", (ROW, ("Item", "1235"))),),
        (TableBlock("a", (("Item", "1"), ("Other", "1234"))),),
        (correct, TableBlock("b", (ROW,))),
        (TableBlock("a", (("1234", "Item"),)),),
    ):
        result = score(SourceDocument(blocks), EXPECT)
        assert not result["hits"]


def test_context_must_be_on_correct_side_and_only_in_one_block():
    table = TableBlock("t", (ROW,))
    above, below = TextBlock("a", "Above"), TextBlock("b", "Below")
    result = score(SourceDocument((above, table, below)), EXPECT)
    assert result["hits"] == 1 and result["before"] and result["after"]
    result = score(SourceDocument((below, table, above)), EXPECT)
    assert not result["before"] and not result["after"]
    result = score(SourceDocument((above, table, TextBlock("c", "Above"))), EXPECT)
    assert not result["before"]
