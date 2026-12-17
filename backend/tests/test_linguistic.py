import json
from dataclasses import asdict

import pytest

from app.presentations.source_blocks import IllustrationBlock, SourceDocument, TableBlock, TextBlock
from presentation_ml.extraction import linguistic as ling
from tools.linguistic_report import main, summarize


def test_source_offsets_and_links_are_local_to_each_sentence():
    text = '  В 2025 году завод выпустил 120 станков.\r\nЗавод вырос!  '
    other = '📌  Ёлки росли у реки.'
    source = SourceDocument((
        TextBlock('a', text, 4), TableBlock('table', (('42',),), 4),
        IllustrationBlock('photo', 'p5', 'Описание снимка', 5),
        TextBlock('empty', '  ', 5), TextBlock('b', other, 5),
    ))
    results = list(ling.analyze_source(source))
    assert [(s.block_id, s.page) for s in results] == [('a', 4), ('a', 4), ('b', 5)]
    for s in results:
        original = {'a': text, 'b': other}[s.block_id]
        assert original[s.start:s.stop] == s.text
        assert s.issue is None
        assert [t.id for t in s.tokens] == list(range(1, len(s.tokens) + 1))
        assert sum(t.head is None for t in s.tokens) == 1
        for t in s.tokens:
            assert s.start <= t.start < t.stop <= s.stop
            assert original[t.start:t.stop] == t.text
            assert t.head is None or 1 <= t.head <= len(s.tokens)
    first = {t.text: t for t in results[0].tokens}
    assert first['завод'].head == first['выпустил'].id
    assert first['завод'].relation == 'nsubj'
    assert first['120'].head == first['станков'].id
    assert first['станков'].lemma == 'станок'
    assert first['выпустил'].pos == 'VERB'
    assert dict(first['выпустил'].features)['Tense'] == 'Past'
    assert results[1].start == text.index('Завод')
    assert results[-1].tokens[-1].stop == other.index('.') + 1
    assert list(ling.analyze_source(source)) == results


def test_lazy_limits_and_no_joining_distant_fragments(monkeypatch):
    def unexpected():
        pytest.fail('Loaded models for empty or oversized input')

    monkeypatch.setattr(ling, '_models', unexpected)
    long = 'раз ' * (ling.MAX_TOKENS + 1)
    source = SourceDocument((TextBlock('1', ' '), TextBlock('2', long)))
    skipped, = ling.analyze_source(source)
    assert skipped.issue == 'too_many_tokens' and not skipped.tokens
    assert skipped.block_id == '2' and skipped.page is None
    assert skipped.text == long.strip()
    assert not list(ling.analyze_source(SourceDocument((TableBlock('a', (('1',),)),))))


def test_oversized_input_keeps_the_next_sentence_and_exact_position():
    text = 'А' * (ling.MAX_CHARS + 1) + '. Корабль прибыл.'
    a, b = ling.analyze_source(SourceDocument((TextBlock('a', text),)))
    assert a.issue == 'too_many_characters'
    assert b.start == text.index('Корабль') and b.tokens[0].text == 'Корабль'


def test_ocr_noise_in_one_word_does_not_break_later_sentences():
    text = 'дом' + '-то' * 600 + '. Завод работает.'
    bad, good = ling.analyze_source(SourceDocument((TextBlock('ocr', text),)))
    assert bad.issue == 'token_too_long' and not bad.tokens
    assert good.issue is None and good.tokens[0].text == 'Завод'


@pytest.mark.parametrize('heads', [(None, 3, 2), (None, None), (None, 7), (1,), ()])
def test_bad_dependency_graph_is_not_a_valid_tree(heads):
    assert not ling.valid_tree(heads)


def test_diagnostic_summary_does_not_expose_source():
    sample = [{'id': 'case', 'pages': ['Пилот записал результат.']},
              {'id': 'table', 'source': {'blocks': [
                  {'id': 'x', 'kind': 'table', 'rows': [['Конфиденциально']]}
              ]}}]
    report = summarize(sample)
    assert report['cases'] == 2 and report['text_blocks'] == 1
    assert report['analyzed'] == 1 and report['tokens'] == 4
    assert report['issues'] == {}
    assert 'Пилот' not in str(report) and 'Конфиденциально' not in str(report)
    parsed, = ling.analyze_source(SourceDocument((TextBlock('p', sample[0]['pages'][0]),)))
    assert asdict(parsed)['tokens'][0]['start'] == 0


@pytest.mark.parametrize('bad_input', [
    [{'id': 'case', 'source': {'blocks': [
        {'id': 'dup', 'kind': 'text', 'text': 'PRIVATE_SOURCE_123'},
        {'id': 'dup', 'kind': 'text', 'text': 'PRIVATE_SOURCE_123'},
    ]}}],
    [{'id': 'case', 'pages': 'PRIVATE_SOURCE_123'}],
    [{'id': 'case', 'pages': ['PRIVATE_SOURCE_123'], 'source': None}],
    [{'id': 'case', 'pages': []}],
])
def test_invalid_report_never_prints_source(tmp_path, monkeypatch, capsys, bad_input):
    source = tmp_path / 'case.json'
    source.write_text(json.dumps(bad_input), encoding='utf-8')
    monkeypatch.setattr('sys.argv', ['report', '--cases', str(source)])
    with pytest.raises(SystemExit) as exc:
        main()
    assert exc.value.code == 2
    captured = capsys.readouterr()
    assert 'Invalid or unreadable corpus' in captured.err
    assert 'PRIVATE_SOURCE_123' not in captured.err + captured.out
