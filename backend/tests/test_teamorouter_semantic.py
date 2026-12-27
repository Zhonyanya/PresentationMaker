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
