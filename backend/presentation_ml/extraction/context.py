"""A year is evidence only for the next unambiguous block on the same page."""

import re
from collections.abc import Iterable
from dataclasses import dataclass

from app.presentations.source_blocks import IllustrationBlock, TableBlock, TextBlock

from .identity import Anchor
from .report_relations import _HEADING

type Block = TextBlock | TableBlock | IllustrationBlock

_OWNER = re.compile(r'\b(?:ООО|АО|ПАО|ЗАО|компания|предприятие|общество|фонд)\s+«[^«»\n]+»', re.I)
_TITLE = re.compile(r'\b(?:проект|программ[аеуы]|курс)\s+«[^«»\n]+»', re.I)
_LOCAL_TIME = re.compile(
    r'\b(?:год(?:а|у|е|ом|ы|ов|ах)?|лет|месяц\w*|квартал\w*|полугоди\w*|недел\w*|'
    r'январ\w*|феврал\w*|март[аеу]?|апрел\w*|ма[йяею]|ию[нл][ьяею]|август[аеу]?|'
    r'сентябр\w*|октябр\w*|ноябр\w*|декабр\w*|(?:в|за|на|по итогам) (?:19|20)\d{2}|'
    r'\d{1,2}[./-]\d{1,2}[./-]\d{2,4}|(?:19|20)\d{2}-\d{2}-\d{2})\b|'
    r'\b(?:19|20)\d{2}\s*г\.', re.I,
)


def allows_period(text: str) -> bool:
    # Names are quoted too. Do not treat quoted speech as a named entity.
    owners = _OWNER.findall(text)
    if len({s.casefold() for s in owners}) > 1:
        return False
    rest = _TITLE.sub('', _OWNER.sub('', text))
    if re.search(r'^\s*(?:(?:19|20)\d{2}\s*[:.]?\s*$|(?:раздел|глава|часть)\s+\d+'
                 r'|\d+(?:\.\d+)*[.)]\s+)', rest, re.I | re.M):
        return False
    if (re.search(r"""[«»"“”„‘’‹›']|(?:^|\s)>""", rest)
            or _LOCAL_TIME.search(' '.join(rest.split()))):
        return False
    # Accept a wrapped measurement, but never jump over a paragraph or subheading.
    lines = text.splitlines()
    return all(re.match(r'^\s*[а-яё\d]', line) for line in lines[1:])


@dataclass
class PeriodContext:
    pending: Anchor | None = None

    def observe(self, block: Block) -> Anchor | None:
        previous, self.pending = self.pending, None
        if not isinstance(block, TextBlock):
            return None
        text = block.text.strip()
        if not text:
            return None
        if '\n' not in text and '\r' not in text:
            heading = _HEADING.fullmatch(' '.join(text.split()))
            if heading and heading[1].startswith(('19', '20')):
                start = len(block.text) - len(block.text.lstrip())
                self.pending = Anchor(heading[1].lower(), block.id, block.page, start, text)
                return None
        if previous and previous.page == block.page and allows_period(text):
            return previous
        return None


def period_anchors(blocks: Iterable[Block]) -> dict[str, Anchor]:
    """Use original document order before separating tables and illustrations."""
    context = PeriodContext()
    anchors = {}
    for block in blocks:
        if anchor := context.observe(block):
            anchors[block.id] = anchor
    return anchors
