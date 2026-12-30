"""Conservative document-local links to preceding organization subjects."""

import re
from collections import defaultdict
from dataclasses import dataclass

_NAME = re.compile(r'^(?:ООО|АО|ПАО|ЗАО|Компания|Предприятие|Общество|Фонд) («[^»]{1,100}»)', re.I)
_ALIAS = re.compile(r'^\s*\(далее\s*[—–-]?\s*(«[^»]{1,100}»)\)', re.I)
_SHORT = re.compile(r'^(«[^»]{1,100}»|компания|предприятие|общество|она|оно)(?= )', re.I)
_ACTION = re.compile(
    r'^ (?:не )?(?:участвует|отвечает|назначен[аоы]?|реализу(?:ет|ют)|реализовал[аои]?|'
    r'планирует|выпустил[аои]?|увеличил[аои]?|снизил[аои]?|сократил[аои]?|'
    r'представил[аои]?|опубликовал[аои]?|сообщил[аои]?)\b', re.I,
)


@dataclass(frozen=True)
class Anchor:
    name: str
    block_id: str | None
    page: int | None
    start: int
    quote: str


@dataclass(frozen=True)
class Reference:
    mention: str
    method: str
    anchor: Anchor


@dataclass(frozen=True)
class Actor:
    name: str
    tail: str
    reference: Reference | None = None


class OrganizationIndex:
    def __init__(self):
        self.owners = defaultdict(set)
        self.declared = {}
        self.seen = {}
        self.previous = None
        self.block = None
        self.names = set()

    def register(self, body, org, entities):
        for kind, name in entities:
            if kind == 'organization' and (match := _NAME.match(name)):
                self.owners[match[1].casefold()].add(name.casefold())
        if org:
            if match := _NAME.fullmatch(org):
                self.owners[match[1].casefold()].add(org.casefold())
            if alias := _ALIAS.match(body[len(org):]):
                key = alias[1].casefold()
                self.owners[key].add(org.casefold())
                self.declared.setdefault(key, alias[1])

    def aliases(self, key):
        return tuple(v for k, v in self.declared.items() if self.owners[k] == {key})

    @staticmethod
    def leading(body, recognized):
        if match := _NAME.match(body):
            return match[0]
        return recognized

    def resolve(self, source, start, sentence, body, org, entities, allowed):
        previous, self.previous = self.previous, None
        if source is not self.block or '\n\n' in source.text[max(0, start - 4):start]:
            self.block = source
            self.names.clear()
            previous = None
        self.names.update(name.casefold() for kind, name in entities if kind == 'organization')
        if org:
            self.names.add(org.casefold())
            tail = body[len(org):]
            alias = _ALIAS.match(tail)
            if alias:
                tail = tail[alias.end():]
            if allowed and len(sentence) <= 800 and not sentence.endswith('?'):
                anchor = Anchor(org, source.block_id, source.page, start, sentence)
                if alias:
                    self.seen[alias[1].casefold()] = (anchor, 'declared')
                if match := _NAME.fullmatch(org):
                    if _ACTION.match(tail) and not re.search(r'\sи\s', tail):
                        self.seen.setdefault(match[1].casefold(), (anchor, 'short_name'))
                        if not any(k == 'person' for k, _ in entities):
                            self.previous = anchor, org.split()[0].casefold()
            return Actor(org, tail)
        match = _SHORT.match(body)
        if (not match or not allowed or sentence.endswith('?') or len(sentence) > 800
                or not _ACTION.match(body[match.end():])):
            return None
        form, key = match[1], match[1].casefold()
        if key.startswith('«'):
            if key not in self.seen or len(self.owners[key]) != 1:
                return None
            anchor, method = self.seen[key]
            if method == 'short_name':
                if not previous or previous[0].name.casefold() != anchor.name.casefold():
                    return None
                anchor = previous[0]
        else:
            if not previous or len(self.names) != 1:
                return None
            anchor, last = previous
            if key == 'она' and last != 'компания':
                return None
            if key == 'оно' and last not in {'ооо', 'ао', 'пао', 'зао', 'предприятие', 'общество'}:
                return None
            if last == 'фонд':
                return None
            method = 'pronoun' if key in {'она', 'оно'} else 'description'
        if method == 'description' and ' и ' not in body:
            self.previous = anchor, key
        return Actor(anchor.name, body[match.end():], Reference(form, method, anchor))
