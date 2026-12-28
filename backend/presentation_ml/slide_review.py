"""On-demand review of one saved slide. Never modify a presentation."""
import json
from collections import Counter

import httpx
from pydantic import ValidationError

from .retrieval import EvidenceIndex
from .review_contract import DECOMPOSE, Row, make_batch, request
from .verification import _fields

MODEL = 'deepseek-flash-1214-free'
URL = 'https://api.teamorouter.com/v1/chat/completions'


def complete(key, batch):
    body = request(MODEL, batch, DECOMPOSE)
    with httpx.Client(timeout=18, trust_env=False, follow_redirects=False) as client:
        response = client.post(URL, json=body, headers={'Authorization': 'Bearer ' + key})
        response.raise_for_status()
        choice, = response.json()['choices']
        if choice['finish_reason'] != 'stop':
            raise ValueError('Incomplete review')
        return json.loads(choice['message']['content'])['rows']


def collect(rows, batch, passages):
    if not isinstance(rows, list):
        raise ValueError('Invalid review')
    counts = Counter(r['id'] for r in rows if isinstance(r, dict) and type(r.get('id')) is int)
    by_id = {r['id']: r for r in rows if isinstance(r, dict) and type(r.get('id')) is int}
    checked, issues = 0, []
    for item in batch:
        uid = item['id']
        if counts[uid] != 1:
            continue
        try:
            row = Row.model_validate(by_id[uid])
        except ValidationError:
            continue
        valid = True
        for issue in row.issues:
            if (not issue.fragment.strip() or issue.fragment not in item['text']
                    or issue.source > len(passages[uid])):
                valid = False
                continue
            p = passages[uid][issue.source - 1]
            issues.append(dict(fragment=issue.fragment, reason=issue.reason, page=p.page,
                               quote=p.text, block=p.block_id, start=p.start, stop=p.stop))
        checked += int(valid)
    return checked, issues


def review(source, slide, key, provider=complete):
    # Notes are private and are never included in the outgoing request.
    fields = [(name, text, []) for name, text in _fields(slide)
              if name != 'notes' and text.strip()]
    items, _ = make_batch(fields, 0, True)
    index = EvidenceIndex(source)
    batch, passages = [], {}
    size = 0
    for item in items:
        if len(batch) >= 16 or len(item['text']) > 2000:
            continue
        hits = index.search(item['text'], limit=3)
        quotes = [h.passage.text for h in hits]
        cost = sum(map(len, quotes)) + len(item['text'])
        if not hits or size + cost > 18000:
            continue
        size += cost
        passages[item['id']] = [h.passage for h in hits]
        batch.append(dict(item, quotes=quotes))
    checked, issues = collect(provider(key, batch), batch, passages) if batch else (0, [])
    return dict(checked=checked, skipped=len(items) - checked, issues=issues)
