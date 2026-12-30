"""Regression checks for scope, scales and bounded counts in evidence and slides."""
import pytest

from presentation_ml.source_document import build_source_payload, text_blocks
from presentation_ml.verification import verify_document


def packet(text):
    return build_source_payload(text_blocks(text))


def fact(text):
    item, = packet(text)['source_facts']
    assert item['quote'] == text
    assert text[item['source']['start']:item['source']['stop']] == text
    return item


def verdict(source, claim):
    item, = verify_document(text_blocks(source), {'slides': [{'body': claim, 'id': 's'}]})
    return item.verdict


@pytest.mark.parametrize('bound', [
    'около', 'более', 'не более', 'менее', 'не менее', 'примерно', 'свыше',
])
def test_bound_is_not_lost(bound):
    source = f'В 2023 году завод выпустил {bound} 45 станков.'
    assert fact(source)['qualifiers'] == dict(period='2023 году', value='45', bound=bound)
    assert verdict(source, source) == 'SUPPORTED'
    assert verdict(source, source.replace(bound + ' ', '')) != 'SUPPORTED'


@pytest.mark.parametrize('source,bound', [
    ('За 2023 год фабрика отгрузила примерно 74 комплекта.', 'примерно'),
    ('В 2021 году мощность двигателя равнялась примерно 12 кВт.', 'примерно'),
    ('В 2023 году объём составил не менее 4 л.', 'не менее'),
    ('Выручка составила около 5 млн рублей.', 'около'),
])
def test_approximation_preserved_instead_of_exact_fallback(source, bound):
    assert fact(source)['qualifiers']['bound'] == bound
    assert verdict(source, source.replace(bound + ' ', '')) != 'SUPPORTED'


def test_scale_model_and_bound_are_separate():
    text = 'В 2023 году завод выпустил не менее 40 тысяч тракторов Orion.'
    item = fact(text)
    assert item['target'] == 'тракторов Orion'
    assert item['qualifiers'] == dict(period='2023 году', value='40', unit='тысяч',
                                      bound='не менее')
    assert verdict(text, text.replace('40 тысяч', '40000')) == 'SUPPORTED'
    assert verdict(text, text.replace('Orion', 'Delta')) != 'SUPPORTED'
    assert verdict(text, text.replace('не менее ', '')) == 'INSUFFICIENT_EVIDENCE'


def test_scaled_counts_and_plan_have_distinct_units():
    plan = 'На май 2023 года цех запланировал выпуск 7500 лодок.'
    result = 'В мае 2023 года цех выпустил более 5 тысяч лодок.'
    source = plan + ' ' + result
    items = packet(source)['source_facts']
    assert len(items) == 2
    assert items[1]['qualifiers'] == dict(value='5', scale='тысяч', unit='лодок',
                                          period='мае 2023 года', bound='более')
    assert verdict(source, result) == 'SUPPORTED'
    assert verdict(source, result.replace('5 тысяч', '5000')) == 'SUPPORTED'
    assert verdict(source, result.replace('более 5 тысяч', '5000')) == 'CONTRADICTED'


def test_count_context_distinguishes_units_models_and_thresholds():
    a = 'В 2023 году завод выпустил 5 тысяч станков.'
    b = a.replace('5 тысяч', '5000')
    assert len(packet(a + ' ' + b)['source_facts']) == 1
    assert verdict(a, b) == 'SUPPORTED'
    assert verdict(a, a.replace(' тысяч', '')) == 'CONTRADICTED'
    assert packet(a + ' ' + a.replace(' тысяч', ''))['source_conflicts']
    assert verdict(b, b.replace('станков', 'токарных станков')) != 'SUPPORTED'


def test_multiple_compatible_bounds_are_not_conflicting_exact_counts():
    a = 'В 2023 году завод выпустил более 50 грузовых автомобилей.'
    b = a.replace('50', '45')
    both = packet(a + ' ' + b)
    assert len(both['source_facts']) == 2
    assert not both.get('source_conflicts')
    assert verdict(a, b) == 'INSUFFICIENT_EVIDENCE'
    assert verdict(a, a.replace('более 50', 'свыше 50')) == 'SUPPORTED'
    assert verdict(a, a.replace('более 50', 'не более 50')) == 'CONTRADICTED'
    assert packet(a + ' ' + a.replace('более 50', 'не более 50'))['source_conflicts']


SHIP = 'В 2023 году завод отгрузил 62 комплекта запасных частей для компании АБВ.'


def test_recipient_and_compound_goods_are_both_part_of_identity():
    item = fact(SHIP)
    assert (item['subject'], item['target']) == ('завод', 'отгрузка')
    assert item['qualifiers'] == dict(period='2023 году', value='62',
                                      unit='комплекта запасных частей', recipient='компании АБВ')
    assert verdict(SHIP, SHIP) == 'SUPPORTED'
    assert verdict(SHIP, SHIP.replace('62 комплекта', '68 комплектов')) == 'CONTRADICTED'
    for other in [SHIP.replace('АБВ', 'ДЕЖ'), SHIP.replace('запасных частей', 'деталей'),
                  SHIP.replace(' для компании АБВ', '')]:
        assert verdict(SHIP, other) == 'INSUFFICIENT_EVIDENCE'
        assert len(packet(SHIP + ' ' + other)['source_facts']) == 2
        assert not packet(SHIP + ' ' + other.replace('62', '63')).get('source_conflicts')


