"""Offline by default. Explicit single-attempt TeamoRouter semantic-v2 experiment."""
import argparse
import json
from collections import Counter
from dataclasses import replace
from pathlib import Path
from time import perf_counter

from dotenv import dotenv_values

from presentation_ml.extraction.semantic import extraction_request, validate_extraction
from presentation_ml.source_document import read_source_json
from tools.fact_api_probe import ROUTES, _complete
from tools.graph_experiment import digest

ROUTE = replace(ROUTES['teamorouter'], model='deepseek-flash-1214')


def run(source, output, *, key, transport=None):
    if not key or not key.isascii() or not key.isprintable():
        raise ValueError('Missing or invalid TeamoRouter credential')
    req = extraction_request(source, indexed=True)
    # JSON mode guarantees no specific schema. Send the original schema as instructions.
    body = dict(model=ROUTE.model, temperature=0.2, max_tokens=8192,
                thinking={'type': 'disabled'}, response_format={'type': 'json_object'},
                messages=[
                    dict(role='system', content=req['system'] + '\nJSON Schema:\n'
                         + json.dumps(req['schema'], ensure_ascii=False)),
                    dict(role='user', content=json.dumps(req['payload'], ensure_ascii=False)),
                ])
    output.mkdir(parents=True, exist_ok=True)
    rid = digest(req)
    receipt = output / (rid + '.json')
    result = dict(model=ROUTE.model, request_sha256=rid, wire_sha256=digest(body), state='started')
    with receipt.open('x') as stream:
        json.dump(result, stream)
    result['state'] = 'failed'
    try:
        start = perf_counter()
        content = _complete(ROUTE, key.strip(), body, result, transport)
        result['seconds'] = round(perf_counter() - start, 3)
        audit = validate_extraction(source, content, indexed=True)
        with (output / (rid + '.response')).open('x', encoding='utf8') as stream:
            stream.write(content)
        result.update(state='complete', source_sha256=audit.source_sha256,
                      verdicts=dict(Counter(d.verdict for d in audit.decisions)),
                      reasons=dict(Counter(d.reason for d in audit.decisions)))
        return result
    finally:
        receipt.write_text(json.dumps(result, indent=2), encoding='utf8')


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('source', type=Path)
    parser.add_argument('--send-to', type=Path, help='Send once and save in this private directory')
    args = parser.parse_args()
    source = read_source_json(args.source.read_bytes())
    if args.send_to:
        key = dotenv_values('.env', interpolate=False).get(ROUTE.key_env)
        print(run(source, args.send_to, key=key))
    else:
        print(ROUTE.model, digest(extraction_request(source, indexed=True)))
