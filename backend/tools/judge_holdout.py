"""Freeze and verify a local holdout without importing retrieval or provider code."""
import argparse
import hashlib
import json
import random
import re
from collections import Counter
from itertools import combinations
from pathlib import Path
from urllib.parse import urlsplit

DOCS = Path(__file__).resolve().parents[2] / 'docs'
CONTRASTS = {'CONTRADICTED': {'period', 'metric', 'number'},
             'INSUFFICIENT_EVIDENCE': {'scope', 'precision', 'status', 'event'}}


def sha(raw):
    return hashlib.sha256(raw).hexdigest()


def encode(obj):
    return json.dumps(obj, ensure_ascii=False, sort_keys=True, indent=2).encode()


def read(path):
    return json.loads(path.read_bytes())


def identity(url):
    u = urlsplit(url)
    return u.hostname.removeprefix('www.'), u.path.rstrip('/'), u.query


def shingles(text):
    words = re.findall(r'\w+', text.casefold().replace('ё', 'е'))
    return {tuple(words[i:i + 5]) for i in range(len(words) - 4)}


def overlap(left, right):
    if not left or not right:
        raise ValueError('Missing text')
    return len(left & right) / min(len(left), len(right))


def deduplicate(articles, prior):
    past = [(identity(d['url']), shingles(d['text'])) for d in prior]
    fresh = [(identity(d['url']), shingles(' '.join(d['paragraphs'])))
             for d in articles.values()]
    scores = {'internal': [], 'prior': []}
    for group, links in [('internal', combinations(fresh, 2)),
                         ('prior', ((a, b) for a in fresh for b in past))]:
        for (u, a), (v, b) in links:
            value = overlap(a, b)
            if u == v or value >= .5:
                raise ValueError('Possible duplicate document')
            scores[group].append(value)
    return {k: dict(comparisons=len(v), maximum=round(max(v), 6)) for k, v in scores.items()}


def build(articles, pairs):
    seen = set()
    grouped = {k: [] for k in sorted(articles)}
    answers = {}
    for pair in pairs:
        k, expected, n = pair['document'], pair['expected'], pair['paragraph']
        paragraphs = articles[k]['paragraphs']
        if (pair['kind'] not in CONTRASTS[expected] or not 1 <= n <= len(paragraphs)
                or sha(paragraphs[n - 1].encode()) != pair['quote_sha256']
                or pair['template'].count('{}') != 1 or not pair['explanation'].strip()):
            raise ValueError('Invalid annotation')
        group = []
        for field, label in [('original', 'SUPPORTED'), ('change', expected)]:
            if not pair[field].strip():
                raise ValueError('Empty replacement')
            text = pair['template'].format(pair[field])
            folded = ' '.join(text.casefold().split())
            if folded in seen:
                raise ValueError('Repeated statement')
            seen.add(folded)
            uid = sha(text.encode())[:24]
            group.append(dict(id=uid, text=text))
            answers[uid] = dict(document=k, expected=label, paragraph=n, kind=pair['kind'])
        grouped[k].append(group)
    if len(answers) != 4 * len(articles):
        raise ValueError('Unexpected item count')
    batches = schedule(grouped)
    return batches, answers


def schedule(grouped):
    rng = random.Random(351907)
    rounds = [[], [], [], []]
    for groups in grouped.values():
        if len(groups) != 2:
            raise ValueError('Expected two pairs per document')
        rng.shuffle(groups)
        for i, group in enumerate(groups):
            rng.shuffle(group)
            for side, item in enumerate(group):
                rounds[i + 2 * side].append(item)
    batches = []
    for items in rounds:
        rng.shuffle(items)
        batches.extend(items[i:i + 4] for i in range(0, len(items), 4))
    rng.shuffle(batches)
    return batches


def evaluate(folder):
    articles, pairs, prior = [read(folder / f'{name}.json')
                              for name in ('articles', 'pairs', 'prior')]
    topics = Counter(a['topic'] for a in articles.values())
    if (topics != {'education': 6, 'public': 6} or len(prior) != 34
            or len({identity(a['url'])[0] for a in articles.values()}) < 3):
        raise ValueError('Unexpected corpus composition')
    for k, article in articles.items():
        if not re.fullmatch('[a-z][0-9]+', k):
            raise ValueError('Invalid document key')
        if sha((folder / f'{k}.html').read_bytes()) != article['html_sha256']:
            raise ValueError('Source snapshot changed')
        if {p['expected'] for p in pairs if p['document'] == k} != set(CONTRASTS):
            raise ValueError('Missing contrast')
    batches, answers = build(articles, pairs)
    files = {'inputs.json': encode(batches), 'answers.json': encode(answers),
             'sources.json': encode({uid: a['document'] for uid, a in answers.items()})}
    hashes = {k: sha(v) for k, v in files.items()}
    for name in ('articles.json', 'pairs.json', 'prior.json'):
        hashes[name] = sha((folder / name).read_bytes())
    summary = dict(
        baseline='35a78973f91223b70ef9b0b0ba5fce5fb62d5805',
        protocol_sha256=sha((DOCS / 'JUDGE_HOLDOUT_PROTOCOL.md').read_bytes().replace(
            b'\r\n', b'\n')),
        hashes=hashes, overlap=deduplicate(articles, prior), topics=topics,
        pairs=len(pairs), batches=len(batches), statements=len(answers),
        labels=Counter(a['expected'] for a in answers.values()),
        modifications=Counter(p['kind'] for p in pairs),
        documents=[dict(id=k, url=a['url'], topic=a['topic'], html_sha256=a['html_sha256'],
                        first_html_paragraph=a['first'] + 1,
                        paragraphs=len(a['paragraphs']), text_sha256=sha(encode(a['paragraphs'])))
                   for k, a in articles.items()])
    return files, summary


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('folder', type=Path)
    parser.add_argument('--freeze', action='store_true')
    args = parser.parse_args()
    files, report = evaluate(args.folder)
    if args.freeze:
        for name, raw in files.items():
            with (args.folder / name).open('xb') as f:
                f.write(raw)
        print(encode(report).decode())
    else:
        if report != read(DOCS / 'metrics/judge-holdout.json') or any(
                (args.folder / k).read_bytes() != v for k, v in files.items()):
            raise ValueError('Snapshot does not match frozen holdout')
        print('Holdout verified')
