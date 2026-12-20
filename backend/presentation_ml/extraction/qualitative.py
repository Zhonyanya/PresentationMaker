"""Literal, directed relations in a single Russian clause."""

import re
from dataclasses import dataclass
from typing import Literal

from app.presentations.source_blocks import SourceDocument, TextBlock

from .concepts import noun_groups
from .linguistic import Sentence, Token, analyze_source

type Predicate = Literal[
    'implements', 'used_for', 'aims_at', 'caused_by', 'decision_by', 'proposes', 'serves_as',
    'participates_in',
]
type Endpoint = tuple[str, str]


@dataclass(frozen=True, slots=True)
class Link:
    source: Endpoint
    relation: Predicate
    target: Endpoint
    status: Literal['reported', 'planned', 'proposed', 'denied'] = 'reported'
    qualifiers: tuple[tuple[str, str], ...] = ()
    verb: str | None = None


_TRIGGER = re.compile(
    r'\b(?:реализ|использу|применя|направлен|нацелен|вызван|обусловлен|приня|утверд|'
    r'утвержд|одобр|согласова|предложил|стал|служит|служат)', re.I,
)
_UNCERTAIN = re.compile(
    r'\b(?:если|бы|ли|или|якобы|вероятн\w*|возможн\w*|видимо|предполож\w*|в случае|'
    r'предварительно|предполага\w*|прогноз\w*|ожидаем\w*|планируем\w*|предлагаем\w*)\b', re.I,
)
_TITLE = r'«([А-ЯЁа-яёA-Za-z][А-ЯЁа-яёA-Za-z0-9 -]{0,78})»'
_NAMED = re.compile(rf'(проект|программа|курс) {_TITLE}', re.I)
_PROJECT = re.compile(rf'(проект|программу) {_TITLE}', re.I)
_PROGRAM = re.compile(rf'в программе {_TITLE}')
_ACTORS = {
    'фонд', 'школа', 'колледж', 'университет', 'институт', 'музей', 'библиотека',
    'компания', 'организация', 'администрация', 'предприятие', 'центр', 'министерство',
    'комитет', 'дирекция', 'департамент', 'ассоциация', 'завод', 'академия', 'команда',
    'ооо', 'ао', 'пао', 'зао', 'нко',
}
_BODIES = {
    'комиссия', 'совет', 'правление', 'комитет', 'дирекция', 'директор', 'руководитель',
    'администрация', 'министерство', 'департамент', 'президиум', 'собрание', 'правительство',
}
_INITIATIVES = {
    'программа', 'проект', 'курс', 'кампания', 'инициатива', 'мера', 'реформа',
    'мероприятие', 'семинар', 'исследование', 'тренинг', 'стратегия', 'работа',
}
_GOALS = {
    'развитие', 'поддержка', 'укрепление', 'улучшение', 'защита', 'повышение', 'рост',
    'снижение', 'сокращение', 'уменьшение', 'подготовка', 'обучение', 'создание',
    'оптимизация', 'профилактика', 'предотвращение', 'устранение', 'расширение',
    'восстановление', 'сохранение', 'модернизация', 'формирование', 'внедрение',
}
_PERSON_ROLES = {'директор', 'руководитель'}
# The same passive forms can also mean summoning a person or sending an object.
_EFFECTS = {
    'сбой', 'поломка', 'авария', 'задержка', 'перебой', 'отказ', 'остановка', 'простой',
    'снижение', 'рост', 'падение', 'увеличение', 'сокращение', 'уменьшение', 'изменение',
    'ошибка', 'ухудшение', 'улучшение', 'проблема', 'дефицит', 'нехватка', 'отклонение',
    'перенос', 'потеря', 'повреждение', 'нарушение', 'отмена', 'опоздание', 'отставание',
}
_DECISIONS = {
    'решение', 'план', 'бюджет', 'график', 'программа', 'проект', 'регламент', 'смета',
    'редакция', 'сверка', 'документ', 'перенос', 'порядок', 'расписание', 'положение',
    'заявка', 'стратегия', 'изменение', 'закон', 'предложение', 'протокол', 'приказ',
}
_KINDS = {'программа': 'program', 'программу': 'program', 'проект': 'project', 'курс': 'course'}


