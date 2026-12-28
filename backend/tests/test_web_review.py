from types import SimpleNamespace
from unittest.mock import AsyncMock
from uuid import uuid4

import pytest

from app.core.errors import AppError
from app.presentations import routes
from presentation_ml.slide_review import collect, review
from presentation_ml.source_document import text_blocks


def test_untrusted_output_is_isolated():
    issue = dict(fragment='Выручка', source=1, verdict='CONTRADICTED', reason='metric')
    batch = [dict(id=i, text='Выручка — 12 млн.') for i in range(1, 7)]
    citation = SimpleNamespace(text='Цитата', block_id='a', page=1, start=0, stop=6)
    rows = [dict(id=1, issues=[issue]), dict(id=2, issues=[issue | {'source': 3}]),
            dict(id=3, issues=[issue | {'fragment': 'придумано'}]),
            dict(id=4, issues=[]), dict(id=4, issues=[]), dict(id=5, issues=[])]
    n, flags = collect(rows, batch, {i: [citation] for i in range(1, 7)})
    assert n == 2 and len(flags) == 1
    assert flags[0]['quote'] == 'Цитата'


def test_notes_excluded_and_missing_evidence_visible():
    def provider(key, batch):
        assert len(batch) == 1 and 'секрет' not in str(batch)
        return [dict(id=batch[0]['id'], issues=[])]
    result = review(text_blocks('Стоимость топлива выросла на 5%.'),
                    dict(title='Топливо', body='Биоразнообразие', notes='секрет'),
                    'fake', provider)
    assert result == dict(issues=[], checked=1, skipped=1)


@pytest.fixture
def anyio_backend():
    return 'asyncio'


@pytest.mark.anyio
async def test_stale_review_never_sent(monkeypatch):
    user = SimpleNamespace(id=uuid4())
    item = SimpleNamespace(document={'slides': [{}]}, document_token='new')
    owned = AsyncMock(return_value=item)
    monkeypatch.setattr(routes, 'owned_presentation', owned)
    monkeypatch.setattr(routes, 'rate_limit', AsyncMock())
    db, identifier = AsyncMock(), uuid4()
    with pytest.raises(AppError) as exc:
        await routes.review_slide(identifier, routes.ReviewRequest(slide=1, document_token='old'),
                                  db, user, None)
    owned.assert_awaited_once_with(db, user.id, identifier)
    assert exc.value.code == 'STALE_REVIEW'
