"""Opt-in pilot. Only reviewed public fields, no automatic edits or retries."""
import json
from random import Random

from dotenv import dotenv_values

from presentation_ml.retrieval import EvidenceIndex
from presentation_ml.review_contract import (
    DECOMPOSE as DECOMPOSE,
)
from presentation_ml.review_contract import (
    PROMPT,
    Answer,
    make_batch,
    request,
)
from presentation_ml.review_contract import (
    Issue as Issue,
)
from presentation_ml.verification import _fields
from tools.fact_api_probe import _complete
from tools.graph_experiment import digest
from tools.retrieval_trial import CASES
from tools.slide_diagnostics import METRICS, archived, read
from tools.teamorouter_semantic import ROUTE


def validate(content, batch):
    rows = Answer.model_validate_json(content).rows
    items = {x['id']: x for x in batch}
    if sorted(x.id for x in rows) != sorted(items):
        raise ValueError('Missing or duplicated field')
    for row in rows:
        item = items[row.id]
        for issue in row.issues:
            if (not issue.fragment.strip() or issue.fragment not in item['text']
                    or issue.source > len(item['quotes'])):
                raise ValueError('Invalid citation')
    return rows


def samples(first, second):
    manifest = read(METRICS / 'slide-diagnostics.json')['decks']
    hashes = {(x['id'], x['mode']): x['deck_sha256'] for x in manifest}
    result = []
    fields = list(dict.fromkeys(x[:4] for x in CASES))
    for key, src, deck, _, _ in archived(first, second):
        if digest(deck) != hashes[key]:
            raise ValueError('Archive mismatch')
        index = EvidenceIndex(src)
        for doc, mode, slide, field in fields:
            if (doc, mode) != key:
                continue
            text = dict(_fields(deck['slides'][slide - 1]))[field]
            quotes = [h.passage.text for h in index.search(text, limit=3)]
            result.append(((doc, mode, slide, field), text, quotes))
    Random(402).shuffle(result)
    return result


def run(first, second, folder, model, *, prompt=PROMPT, split=False):
    if model not in (ROUTE.model, ROUTE.model + '-free'):
        raise ValueError('Unexpected route')
    folder.mkdir(exist_ok=True, parents=True)
    data = samples(first, second)
    key = dotenv_values('.env', interpolate=False)[ROUTE.key_env]
    for start in range(0, len(data), 4):
        batch, positions = make_batch(data, start, split)
        body = request(model, batch, prompt)
        receipt = folder / f'{start}.json'
        meta = dict(model=model, request=digest(body), state='started')
        with receipt.open('x') as out:
            json.dump(meta, out)
        try:
            content = _complete(ROUTE, key, body, meta, None)
            (folder / f'{start}.private').write_text(content, encoding='utf8')
            rows = validate(content, batch)
            meta['results'] = [dict(field=data[positions[r.id][0] - 1][0], issues=[
                x.model_dump(exclude={'fragment'}) for x in r.issues]) for r in rows]
            meta['state'] = 'complete'
        finally:
            receipt.write_text(json.dumps(meta, indent=2))
            print(start, meta.get('http_status'), meta['state'], flush=True)
