"""One blind pass. Only score() may open the answer key."""
import argparse
import json
from collections import Counter
from pathlib import Path
from time import perf_counter

from app.presentations.source_blocks import SourceDocument, TextBlock
from tools.judge_holdout import DOCS, encode, read, sha
from tools.slide_judge import DECOMPOSE, ROUTE, make_batch, request, validate

MODEL = ROUTE.model + '-free'
CLASSES = ('CONTRADICTED', 'INSUFFICIENT_EVIDENCE', 'SUPPORTED')


def frozen(folder, name):
    raw = (folder / name).read_bytes()
    if sha(raw) != read(DOCS / 'metrics/judge-holdout.json')['hashes'][name]:
        raise ValueError('Frozen data changed')
    return json.loads(raw)


def prepare(folder):
    from presentation_ml.retrieval import EvidenceIndex

    articles = frozen(folder, 'articles.json')
    sources = frozen(folder, 'sources.json')
    indexes = {}
    packets = []
    for group in frozen(folder, 'inputs.json'):
        data, addresses = [], []
        for item in group:
            key = sources[item['id']]
            if key not in indexes:
                blocks = tuple(TextBlock(str(i), p) for i, p in
                               enumerate(articles[key]['paragraphs'], 1))
                indexes[key] = EvidenceIndex(SourceDocument(blocks))
            hits = indexes[key].search(item['text'], limit=3)
            if not hits:
                raise ValueError('No passages')
            addresses.append([int(h.passage.block_id) for h in hits])
            data.append((item['id'], item['text'], [h.passage.text for h in hits]))
        batch, positions = make_batch(data, 0, True)
        packets.append((batch, positions, data, addresses))
    return packets


def run(folder, output):
    from dotenv import dotenv_values

    from tools.fact_api_probe import _complete

    key = dotenv_values('.env', interpolate=False)[ROUTE.key_env]
    packets = prepare(folder)
    output.mkdir(exist_ok=False)
    for n, (batch, _, _, _) in enumerate(packets):
        body = request(MODEL, batch, DECOMPOSE)
        receipt = output / f'{n}.json'
        meta = dict(state='started', request=sha(encode(body)))
        with receipt.open('xb') as f:
            f.write(encode(meta))
        start = perf_counter()
        try:
            content = _complete(ROUTE, key, body, meta, None)
            meta['seconds'] = round(perf_counter() - start, 3)
            raw = content.encode()
            (output / f'{n}.private').write_bytes(raw)
            meta['response'] = sha(raw)
            validate(raw, batch)
            meta['state'] = 'valid'
        except Exception as exc:
            meta['state'] = type(exc).__name__
        finally:
            receipt.write_bytes(encode(meta))
            print(n, meta.get('http_status'), meta['state'], flush=True)
        if meta.get('http_status') in (401, 403, 429):
            break


def classify(issues, addresses, target):
    predicted = next((c for c in CLASSES if any(x.verdict == c for x in issues)), 'SUPPORTED')
    cited = any(x.verdict == predicted and addresses[x.source - 1] == target for x in issues)
    return predicted, cited


def summarize(rows):
    counts, matrix, pairs = Counter(), {c: Counter() for c in CLASSES}, {}
    for r in rows:
        true, pred = r['expected'], r['predicted']
        matrix[true][pred] += 1
        counts['top1'] += r['rank'] == 1
        counts['top3'] += bool(r['rank'])
        counts['correct'] += true == pred
        counts['failures'] += pred == 'ERROR'
        counts['false_alarms'] += true == 'SUPPORTED' and pred in CLASSES[:2]
        counts['missed'] += true != 'SUPPORTED' and pred == 'SUPPORTED'
        counts['wrong_class_with_target'] += bool(r['rank']) and true != pred and pred != 'ERROR'
        passed = pred == true and (true == 'SUPPORTED' or r['cited'])
        pairs.setdefault((r['document'], r['kind']), []).append(passed)
    if any(len(v) != 2 for v in pairs.values()):
        raise ValueError('Incomplete pair')
    counts['solved_pairs'] = sum(all(v) for v in pairs.values())
    scores = {}
    for c in CLASSES:
        tp = matrix[c][c]
        total = matrix[c].total()
        predicted = sum(line[c] for line in matrix.values())
        scores[c] = dict(precision=tp / predicted if predicted else None,
                         recall=tp / total if total else None,
                         f1=2 * tp / (total + predicted) if total + predicted else None)
    return dict(counts=counts, matrix=matrix, scores=scores)


def score(folder, output):
    packets = prepare(folder)
    receipts = [read(output / f'{n}.json') for n in range(len(packets))]
    gold = frozen(folder, 'answers.json')
    rows, usage = [], Counter()
    for n, (batch, positions, data, addresses) in enumerate(packets):
        meta = receipts[n]
        if meta['request'] != sha(encode(request(MODEL, batch, DECOMPOSE))):
            raise ValueError('Request changed')
        usage.update(meta.get('usage', {}))
        flags = [[] for _ in data]
        if meta['state'] == 'valid':
            raw = (output / f'{n}.private').read_bytes()
            if sha(raw) != meta['response']:
                raise ValueError('Response changed')
            for result in validate(raw, batch):
                flags[positions[result.id][0] - 1].extend(result.issues)
        for (uid, _, _), refs, issues in zip(data, addresses, flags, strict=True):
            answer = gold[uid]
            target = answer['paragraph']
            predicted, cited = classify(issues, refs, target)
            rows.append(dict(id=uid, **answer, rank=refs.index(target) + 1 if target in refs else 0,
                             predicted=predicted if meta['state'] == 'valid' else 'ERROR',
                             candidates=len(refs), cited=cited))
    articles = frozen(folder, 'articles.json')
    topics = {topic: summarize([r for r in rows if articles[r['document']]['topic'] == topic])
              for topic in ('education', 'public')}
    return dict(model=MODEL, usage=usage, seconds=round(sum(x.get('seconds', 0)
                for x in receipts), 3), **summarize(rows), topics=topics, receipts=receipts,
                rows=rows)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('folder', type=Path)
    parser.add_argument('output', type=Path)
    parser.add_argument('--send', action='store_true')
    args = parser.parse_args()
    if args.send:
        run(args.folder, args.output)
    else:
        print(json.dumps(score(args.folder, args.output), indent=2))
