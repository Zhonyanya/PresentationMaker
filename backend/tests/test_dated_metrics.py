"""Transfer and abstention checks written without reserve article text."""

import pytest

from presentation_ml.extraction.dated_metrics import dated_metrics
from presentation_ml.source_document import prepare_evidence, text_blocks
from presentation_ml.verification import verify_document

PAIR = ('Расходы лаборатории в 2024 году выросли на 12% по сравнению с 2023 годом '
        'и составили 42 млн рублей.')


@pytest.mark.parametrize(('metric', 'verb', 'level'), [
    ('Расходы лаборатории', 'выросли', '42 млн рублей'),
    ('Площадь парка', 'увеличилась', '70 м²'),
    ('Время ожидания', 'сократилось', '14 минут'),
    ('Объём поставок', 'снизился', '16 тыс. тонн'),
])
def test_shared_subject_separate_measures(metric, verb, level):
    text = f'{metric} в марте 2025 года {verb} на 6% по сравнению с мартом 2024 года до {level}.'
    change, observed = dated_metrics(text)
    assert change.subject == observed.subject == metric
    assert dict(change.qualifiers)['comparison_period'] == 'мартом 2024 года'
    assert dict(change.qualifiers)['unit'] == '%'
    assert 'comparison_period' not in dict(observed.qualifiers)
    assert dict(observed.qualifiers)['direction'] == (
        'increase' if verb in ('выросли', 'увеличилась') else 'decrease'
    )
    assert ' '.join(dict(observed.qualifiers)[k] for k in ('value', 'unit')) == level


def test_atomic_evidence_and_verification():
    source = text_blocks(PAIR)
    graph, packet = prepare_evidence(source, limit=1)
    assert len(graph.edges) == 2 and not packet
    assert all(e.span == (0, len(PAIR)) and e.quote == PAIR for e in graph.edges)
    for value, expected in [('42', 'SUPPORTED'), ('43', 'CONTRADICTED')]:
        deck = {'slides': [{'id': 's', 'body': PAIR.replace('42', value)}]}
        checks = verify_document(source, deck, graph=graph)
        assert [c.verdict for c in checks] == ['SUPPORTED', expected]


@pytest.mark.parametrize('bad', [
    PAIR.replace('2023', '2024'), PAIR.replace('2023', '2026'),
    PAIR.replace('Расходы', 'Ожидаемые расходы'), PAIR.replace('выросли', 'не выросли'),
    PAIR.replace('12%', 'примерно 12%'), PAIR.replace('12%', '-12%'),
    PAIR.replace('выросли', 'выросла'), PAIR.replace('составили', 'составила'),
    PAIR.replace('Расходы лаборатории', 'Доходы и расходы'),
    PAIR.replace('и составили', 'а расходы составили'),
    PAIR.replace('и составили', 'и могут составить'),
    PAIR.replace('млн рублей', 'млн рублей или евро'),
    PAIR.replace('42 млн рублей', '42 неизвестных единицы'),
    PAIR[:-1] + ', если расчёты верны.', PAIR[:-1] + '?',
    'По прогнозу, ' + PAIR, '«' + PAIR + '»',
])
def test_reject_ambiguous_measurements(bad):
    assert not dated_metrics(bad)


def test_period_and_bound_survive_attribution():
    text = 'За 2022 год выручка мастерской составила более 70 млн рублей, сообщила дирекция.'
    result, = dated_metrics(text)
    assert dict(result.qualifiers) == dict(period='2022 год', value='70',
                                           unit='млн рублей', bound='более')
