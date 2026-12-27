from types import SimpleNamespace

import pytest

from tools.slide_diagnostics import assess, summarize

SLIDES = [{'id': 'b'}, {'id': 'a'}]
REVIEW = dict(issues_by_slide={'2': ['x', 'y']}, claims_by_slide=[1, 2],
              claims=3, unsupported=2)


def test_checks_are_not_claims_and_slide_is_counted_once():
    checks = [
        SimpleNamespace(slide_id='a', verdict='CONTRADICTED', reason='direction'),
        SimpleNamespace(slide_id='a', verdict='UNVERIFIED', reason='heading_status'),
        SimpleNamespace(slide_id='b', verdict='UNVERIFIED', reason='unsupported'),
    ]
    report = summarize(assess(SLIDES, REVIEW, checks))
    assert report['with_issues'] == 1
    assert report['policies']['specific'] == dict(flagged=1, with_issues=1, issues_on_flagged=2)
    assert report['policies']['any_uncertainty']['flagged'] == 2
    assert report['policies']['heading_status']['flagged'] == 1
    assert report['verdicts']['UNVERIFIED'] == 2


@pytest.mark.parametrize('bad', [
    {'issues_by_slide': {'0': ['x', 'y']}}, {'unsupported': 1}, {'claims': 4},
])
def test_bad_alignment(bad):
    with pytest.raises(ValueError):
        assess(SLIDES, REVIEW | bad, [])


def test_duplicate_ids():
    with pytest.raises(ValueError):
        assess(SLIDES[:1] * 2, REVIEW, [])