def _child(sentence: Sentence, parent: Token, *relations: str) -> Token | None:
    items = [t for t in sentence.tokens if t.head == parent.id and t.relation in relations]
    return items[0] if len(items) == 1 else None


def _nominal(sentence: Sentence, head: Token, text: str, *, prepositions=()) -> bool:
    """Require one contiguous group and at most one explicitly licensed complement."""
    groups = list(noun_groups(sentence))
    group = next((g for g in groups if g.start <= head.start < g.stop), None)
    if not group:
        return False
    if text == group.text:
        return True
    for other in groups:
        if other.start <= group.stop:
            continue
        prep = sentence.text[group.stop:other.start].strip()
        if prep in prepositions and text == sentence.text[group.start:other.stop]:
            return True
    return False


def _subject(sentence: Sentence, head: Token, text: str, organizations: tuple[str, ...]):
    if head.pos not in {'NOUN', 'PROPN'}:
        return None
    if named := _NAMED.fullmatch(text):
        return _KINDS[named[1].lower()], named[2]
    if head.lemma in _PERSON_ROLES and _nominal(sentence, head, text):
        return 'person_role', text
    if text in organizations or (
        head.lemma in _ACTORS and re.fullmatch(rf'{re.escape(head.text)} {_TITLE}', text)
    ):
        return 'organization', text
    if not _nominal(sentence, head, text, prepositions=('о', 'об')):
        return None
    if head.lemma in _ACTORS | _BODIES:
        return 'organization', text
    return 'concept', text


def _decision(head: Token, verb: str) -> bool:
    # Receiving a document or application does not establish approval.
    if verb.startswith('приня'):
        return head.lemma in {'решение', 'закон', 'постановление', 'резолюция'}
    return head.lemma in _DECISIONS


def _implementation(sentence, root, actor, tail, fields):
    planned = root.text.startswith('планир')
    if actor[0] != 'organization':
        return None
    if planned:
        verb = _child(sentence, root, 'xcomp')
        if not verb or not tail.startswith('реализовать ') or verb.text != 'реализовать':
            return None
        tail = tail.removeprefix('реализовать ')
    else:
        verb = root
    obj = _child(sentence, verb, 'obj')
    name = _PROJECT.fullmatch(tail)
    if not name or not obj or obj.text != name[1]:
        return None
    target = _KINDS[name[1].lower()], name[2]
    return Link(actor, 'implements', target, 'planned' if planned else 'reported', fields,
                verb=verb.text)


def _proposal(sentence, root, actor, tail, fields):
    action = _child(sentence, root, 'xcomp')
    if not action or dict(action.features).get('VerbForm') != 'Inf':
        return None
    obj = _child(sentence, action, 'obj')
    if not obj or not tail.startswith(action.text + ' '):
        return None
    phrase = tail[len(action.text) + 1:]
    if _nominal(sentence, obj, phrase, prepositions=('у', 'в', 'на')):
        return Link(actor, 'proposes', ('action', tail), 'proposed', fields)
    return None


