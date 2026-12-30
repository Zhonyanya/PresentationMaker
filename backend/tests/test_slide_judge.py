import json

import pytest

from tools.judge_alignment import aligned
from tools.slide_judge import Issue, make_batch, validate


def test_alignment_requires_specific_fragment_category_and_source():
    issue = Issue(fragment='15%', verdict='INSUFFICIENT_EVIDENCE', reason='status', source=1)
    text = '15% и 700'
    assert aligned(text, issue, 'status', [(0, 3)], 1)
    assert not aligned(text, issue, 'status', [(6, 9)], 1)
    assert not aligned(text, issue, 'metric', [(0, 3)], 1)
    assert not aligned(text, issue, 'status', [(0, 3)], 2)
    assert not aligned(text * 2, issue, 'status', [(0, 3)], 1)


def test_split_keeps_original_addresses_and_quotes():
    data = [(None, 'Цена 1.5 млн руб. на год. Рост 2%.', ['source'])] * 5
    batch, positions = make_batch(data, 4, True)
    assert len(batch) == 2
    assert batch[1]['text'] == 'Рост 2%.'
    assert positions[2] == (5, data[4][1].index('Рост'))
    assert batch[1]['quotes'] == batch[0]['quotes'] == ['source']
    original, _ = make_batch(data, 4)
    assert original == [dict(id=5, text=data[4][1], quotes=['source'])]

BATCH = [dict(id=1, text='Рост 15%', quotes=['Прогноз роста 15%'])]


@pytest.mark.parametrize('bad', [dict(source=2), dict(fragment='16%'), dict(source=True)])
def test_validate_links(bad):
    issue = dict(fragment='Рост', source=1, verdict='INSUFFICIENT_EVIDENCE', reason='status')
    row = dict(id=1, issues=[issue])
    assert validate(json.dumps(dict(rows=[row])), BATCH)
    for rows in [[], [row, row], [dict(id=1, issues=[issue | bad])]]:
        with pytest.raises(ValueError):
            validate(json.dumps(dict(rows=rows)), BATCH)
