"""Document-local retrieval. Hits are source pointers, never truth labels."""
import math
import re
from collections import Counter
from dataclasses import dataclass

from .extraction.linguistic import MAX_CHARS, MAX_TOKEN_CHARS, MAX_TOKENS, _lemma, _models
from .knowledge_graph import ReportText, _sentences
from .source_document import TextBlock
from .verification import _fields

METHODS = ('literal', 'tfidf', 'bm25', 'natasha', 'numbers', 'hybrid')
_TOKEN = re.compile(r'\d+(?:[.,]\d+)?(?:[ \u00a0]*%)?|[^\W\d_]+')
_STOP = set('на от за по до из об для при или это как'.split())


@dataclass(frozen=True)
class Passage:
    block_id: str
    page: int | None
    start: int
    stop: int
    text: str


@dataclass(frozen=True)
class Hit:
    passage: Passage
    score: float


def _tokens(text, lemma):
    words = _TOKEN.findall(text)
    if lemma and words and len(text) <= MAX_CHARS and len(words) <= MAX_TOKENS and all(
            len(w) <= MAX_TOKEN_CHARS for w in words):
        tagger, _, vocab = _models()
        words = [_lemma(vocab, w, t.pos, t.feats) if w.isalpha() else w
                 for w, t in zip(words, tagger(words).tokens, strict=True)]
    return Counter(''.join(w.split()).replace(',', '.').lower() for w in words
                   if w[0].isdigit() or (len(w) > 1 and w.lower() not in _STOP))


def _norm(counts, idf):
    return math.sqrt(sum((n * idf[t]) ** 2 for t, n in counts.items()))


class EvidenceIndex:
    def __init__(self, source):
        self.passages = tuple(
            Passage(b.id, b.page, start, start + len(q), q)
            for b in source.blocks if isinstance(b, TextBlock)
            for start, q in _sentences(ReportText(b.page, b.text, b.id))
        )
        self._indexes = {}

    def _index(self, lemma):
        if lemma not in self._indexes:
            docs = [_tokens(p.text, lemma) for p in self.passages]
            df = Counter(t for d in docs for t in d)
            idf = {t: math.log((len(docs) + 1) / (n + .5)) for t, n in df.items()}
            avg = sum(d.total() for d in docs) / len(docs) or 1
            self._indexes[lemma] = docs, idf, avg
        return self._indexes[lemma]

    def for_slides(self, document, *, method='natasha', limit=3):
        """One record per original field, including empty candidate sets."""
        for i, slide in enumerate(document['slides'], 1):
            for name, text in _fields(slide):
                yield i, name, self.search(text, method=method, limit=limit)

    def search(self, text, *, method='natasha', limit=5):
        if method not in METHODS or type(limit) is not int or limit < 1:
            raise ValueError('Unknown method or invalid limit')
        if not text.strip() or not self.passages:
            return []
        if method == 'literal':
            return [Hit(p, 1.) for p in self.passages
                    if ' '.join(text.split()) == ' '.join(p.text.split())][:limit]
        lemma = method in ('natasha', 'hybrid')
        docs, idf, avg = self._index(lemma)
        query = _tokens(text, lemma)
        terms = {t: query[t] for t in query if t in idf}
        numbers = {t for t in query if t[0].isdigit()}
        if not terms:
            return []
        scores = []
        for d in docs:
            numeric = len(numbers.intersection(d)) / max(1, len(numbers))
            common = terms.keys() & d.keys()
            if method == 'numbers':
                score = numeric
            elif method == 'tfidf':
                dot = sum(terms[t] * d[t] * idf[t] ** 2 for t in sorted(common))
                score = dot / (_norm(terms, idf) * _norm(d, idf)) if dot else 0
            else:
                k = 1.2 * (.25 + .75 * d.total() / avg)
                score = sum(idf[t] * d[t] * 2.2 / (d[t] + k) for t in sorted(common))
                if method == 'hybrid':
                    score = score / sum(idf[t] for t in terms) + numeric
            scores.append(score)
        hits = [Hit(p, s) for p, s in zip(self.passages, scores, strict=True) if s > 0]
        return sorted(hits, key=lambda hit: -hit.score)[:limit]
