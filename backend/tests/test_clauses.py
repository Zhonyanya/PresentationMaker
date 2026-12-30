from dataclasses import FrozenInstanceError, replace

import pytest

from presentation_ml.extraction import clauses
from presentation_ml.extraction.clauses import split_clauses
from presentation_ml.extraction.linguistic import MAX_CHARS, MAX_TOKEN_CHARS, MAX_TOKENS

# Fixed synthetic controls. Each odd element is a literal separator in the source.
SPLITS = (
    ('Завод выпустил 90 насосов', ', а ', 'цех отгрузил 7 комплектов.'),
    ('В 2024 году завод выпустил 90 насосов', ', а ', 'в 2025 году цех отгрузил 7 комплектов.'),
    ('Цех выпустил 50 лодок', ', но ', 'отгрузил только 20.'),
    ('Завод выпустил 20 машин', ' и ', 'отгрузил 15 машин.'),
    ('Завод выпустил 20 машин', ', причём ', '12 машин отправили в Москву.'),
    ('Завод выпустил 20 машин', '; ', 'компания продала 12 машин.'),
    ('Цех выпустил 30 лодок', ', причем ', '15 из них были экспортированы в Китай.'),
    ('Завод произвёл 25 насосов', ', а ', 'мастерская отгрузила 5 комплектов',
     ' и ', 'выпустила 2 станка.'),
    ('АО «Север и Юг» выпустило 25 насосов', ', но ', 'ООО «Луч» не отгрузило 3 станка.'),
    ('Выручка выросла на 5%', ' и ', 'составила 4 млн рублей.'),
    ('Завод планировал выпустить 300 станков', ', но ', 'выпустил только 200.'),
    ('Компания продавала насосы и запасные части', ', а ', 'завод делал детали.'),
    ('Завод произвёл 20 машин', ', и ', '15 из них купила компания.'),
    ('АО «Пример, а также Север» получило 2,5 млн рублей',
     ', а ', 'бюро заплатило 1,3 млн рублей.'),
    ('Завод выпустил 8 станков и 5 насосов', ' и ', 'отгрузил 6 станков.'),
    ('Завод выпустил 15 насосов', '; ', 'цех отгрузил 3 комплекта', '; ', 'бюро продало 4 машины.'),
)
WHOLE = (
    'АО «Мир, Север» получило 2,5 млн рублей.',
    'Завод выпустил 10 станков и 5 насосов.',
    'Если завод выпустит 70 двигателей, договор продлят.',
    'Если завод откроется, цех продолжит работу, а бюро переедет.',
    'Завод закрылся, потому что спрос упал и цены выросли.',
    'Цех закрылся, так как завод остановился, а склад опустел.',
    'Завод, который производит детали и поставляет их в город, открыл цех.',
    'Бюро заявило, что завод закрылся, а цех продолжает работать.',
    'Планируют купить и установить станки.',
    'Директор сообщил «Завод закрылся, а цех открылся».',
    'Обсудили отчёт (завод закрылся; цех открылся).',
    'Завод и бюро подписали договор.',
)


def test_offsets_and_decimal():
    s = 'Завод выпустил 90 насосов, а цех отгрузил 7 комплектов.'
    a, b = split_clauses(s, start=12)
    assert a.text == 'Завод выпустил 90 насосов'
    assert b.text == s[b.start-12:b.stop-12] == 'цех отгрузил 7 комплектов.'
    assert b.connector == 'а'
    assert len(split_clauses('АО «Мир, Север» получило 2,5 млн рублей.', start=0)) == 1
    with pytest.raises(FrozenInstanceError):
        a.start = 2


@pytest.mark.parametrize('parts', SPLITS)
def test_exact_boundaries(parts):
    source = ''.join(parts)
    found = split_clauses(source, start=17)
    assert tuple(c.text for c in found) == parts[::2]
    assert [c.connector for c in found] == [None, *(s.strip(', ') for s in parts[1::2])]
    for c in found:
        assert source[c.start - 17:c.stop - 17] == c.text


@pytest.mark.parametrize('source', WHOLE)
def test_protected_context(source):
    assert [c.text for c in split_clauses(source, start=0)] == [source]


@pytest.mark.parametrize('marks', ['«»', '""', '„“', '“”', '()', '[]', '{}', '«[ ]»'])
def test_delimiters(marks):
    s = marks[:len(marks)//2] + 'Завод закрылся, а цех открылся' + marks[-(len(marks)//2):]
    assert len(split_clauses(s, start=0)) <= 1


@pytest.mark.parametrize('source', [
    '', '   ', 'Цех вырос, а склад опустел?', '«Цех вырос, а склад опустел.',
    'Цех ' + 'а' * (MAX_TOKEN_CHARS + 1) + ' вырос, а склад опустел.',
    'Цех вырос, а ' + 'да ' * MAX_TOKENS + 'склад опустел.',
    'Цех вырос,' + ' ' * MAX_CHARS + 'а склад опустел.',
    'Цех вырос. А склад опустел.',
])
def test_refuse_unsafe_input(source):
    assert split_clauses(source, start=0) == ()


@pytest.mark.parametrize(('second_issue', 'right', 'count'), [
    (None, 'цех отгрузил 7 комплектов.', 2),
    ('invalid_tree', 'цех отгрузил 7 комплектов.', 0),
    (None, 'отгрузил 7 комплектов.', 0),
    (None, 'цех или завод отгрузил 7 машин.', 0),
    (None, 'он принял 7 машин.', 0),
])
def test_retry_once_only_for_independent_subjects(monkeypatch, second_issue, right, count):
    original = clauses.analyze_source
    calls = []

    def spy(doc):
        sentence, = original(doc)
        calls.append(sentence.text)
        issue = 'invalid_tree' if len(calls) == 1 else second_issue
        yield replace(sentence, issue=issue, tokens=()) if issue else sentence

    monkeypatch.setattr(clauses, 'analyze_source', spy)
    s = 'Завод выпустил 90 насосов, а ' + right
    assert len(split_clauses(s, start=0)) == count
    assert calls == [s, 'Завод выпустил 90 насосов', right][:len(calls)]
    assert 2 <= len(calls) <= 3


@pytest.mark.parametrize('source', [
    'Завод не только выпустил станки, но и отгрузил их.',
    'Завод закрылся, поскольку спрос упал и цены выросли.',
    'Завод открылся, а также склад и цех начали работать.',
    'Завод закрылся, потому как спрос упал и цены выросли.',
    'Завод остановился, ведь спрос упал и цены выросли.',
    'При нехватке сырья завод остановится, а склад закроется.',
    "Директор сообщил: 'Завод закрылся, а цех открылся'.",
    'Директор сообщил: ‘Завод закрылся, а цех открылся’.',
])
def test_do_not_strip_paired_conjunctions_or_causal_context(source):
    assert len(split_clauses(source, start=0)) <= 1


def test_literal_spaces_and_unicode():
    s = '  Завод выпустил 90 насосов,\n  а\tцех отгрузил 7 комплектов.  '
    a, b = split_clauses(s, start=12)
    assert a.start == 14 and b.stop == 12 + len(s.rstrip())
    assert b.text == s[b.start-12:b.stop-12] == 'цех отгрузил 7 комплектов.'