def extract_qualitative(text: str, organizations: tuple[str, ...] = (), *,
                        participation: bool = False) -> Link | None:
    """Input is one whitespace-normalized clause with any leading year removed."""
    if len(text) > 400 or not (_TRIGGER.search(text) or participation and 'участ' in text):
        return None
    body = text.removesuffix('.')
    if (not re.fullmatch(r'[а-яёА-ЯЁA-Za-z0-9 «»-]+', body)
            or _UNCERTAIN.search(body) or body.count('«') != body.count('»')):
        return None
    parsed = tuple(analyze_source(SourceDocument((TextBlock('clause', text),))))
    if len(parsed) != 1 or parsed[0].issue:
        return None
    sentence, = parsed
    root = next(t for t in sentence.tokens if t.head is None)
    head = _child(sentence, root, 'nsubj', 'nsubj:pass')
    if not head or head.start >= root.start:
        return None
    subject = body[:root.start].strip()
    negative = subject.endswith(' не')
    if negative:
        subject = subject[:-3]
    if re.search(r'\bне\b', subject, re.I):
        return None
    actor = _subject(sentence, head, subject, organizations)
    if not actor:
        return None
    fields = (('negated', 'true'),) if negative else ()
    verb = root.text
    tail = body[root.stop:].strip()
    if not tail:
        return None
    if participation and actor[0] == 'organization':
        planned = verb in {'планирует', 'планируют'} and not negative
        action = _child(sentence, root, 'xcomp') if planned else root
        if planned and action and action.text == 'участвовать':
            tail = tail.removeprefix('участвовать ')
        if action and action.text in {'участвует', 'участвуют', 'участвовать'}:
            program = _PROGRAM.fullmatch(tail)
            obj = _child(sentence, action, 'obl')
            if program and obj and obj.text == 'программе':
                status = 'planned' if planned else 'denied' if negative else 'reported'
                return Link(actor, 'participates_in', ('program', program[1]), status)
    if re.fullmatch(r'реализу(?:ет|ют)|реализовал[аио]?|планиру(?:ет|ют)', verb):
        return _implementation(sentence, root, actor, tail, fields)
    if re.search(r'\b(?:не|но|и|а)\b', tail, re.I):
        return None
    if re.fullmatch(r'предложил[аои]?', verb) and not negative:
        return _proposal(sentence, root, actor, tail, fields)
    if re.fullmatch(r'утвердил[аои]?|согласовал[аои]?|одобрил[аои]?|принял[аои]?', verb):
        obj = _child(sentence, root, 'obj')
        if (head.lemma not in _BODIES or not obj or not _decision(obj, verb)
                or not _nominal(sentence, obj, tail, prepositions=('о', 'об'))):
            return None
        return Link(('decision', tail), 'decision_by', actor,
                    qualifiers=fields + (('action', verb),))
    target = _child(sentence, root, 'obl', 'xcomp')
    if not target:
        return None
    if re.fullmatch(r'(?:использу|применя)(?:ется|ются)', verb):
        purpose = tail.removeprefix('для ')
        if tail != purpose and _nominal(sentence, target, purpose, prepositions=('за',)):
            return Link(actor, 'used_for', ('purpose', purpose), qualifiers=fields)
    if re.fullmatch(r'(?:направлен|нацелен)[аоы]?', verb) and head.lemma in _INITIATIVES:
        if verb.startswith('направлен') and target.lemma not in _GOALS:
            return None
        goal = tail.removeprefix('на ')
        if tail != goal and _nominal(sentence, target, goal):
            return Link(actor, 'aims_at', ('purpose', goal), qualifiers=fields)
    if dict(target.features).get('Case') != 'Ins':
        return None
    if re.fullmatch(r'(?:вызван|обусловлен)[аоы]?', verb) and head.lemma in _EFFECTS:
        if _nominal(sentence, target, tail):
            return Link(actor, 'caused_by', ('cause', tail), qualifiers=fields)
    if re.fullmatch(r'(?:принят|утвержд[её]н|согласован|одобрен)[аоы]?', verb):
        if (_decision(head, verb) and target.lemma in _BODIES
                and _nominal(sentence, target, tail)):
            kind = 'person_role' if target.lemma in _PERSON_ROLES else 'organization'
            return Link(('decision', subject), 'decision_by', (kind, tail),
                        qualifiers=fields + (('action', verb),))
    if re.fullmatch(r'стал[аои]?|служит|служат', verb) and target.lemma == 'источник':
        if _nominal(sentence, target, tail, prepositions=('о', 'об')):
            return Link(actor, 'serves_as', ('role', tail), qualifiers=fields)
    return None
