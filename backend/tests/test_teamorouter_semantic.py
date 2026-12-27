import json

import httpx
import pytest

from presentation_ml.source_document import text_blocks
from tools.teamorouter_semantic import run


@pytest.mark.parametrize('status', [200, 401, 307])
def test_one_attempt_per_source(tmp_path, status):
    requests = []

    def respond(request):
        requests.append(request)
        body = json.loads(request.content)
        assert body['model'] == 'deepseek-flash-1214'
        assert body['response_format']['type'] == 'json_object'
        assert json.loads(body['messages'][1]['content'])['sentences'][0]['id'] == 1
        return httpx.Response(status, json={'choices': [
            {'finish_reason': 'stop',
             'message': {'content': '{"version":"semantic-v2","facts":[]}'}}
        ]})

    def call():
        return run(text_blocks('В 2024 году выручка выросла на 5%.'), tmp_path, key='private-test',
                   transport=httpx.MockTransport(respond))

    if status == 200:
        assert call()['verdicts'] == {}
    else:
        with pytest.raises(httpx.HTTPStatusError):
            call()
    with pytest.raises(FileExistsError):
        call()
    assert len(requests) == 1
    assert all('private-test' not in p.read_text() for p in tmp_path.iterdir())


def test_paired_request_and_scoring(tmp_path):
    from tools.argument_trial import score

    source = text_blocks('В 2024 году выручка выросла на 8%.')
    row = dict(sentence=1, subject='выручка', target=None, relation='metric_change',
               direction='increase', value='8', unit='%', status='reported', negated=False,
               bound=None, period='2024 году', comparison_period=None,
               owner=None, owner_sentence=None, period_sentence=None)
    body = dict(version='semantic-v3', facts=[row])

    def giga(**kwargs):
        assert kwargs['schema']['properties']['version']['const'] == 'semantic-v3'
        return body

    def respond(request):
        assert 'period_sentence' in json.loads(request.content)['messages'][0]['content']
        return httpx.Response(200, json={'choices': [
            {'finish_reason': 'stop', 'message': {'content': json.dumps(body)}}
        ]})

    a = run(source, tmp_path, v3=True, giga_complete=giga)
    b = run(source, tmp_path, v3=True, key='test', transport=httpx.MockTransport(respond))
    assert a['request_sha256'] == b['request_sha256']
    assert a['reasons'] == b['reasons'] == {'pointer': 1}
    with pytest.raises(FileExistsError):
        run(source, tmp_path, v3=True, giga_complete=giga)
    stats = score(source, body, 'D')['counts']
    assert stats['supported_rejected'] == stats['without_links_corroborated'] == 1
    with pytest.raises(ValueError):
        score(source, body, '')
