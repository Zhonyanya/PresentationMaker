import pytest

from presentation_ml.extraction import semantic
from presentation_ml.source_document import text_blocks

TEXT = 'В 2024 году выручка составила 45 млн рублей.'


def assess(text=TEXT, **changes):
    row = dict(sentence=1, subject='Выручка', relation='metric_observation',
               target=None, direction=None, status='reported', period='2024 год',
               comparison_period=None, negated=False, value='45.00', unit='млн руб', bound=None)
    body = dict(version='semantic-v2', facts=[row | changes])
    src = text_blocks(text)
    assert semantic.validate_extraction(src, body, indexed=True).decisions[0].verdict == 'rejected'
    result = semantic.validate_v3(src, body)
    assert body['facts'][0] == row | changes
    return result.decisions[0]


def test_written_form_and_quote_preserved():
    decision = assess()
    assert decision.verdict == 'corroborated'
    assert decision.fact.evidence.quote == TEXT
    assert decision.fact.value == '45' and decision.fact.unit == 'млн рублей'
    assert decision.fact.period == '2024 году'


@pytest.mark.parametrize('bad', [
    dict(unit='млрд рублей'), dict(unit='рублей'), dict(unit='млн евро'), dict(value='-45'),
    dict(value='4.5'), dict(value='45e0'), dict(period='2023 год'), dict(subject='Доход'),
    dict(negated=True), dict(status='forecast'), dict(bound='около'),
])
def test_substitutions_remain_rejected(bad):
    assert assess(**bad).verdict == 'rejected'


def test_attached_percent_requires_matching_unit_and_value():
    text = 'В 2024 году выручка выросла на 10%.'
    fields = dict(relation='metric_change', direction='increase', unit=None)
    assert assess(text, value='10%', **fields).verdict == 'corroborated'
    assert assess(text, value='11%', **fields).verdict == 'rejected'
    assert assess(text.replace('%', ' п. п.'), value='10%', **fields).verdict == 'rejected'


def test_no_guessing_between_repeated_numbers():
    assert assess(TEXT[:-1] + ', а прибыль составила 45 млн рублей.').verdict == 'rejected'


def test_no_invented_bound_or_sign():
    for amount in ['более 45', 'около 45', '−45', '40–45']:
        assert assess(TEXT.replace('45', amount)).verdict == 'rejected'


def test_grouping_and_decimal_comma_use_original_spelling():
    decision = assess(TEXT.replace('45', '1 234,5'), value='1234.50')
    assert decision.fact.value == '1 234,5'


def test_month_and_acronym_are_not_interchangeable():
    assert assess(TEXT.replace('2024', 'мае 2024'), period='июне 2024 год').fact is None
    assert assess(TEXT.replace('выручка', 'МТС'), subject='мтс').fact is None


def test_semantic_duplicates_remain_single_after_normalization():
    row = dict(sentence=1, subject='выручка', relation='metric_observation',
               target=None, direction=None, status='reported', period='2024 году',
               comparison_period=None, negated=False, value='45', unit='млн рублей', bound=None)
    body = dict(version='semantic-v2', facts=[row, row | {'value': '45.0'}])
    first, second = semantic.validate_v3(text_blocks(TEXT), body).decisions
    assert first.verdict == 'corroborated' and second.reason == 'duplicate'
