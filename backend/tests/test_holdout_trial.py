from types import SimpleNamespace

from tools.holdout_trial import classify, summarize


def test_precedence_and_wrong_citation():
    flags = [SimpleNamespace(verdict='INSUFFICIENT_EVIDENCE', source=1),
             SimpleNamespace(verdict='CONTRADICTED', source=2)]
    assert classify(flags, [7, 8], 7) == ('CONTRADICTED', False)
    assert classify(flags, [7, 8], 8) == ('CONTRADICTED', True)
    assert classify([], [7, 8], 8) == ('SUPPORTED', False)


def test_separate_retrieval_classification_and_citation():
    control = dict(document='a', kind='scope', expected='SUPPORTED',
                   predicted='SUPPORTED', rank=1, cited=False)
    bad = dict(control, expected='INSUFFICIENT_EVIDENCE', predicted='INSUFFICIENT_EVIDENCE',
               rank=0)
    counts = summarize([control, bad])['counts']
    assert counts['top3'] == 1 and counts['correct'] == 2 and not counts['solved_pairs']
    bad.update(rank=3, cited=True)
    assert summarize([control, bad])['counts']['solved_pairs'] == 1
    bad.update(predicted='SUPPORTED')
    counts = summarize([control, bad])['counts']
    assert counts['missed'] == counts['wrong_class_with_target'] == 1
    bad.update(predicted='ERROR')
    assert summarize([control, bad])['counts']['failures'] == 1