def test_named_recipient():
    text = 'В 2023 году завод отгрузил 40 насосов для компании «Союз».'
    assert fact(text)['qualifiers']['recipient'] == 'компании «Союз»'


@pytest.mark.parametrize('count,canonical', [
    ('25 000', '25000'), ('25\u00a0000', '25000'), ('4 500 000', '4500000'),
    ('4 тыс.', '4000'), ('1,5 тысячи', '1500'), ('5 млн', '5000000'),
])
def test_different_writings_of_a_threshold(count, canonical):
    source = f'В 2023 году завод выпустил более {count} станков.'
    assert fact(source)['qualifiers']['bound'] == 'более'
    assert verdict(source, source.replace(count, canonical)) == 'SUPPORTED'


def test_abbreviated_scale_is_kept_with_count():
    text = 'В 2023 году завод выпустил 4 тыс. станков.'
    assert fact(text)['qualifiers'] == dict(period='2023 году', value='4', unit='тыс.')
    assert verdict(text, text.replace('тыс. ', '')) == 'CONTRADICTED'


def test_shift_across_an_inclusive_endpoint():
    a = 'В 2023 году прибыль до налогообложения составила не более 40 млн рублей.'
    point = a.replace('не более 40 млн', '40000 тыс.')
    assert verdict(a, point) == 'INSUFFICIENT_EVIDENCE'
    assert verdict(a, point.replace('40000', '40001')) == 'CONTRADICTED'
    assert not packet(a + ' ' + point).get('source_conflicts')
    assert packet(a + ' ' + point.replace('40000', '40001'))['source_conflicts']


def test_scaled_shipment_does_not_drop_the_recipient():
    source = 'В 2023 году завод отгрузил около 4 тысяч комплектов для компании АБВ.'
    assert fact(source)['qualifiers'] == dict(value='4', scale='тысяч', unit='комплектов',
                                              recipient='компании АБВ', bound='около',
                                              period='2023 году')
    assert verdict(source, source.replace('4 тысяч', '4000')) == 'SUPPORTED'
    assert verdict(source, source.replace('около 4 тысяч', '4000')) == 'INSUFFICIENT_EVIDENCE'


@pytest.mark.parametrize('prefix', ['', 'В 2023 году '])
@pytest.mark.parametrize('qualifier', ['до налогообложения', 'после налогообложения',
                                       'до уплаты налогов', 'после уплаты налогов'])
def test_preserve_financial_scope(prefix, qualifier):
    name = 'Прибыль ' + qualifier
    text = prefix + name + ' составила 4 млн рублей.'
    item = fact(text)
    assert item['subject'] == item['target'] == name
    assert verdict(text, text.replace(' ' + qualifier, '')) == 'INSUFFICIENT_EVIDENCE'
    assert verdict(text, text.replace('4 млн', '7 млн')) == 'CONTRADICTED'


@pytest.mark.parametrize('text', [
    'Прибыль до окончания проверки составила 45 млн рублей.',
    'Прибыль после возможного пересмотра составила 45 млн рублей.',
    'Прибыль до налогообложения могла составить 45 млн рублей.',
    'В 2023 году завод выпустил более 2 тысяч рублей.',
    'В 2023 году завод выпустил 400 тонн сырья.',
    'В 2023 году завод выпустил 25 или 27 грузовых автомобилей.',
    'В 2023 году завод выпустил от 25 до 27 грузовых автомобилей.',
    'В 2023 году завод выпустил около 20 станков и деталей.',
    'В 2023 году завод не выпустил более 17 станков.',
    'В 2023 году завод отгрузил 40 насосов для ремонта.',
    'В 2023 году завод отгрузил 40 насосов для компании АБВ или ДЕЖ.',
    'В 2023 году завод отгрузил 40 насосов для компании АБВ по плану.',
    'В 2023 году завод отгрузил 40 насосов для компании АБВ и компании ДЕЖ.',
    'В 2023 году завод выпустил 40 насосов для компании АБВ.',
    'В 2023 году завод выпустил более 3 млн.',
    'В 2023 году завод выпустил более 4,5 станков.',
    'В 2023 году завод выпустил 4 05 станков.',
    'В 2023 году завод выпустил более 4 тыс. рублей.',
    'В 2023 году завод выпустил более 4 тыс. или 5 тыс. станков.',
    'В 2023 году завод выпустил почти 5 тысяч насосов.',
    'В 2023 году доля составила около 5% или 7%.',
])
def test_no_truncated_context(text):
    assert not packet(text)['source_facts']
