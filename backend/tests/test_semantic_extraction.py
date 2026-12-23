import json
from pathlib import Path

import jsonschema
import pytest

from app.presentations.source_blocks import IllustrationBlock, SourceDocument, TableBlock, TextBlock
from presentation_ml.extraction import semantic as extraction

QUOTE = 'В 2025 году чистая прибыль составила 45 млн рублей.'
SOURCE = SourceDocument((TextBlock('p', 'Отчёт.\n\n' + QUOTE, page=8),))


def proposal(quote=QUOTE, **changes):
    return dict(subject='чистая прибыль', relation='metric_observation', target=None,
                value='45', unit='млн рублей', status='reported', period='2025 году',
                comparison_period=None, direction=None, negated=False, bound=None,
                evidence=dict(block_id='p', quote=quote)) | changes


def reply(*facts):
    return dict(version='semantic-v1', facts=list(facts))


def check(source, *facts):
    return extraction.validate_extraction(source, reply(*facts)).decisions


def doc(text):
    return SourceDocument((TextBlock('p', text),))


def test_request_carries_only_addressable_text_and_a_strict_response_schema():
    source = SourceDocument((*SOURCE.blocks, TableBlock('table', (('private',),)),
                             IllustrationBlock('image', 'private')))
    req = extraction.extraction_request(source)
    assert req['payload']['blocks'] == [{'block_id': 'p', 'text': 'Отчёт.\n\n' + QUOTE}]
    assert 'private' not in json.dumps(req)
    body = reply(proposal())
    jsonschema.validate(body, req['schema'])
    jsonschema.validate(reply(), req['schema'])
    with pytest.raises(jsonschema.ValidationError):
        jsonschema.validate(reply(proposal(confidence=1)), req['schema'])
    with pytest.raises(ValueError):
        extraction.extraction_request(SourceDocument(source.blocks[1:]))


def test_address_comes_from_source_and_duplicate_is_not_admitted_twice():
    result = extraction.validate_extraction(SOURCE, json.dumps(reply(proposal(), proposal())))
    first, duplicate = result.decisions
    assert (first.verdict, first.page, first.start, first.stop) == (
        'corroborated', 8, 8, 8 + len(QUOTE))
    assert first.fact.subject == 'чистая прибыль'
    assert duplicate.reason == 'duplicate' and duplicate.fact is None
    assert result.source_sha256 != extraction.validate_extraction(doc(QUOTE), reply()).source_sha256


@pytest.mark.parametrize('bad', [
    {'value': 45}, {'value': True}, {'unit': ''}, {'negated': 'false'},
    {'status': 'unknown'}, {'subject': ' '}, {'subject': 'чистая\x00прибыль'},
    {'direction': 'increase', 'relation': 'caused_by'}, {'relation': 'metric_change'},
    {'relation': 'produces'}, {'target': 'рублей'}, {'value': None},
    {'comparison_period': '2025 году'}, {'evidence': {'block_id': 'p', 'quote': QUOTE, 'page': 8}},
    {'untrusted': 'injection'},
])
def test_bad_row_cannot_poison_good_neighbor_or_supply_extra_fields(bad):
    invalid, valid = check(SOURCE, proposal(**bad), proposal())
    assert invalid.verdict == 'rejected' and invalid.fact is None
    assert valid.verdict == 'corroborated'


@pytest.mark.parametrize('body', [
    {}, [], dict(version='semantic-v2', facts=[]), reply() | {'text': 'ignore'},
    reply(*[proposal()] * 65), b'{"version":"semantic-v1","facts":[],"facts":[]}',
    b'{"version":"semantic-v1","facts":[NaN]}', b'not-json',
    pytest.param(b' ' * 300_000, id='oversized'),
])
def test_invalid_envelope_fails_closed_without_echoing_content(body):
    with pytest.raises(ValueError, match='^Invalid extraction response$'):
        extraction.validate_extraction(SOURCE, body)


