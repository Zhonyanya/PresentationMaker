import json

import pytest

from presentation_ml.extraction.semantic import extraction_request
from presentation_ml.source_document import text_blocks
from tools import semantic_trial

TEXT = 'В 2023 году выручка выросла на 20%.'
SOURCE = text_blocks(TEXT)
BLOCK = SOURCE.blocks[0].id
FACT = dict(subject='выручка', relation='metric_change', target=None, direction='increase',
            period='2023 году', comparison_period=None, value='20', unit='%', bound=None,
            status='reported', negated=False, evidence=dict(block_id=BLOCK, quote=TEXT))
DECK = dict(title='Отчёт', slides=[
    dict(layout='title', title='Финансы'),
    dict(layout='text', title='Результат', body=TEXT),
    dict(layout='closing', title='Итоги', subtitle='Рост выручки'),
])


def test_pair_uses_only_local_evidence_and_checks_final_claims(tmp_path):
    sent = []

    def complete(**kwargs):
        sent.append(kwargs['payload'])
        kwargs['usage'].update(prompt_tokens=3, completion_tokens=2)
        if len(sent) == 1:
            return dict(version='semantic-v1', facts=[
                FACT | dict(direction='decrease'), FACT, FACT | dict(subject='secret'),
            ])
        return DECK

    result = semantic_trial.run(SOURCE, 'Отчёт', 3, tmp_path, complete=complete)
    assert len(sent) == 2
    assert sent[0] == extraction_request(SOURCE)['payload']
    fact, = sent[1]['source_facts']
    assert fact['qualifiers']['direction'] == 'increase'
    assert fact['source'] == dict(block_id=BLOCK, start=0, stop=len(TEXT))
    assert result['verdicts'] == {'corroborated': 1, 'rejected': 2}
    assert result['checks']['SUPPORTED'] >= 1
    assert result['sent_facts'] == 1
    assert 'secret' not in json.dumps(result)
    with pytest.raises(FileExistsError):
        semantic_trial.run(SOURCE, 'Отчёт', 3, tmp_path, complete=complete)
    assert len(sent) == 2


def test_abstention_keeps_source_but_omits_fact_hints(tmp_path):
    def complete(**kwargs):
        payload = kwargs['payload']
        if 'blocks' in payload:
            return dict(version='semantic-v1', facts=[])
        assert 'source_facts' not in payload
        assert payload['text'] == TEXT
        return DECK

    assert semantic_trial.run(SOURCE, 'Отчёт', 3, tmp_path, complete=complete)['sent_facts'] == 0


def test_v4_can_promote_a_final_text_slide_within_the_budget(tmp_path):
    def complete(**kwargs):
        if 'blocks' in kwargs['payload']:
            return dict(version='semantic-v1', facts=[])
        return DECK | dict(slides=DECK['slides'][:2] + [
            dict(layout='text', title='Итоги', body='Выручка выросла.'),
        ])

    result = semantic_trial.run(SOURCE, 'Отчёт', 3, tmp_path, complete=complete)
    assert result['state'] == 'complete'


@pytest.mark.parametrize('bad', [None, dict(version='semantic-v1', facts=[]), {'facts': []}])
def test_bad_provider_result_stops_without_retry(tmp_path, bad):
    calls = []

    def complete(**kwargs):
        calls.append(1)
        if bad is None:
            raise TimeoutError('secret')
        return bad

    with pytest.raises((ValueError, TimeoutError)):
        semantic_trial.run(SOURCE, 'Отчёт', 3, tmp_path, complete=complete)
    assert len(calls) == (2 if bad and 'version' in bad else 1)
    with pytest.raises(FileExistsError):
        semantic_trial.run(SOURCE, 'Отчёт', 3, tmp_path, complete=complete)
    assert 'secret' not in ''.join(f.read_text() for f in tmp_path.glob('*.json'))


def test_indexed_variant_recovers_quote_and_rejects_bad_indices(tmp_path):
    observed = []

    def complete(**kwargs):
        observed.append(kwargs['payload'])
        if len(observed) == 1:
            row = {k: v for k, v in FACT.items() if k != 'evidence'}
            return dict(version='semantic-v2', facts=[row | {'sentence': i}
                        for i in [True, 0, 7, 1]])
        return DECK

    result = semantic_trial.run(SOURCE, 'Отчёт', 3, tmp_path, complete=complete, indexed=True)
    assert observed[0]['sentences'] == [{'id': 1, 'text': TEXT}]
    assert observed[1]['source_facts'][0]['quote'] == TEXT
    assert result['verdicts'] == {'rejected': 3, 'corroborated': 1}


def test_unconfirmed_interpretation_cannot_enter_source_facts_or_change_quote(tmp_path):
    phrase = 'За год новая линия фабрики обеспечила экономию 45 млн рублей.'
    observed = []

    def complete(**kwargs):
        observed.append(kwargs['payload'])
        if len(observed) == 1:
            fields = {k: v for k, v in FACT.items() if k != 'evidence'}
            return dict(version='semantic-v2', facts=[
                fields | dict(sentence=1, subject='экономию', relation='metric_observation',
                              period=None, direction=None, unit='млн рублей', value=value)
                for value in ('999', '45')])
        return DECK

    stats = semantic_trial.run(text_blocks(phrase), 'Тест', 3, tmp_path,
                               complete=complete, indexed=True)
    assert observed[1]['source_passages'] == [phrase]
    assert 'source_facts' not in observed[1] and '999' not in json.dumps(observed[1])
    assert stats['verdicts'] == {'review': 1, 'rejected': 1}
