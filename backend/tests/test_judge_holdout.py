from collections import Counter

import pytest

from tools.judge_holdout import build, deduplicate, sha


def fixture_data():
    docs = {str(i): {'paragraphs': [str(i)]} for i in range(12)}
    pairs = [dict(document=k, expected=label, kind=kind, paragraph=1,
                  quote_sha256=sha(k.encode()), template=k + kind + ' {}',
                  original='контроль', change='замена', explanation='причина')
             for k in docs for label, kind in [('CONTRADICTED', 'period'),
                                               ('INSUFFICIENT_EVIDENCE', 'scope')]]
    return docs, pairs


def test_blind_schedule():
    docs, pairs = fixture_data()
    batches, answers = build(docs, pairs)
    assert (batches, answers) == build(docs, pairs)
    assert len(batches) == 12
    assert Counter(row['id'] for b in batches for row in b) == Counter(answers.keys())
    for batch in batches:
        assert len({answers[r['id']]['document'] for r in batch}) == len(batch) == 4
        assert all(set(r) == {'id', 'text'} for r in batch)


@pytest.mark.parametrize('bad', [
    {'quote_sha256': 'wrong'}, {'paragraph': 0}, {'change': 'контроль'},
    {'template': '{} {}'}, {'explanation': ''}, {'kind': 'status'},
])
def test_bad_annotation(bad):
    docs, pairs = fixture_data()
    pairs[0].update(bad)
    with pytest.raises(ValueError):
        build(docs, pairs)


def test_block_reposted_text():
    docs = {'a': dict(url='https://a.example/one', paragraphs=['Ещё два три четыре пять'])}
    prior = [dict(url='https://b.example/two', text='еще два ТРИ четыре пять шесть')]
    with pytest.raises(ValueError, match='duplicate'):
        deduplicate(docs, prior)
