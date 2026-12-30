"""Offline by default. Single-attempt v2 and paired v3 experiments."""
import argparse
import json
from collections import Counter
from dataclasses import replace
from pathlib import Path
from time import perf_counter

from dotenv import dotenv_values

from presentation_ml.extraction.semantic import (
    argument_request,
    extraction_request,
    validate_arguments,
    validate_extraction,
)
from presentation_ml.source_document import read_source_json
from tools.fact_api_probe import ROUTES, _complete
from tools.graph_experiment import digest

ROUTE = replace(ROUTES['teamorouter'], model='deepseek-flash-1214')


def run(source, output, *, key=None, transport=None, v3=False, giga_complete=None):
    if not giga_complete and (not key or not key.isascii() or not key.isprintable()):
        raise ValueError('Missing or invalid TeamoRouter credential')
    if giga_complete and not v3:
        raise ValueError('GigaChat comparison requires v3')
    req = argument_request(source) if v3 else extraction_request(source, indexed=True)
    # JSON mode guarantees no specific schema. Send the original schema as instructions.
    body = dict(model=ROUTE.model, temperature=0.2, max_tokens=8192,
                thinking={'type': 'disabled'}, response_format={'type': 'json_object'},
                messages=[
                    dict(role='system', content=req['system'] + '\nJSON Schema:\n'
                         + json.dumps(req['schema'], ensure_ascii=False)),
                    dict(role='user', content=json.dumps(req['payload'], ensure_ascii=False)),
                ])
    if giga_complete:
        body = dict(**req, model='GigaChat-3-Ultra', timeout=170, max_tokens=8192)
    if v3:
        output = output / body['model']
    output.mkdir(parents=True, exist_ok=True)
    rid = digest(req)
    receipt = output / (rid + '.json')
    result = dict(model=body['model'], request_sha256=rid,
                  wire_sha256=digest(body), state='started')
    if giga_complete:
        result['sdk_args_sha256'] = result.pop('wire_sha256')
    with receipt.open('x') as stream:
        json.dump(result, stream)
    result['state'] = 'failed'
    try:
        start = perf_counter()
        if giga_complete:
            content = json.dumps(giga_complete(**body, usage=result.setdefault('usage', {})),
                                 ensure_ascii=False)
        else:
            content = _complete(ROUTE, key.strip(), body, result, transport)
        result['seconds'] = round(perf_counter() - start, 3)
        with (output / (rid + '.response')).open('x', encoding='utf8') as stream:
            stream.write(content)
        audit = (validate_arguments(source, content, explicit=True) if v3
                 else validate_extraction(source, content, indexed=True))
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