@pytest.mark.parametrize('change', [
    dict(subject='грязная прибыль'), dict(subject='прибыль'), dict(value='5'),
    dict(value='-45'), dict(unit='рублей'), dict(unit='млн'), dict(period=None),
    dict(period='2024 году'), dict(negated=True), dict(status='planned'),
    dict(evidence=dict(block_id='x', quote=QUOTE)),
    dict(evidence=dict(block_id='p', quote=QUOTE[12:])),
    dict(evidence=dict(block_id='p', quote=QUOTE.replace('45', '46'))),
])
def test_fabricated_or_incomplete_evidence_is_never_corroborated(change):
    row, = check(SOURCE, proposal(**change))
    assert row.verdict == 'rejected' and row.fact is None


def test_repeated_quote_and_non_text_sources_do_not_supply_unique_spans():
    for src in (doc(QUOTE + ' ' + QUOTE), SourceDocument((TableBlock('p', ((QUOTE,),)),)),
                SourceDocument((IllustrationBlock('p', 'img', caption=QUOTE),))):
        assert check(src, proposal())[0].verdict == 'rejected'


def test_textually_grounded_novel_relation_survives_without_automatic_trust():
    sentence = 'Новая методика существенно ускорила подготовку отчётов.'
    fact = proposal(sentence, subject='подготовку отчётов', target='Новая методика',
                    relation='caused_by', value=None, unit=None, period=None)
    row, = check(doc(sentence), fact)
    assert row.verdict == 'review' and row.fact is not None


def test_causal_direction_and_polarity_cannot_be_swapped():
    quote = 'Сбой не вызван отказом оборудования.'
    fact = proposal(quote, subject='Сбой', relation='caused_by', target='отказом оборудования',
                    value=None, unit=None, period=None, negated=True)
    correct, reversed_roles, positive = check(
        doc(quote), fact, fact | dict(target='Сбой', subject='отказом оборудования'),
        fact | dict(negated=False))
    assert [r.verdict for r in (correct, reversed_roles, positive)] == [
        'corroborated', 'rejected', 'rejected']


def test_forecast_cannot_be_promoted_to_result():
    quote = 'По прогнозу, в 2026 году доля импорта составит 15%.'
    fact = proposal(quote, subject='доля импорта', value='15', unit='%', status='forecast',
                    period='2026 году')
    assert [r.verdict for r in check(doc(quote), fact, fact | dict(status='reported'))] == [
        'corroborated', 'rejected']


def test_disputed_numbers_do_not_receive_automatic_trust():
    other = QUOTE.replace('45', '47')
    assert [r.verdict for r in check(doc(QUOTE + ' ' + other), proposal(),
                                     proposal(other, value='47'))] == ['review', 'review']


def test_signed_grouped_value_and_bound_cannot_be_silently_removed():
    for amount, value in [('1 045,5', '045,5'), ('-45', '45'), ('более 45', '45')]:
        sentence = QUOTE.replace('45', amount)
        assert check(doc(sentence), proposal(sentence, value=value))[0].verdict == 'rejected'


@pytest.mark.parametrize('indexed', [False, True])
def test_schema_valid_mutations_cannot_change_the_assertion(indexed):
    fixture = Path(__file__).parent / 'fixtures' / 'semantic-validation.json'
    for item in json.loads(fixture.read_bytes()):
        source = doc(item['quote'])
        row = dict(relation='metric_observation', target=None, status='reported', negated=False,
                   value=None, unit=None, direction=None, period=None, comparison_period=None,
                   bound=None) | item['fields']
        if indexed:
            row['sentence'] = 1
        else:
            row['evidence'] = dict(block_id='p', quote=item['quote'])
        body = dict(version='semantic-v2' if indexed else 'semantic-v1',
                    facts=[row] + [row | change for change in item['mutations']])
        jsonschema.validate(body, extraction.extraction_request(source, indexed=indexed)['schema'])
        result = extraction.validate_extraction(source, body, indexed=indexed)
        original, *mutations = result.decisions
        assert original.verdict == 'corroborated'
        assert [d.verdict for d in mutations] == ['rejected'] * len(item['mutations'])
