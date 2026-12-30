from itertools import chain

import pytest

from app.presentations.source_blocks import SourceDocument, TableBlock, TextBlock
from presentation_ml.extraction.concepts import extract_terms, noun_groups, rank_concepts
from presentation_ml.extraction.linguistic import Sentence, Token


def test_genitive_subtree_and_conjunction_have_exact_boundaries():
    text = 'Ёмкость аккумулятора и мощность двигателя'
    tags = [
        ('Ёмкость', 'ёмкость', 'NOUN', None, 'root', 'Nom'),
        ('аккумулятора', 'аккумулятор', 'NOUN', 1, 'nmod', 'Gen'),
        ('и', 'и', 'CCONJ', 4, 'cc', ''),
        ('мощность', 'мощность', 'NOUN', 1, 'conj', 'Nom'),
        ('двигателя', 'двигатель', 'NOUN', 4, 'nmod', 'Gen'),
    ]
    tokens = tuple(
        Token(i, 50 + text.index(w), 50 + text.index(w) + len(w), w, lemma, pos,
              (('Case', case),), head, rel)
        for i, (w, lemma, pos, head, rel, case) in enumerate(tags, 1)
    )
    s = Sentence('src', 2, 50, 50 + len(text), text, tokens)
    groups = list(noun_groups(s))
    assert [g.text for g in groups] == ['Ёмкость аккумулятора', 'мощность двигателя']
    assert groups[0].lemmas == ('ёмкость', 'аккумулятор')
    assert all(text[g.start - 50:g.stop - 50] == g.text for g in groups)
    assert not list(noun_groups(Sentence('src', 2, 0, 3, 'раз', (), 'invalid_tree')))


def test_inflected_mentions_merge_and_keep_separate_addresses():
    source = SourceDocument((
        TextBlock('a', 'Солнечная энергия питает станцию.', 1),
        TextBlock('b', 'Запасы солнечной энергии растут.', 2),
        TextBlock('c', 'Мы используем солнечную энергию.', 3),
        TableBlock('table', (('Батареи', '6 кг'),), 4),
    ))
    result = extract_terms(source, limit=10)
    concept, = [c for c in result.concepts if c.lemmas == ('солнечный', 'энергия')]
    assert [(g.block_id, g.page) for g in concept.mentions] == [('a', 1), ('c', 3)]
    assert not any(g.block_id == 'table' for g in result.groups)
    assert result.quantities[0].row == 1
    assert result.concepts == rank_concepts(result.groups, limit=10)
    assert rank_concepts(result.groups, limit=1) == result.concepts[:1]
    assert set(chain.from_iterable(c.mentions for c in result.concepts)) == set(result.groups)


def test_failed_sentence_does_not_hide_values_or_discard_other_blocks():
    source = SourceDocument((TextBlock('a', 'М' * 4300 + ' 8 кг.'),
                             TextBlock('b', 'Система работает.')))
    result = extract_terms(source)
    assert len(result.issues) == 1 and result.issues[0].block_id == 'a'
    assert [q.text for q in result.quantities] == ['8 кг']
    assert any(g.text == 'Система' for g in result.groups)


def test_no_cross_preposition_phrases_or_separate_units():
    source = SourceDocument((TextBlock('p', 'Масса груза на складе составила 3 кг.'),))
    report = extract_terms(source)
    assert 'Масса груза' in [g.text for g in report.groups]
    assert all(' на ' not in g.text and g.text != 'кг' for g in report.groups)
    assert not rank_concepts((), limit=3)
    with pytest.raises(ValueError):
        rank_concepts(report.groups, limit=0)
