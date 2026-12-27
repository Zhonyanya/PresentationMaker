import json

import pytest

from tools.slide_judge import validate

BATCH = [dict(id=1, text='Рост 15%', quotes=['Прогноз роста 15%'])]


@pytest.mark.parametrize('bad', [dict(source=2), dict(fragment='16%'), dict(source=True)])
def test_validate_links(bad):
    issue = dict(fragment='Рост', source=1, verdict='INSUFFICIENT_EVIDENCE', reason='status')
    row = dict(id=1, issues=[issue])
    assert validate(json.dumps(dict(rows=[row])), BATCH)
    for rows in [[], [row, row], [dict(id=1, issues=[issue | bad])]]:
        with pytest.raises(ValueError):
            validate(json.dumps(dict(rows=rows)), BATCH)
