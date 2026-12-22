import json
from types import SimpleNamespace

import httpx
import pytest

from tools import fact_api_probe as probe

VALID = {
    'sentence': 1, 'relation': 'produces', 'status': 'reported', 'negated': False,
    'subject': [1, 1], 'predicate': [2, 2], 'value': [3, 3], 'object': [4, 4],
}
CONTENT = json.dumps({'facts': [VALID]})


@pytest.mark.parametrize('name,key,host,path,model', [
    ('deepseek', 'DEEPSEEK_API_KEY', 'api.deepseek.com', '/chat/completions', 'deepseek-flash'),
    ('teamorouter', 'TEAMOROUTER_API_KEY', 'api.teamorouter.com', '/v1/chat/completions',
     'deepseek-flash'),
    ('selectel', 'TF_API_KEY', 'api.tf.selcloud.ru', '/v1/chat/completions',
     'deepseek-v4.1-flash-1017'),
])
def test_one_key_per_route(monkeypatch, tmp_path, name, key, host, path, model):
    monkeypatch.setenv('GIGACHAT_CREDENTIALS', 'unrelated')
    calls = []

    def respond(request):
        calls.append(request)
        assert request.url == httpx.URL('https://' + host + path)
        assert request.headers['authorization'] == 'Bearer only-this-key'
        body = json.loads(request.content)
        assert body['model'] == model and body['max_tokens'] == 500
        if name == 'deepseek':
            assert body['thinking'] == {'type': 'disabled'}
            assert body['response_format'] == {'type': 'json_object'}
        return httpx.Response(200, json={
            'choices': [{'finish_reason': 'stop', 'message': {'content': CONTENT}}],
        })

    transport = httpx.MockTransport(respond)
    monkeypatch.delenv(key, raising=False)
    with pytest.raises(ValueError):
        probe.run([probe.DEMO], tmp_path, provider=name, transport=transport)
    assert not calls and not list(tmp_path.iterdir())
    monkeypatch.setenv(key, 'only-this-key')
    result = probe.run([probe.DEMO], tmp_path, provider=name, transport=transport)
    assert result['provider'] == name and result['model'] == model
    assert result['result'] == 'candidates' and len(calls) == 1
    assert 'only-this-key' not in json.dumps(result)


def test_same_model_alias_but_different_provider_cannot_share_receipts(monkeypatch, tmp_path):
    calls = []

    def respond(request):
        calls.append(request.url.host)
        return httpx.Response(429, text='SENSITIVE')

    monkeypatch.setenv('DEEPSEEK_API_KEY', 'first')
    monkeypatch.setenv('TEAMOROUTER_API_KEY', 'second')
    for provider in ['deepseek', 'teamorouter']:
        result = probe.run([probe.DEMO], tmp_path, provider=provider,
                           transport=httpx.MockTransport(respond))
        assert result['result'] == 'failed' and 'SENSITIVE' not in json.dumps(result)
        with pytest.raises(FileExistsError):
            probe.run([probe.DEMO], tmp_path, provider=provider,
                      transport=httpx.MockTransport(respond))
    assert calls == ['api.deepseek.com', 'api.teamorouter.com']
    assert len(list(tmp_path.glob('*.json'))) == 2


@pytest.mark.parametrize('failure', [False, True])
def test_gigachat_uses_existing_sdk_without_generator_settings(monkeypatch, tmp_path, failure):
    import gigachat
    from gigachat.models import Chat

    monkeypatch.setenv('GIGACHAT_CREDENTIALS', 'fake-test-only')
    monkeypatch.delenv('GIGACHAT_MODEL', raising=False)
    calls = []

    class Client:
        def __init__(self, **options):
            assert options['max_retries'] == 0 and options['verify_ssl_certs']
            assert options['model'] == 'GigaChat-3-Ultra'

        def __enter__(self):
            return self

        def __exit__(self, *_):
            pass

        def get_token(self):
            return SimpleNamespace(access_token='private-test')

        def chat(self, body):
            calls.append(body)
            Chat.model_validate(body)
            assert body['max_tokens'] == 500
            assert body['response_format']['schema']['properties']['facts']['type'] == 'array'
            if failure:
                raise httpx.ReadTimeout('private-test')
            return SimpleNamespace(
                choices=[SimpleNamespace(finish_reason='stop',
                                         message=SimpleNamespace(content=CONTENT))],
                usage=SimpleNamespace(prompt_tokens=123, completion_tokens=46),
            )

    monkeypatch.setattr(gigachat, 'GigaChat', Client)
    result = probe.run([probe.DEMO], tmp_path, provider='gigachat')
    assert result['result'] == ('failed' if failure else 'candidates')
    assert len(calls) == 1 and 'private-test' not in json.dumps(result)
    if not failure:
        assert result['usage'] == {'prompt_tokens': 123, 'completion_tokens': 46}


@pytest.mark.parametrize('provider', ['gigachat', 'selectel', 'deepseek', 'teamorouter'])
def test_readiness_without_secrets_or_network(provider, capsys, monkeypatch):
    def forbidden(*args, **kwargs):
        pytest.fail('unexpected network')

    monkeypatch.setattr(httpx, 'Client', forbidden)
    probe.main(['--provider', provider])
    report = json.loads(capsys.readouterr().out)
    assert report['provider'] == provider and not report['sent']
    assert report['sentences'] == 1 and report['request_sha256']
    assert 'насос' not in str(report)


def test_unknown_route_cannot_receive_any_key(monkeypatch, tmp_path):
    monkeypatch.setenv('TF_API_KEY', 'PRIVATE')
    with pytest.raises(ValueError):
        probe.run([probe.DEMO], tmp_path, provider='https://example.org')
    assert not list(tmp_path.iterdir())


@pytest.mark.parametrize('text,changes', [
    ('Завод выпустил 8 000 насосов.', dict(value=[3, 3], object=[5, 5])),
    ('Завод выпустил 8\u202f000 насосов.', dict(value=[4, 4], object=[5, 5])),
    ('Завод выпустил 8 тыс. насосов.', dict(object=[6, 6])),
    ('Завод выпустил 8 насосов.', dict(value=[3, 3], object=None)),
    ('Завод не выпустил 8 насосов.', dict(predicate=[3, 3], value=[4, 4], object=[5, 5])),
    ('Завод выпустил 8 насосов.', dict(predicate=[5, 5])),
])
def test_prevent_obvious_missing_evidence(text, changes):
    content = json.dumps({'facts': [dict(VALID, **changes)]})
    with pytest.raises(ValueError):
        probe.decode(content, [probe.Fragment('t', 1, 0, text)])


def test_grouped_count_and_scale_keep_exact_offsets():
    text = 'Цех выпустил 8 000 тыс. насосов.'
    fact = dict(VALID, value=[3, 4], unit=[5, 6], object=[7, 7])
    items = probe.decode(json.dumps({'facts': [fact]}), [probe.Fragment('t', 1, 0, text)])
    assert text[slice(*items[0]['spans']['value'])] == '8 000'
    assert text[slice(*items[0]['spans']['unit'])] == 'тыс.'


def test_offline_review_rechecks_evidence_and_never_opens_client(tmp_path, monkeypatch, capsys):
    def respond(request):
        return httpx.Response(200, json={
            'choices': [{'finish_reason': 'stop', 'message': {'content': CONTENT}}],
        })

    monkeypatch.setenv('TF_API_KEY', 'private')
    result = probe.run([probe.DEMO], tmp_path, transport=httpx.MockTransport(respond))
    path, = tmp_path.glob('*.json')
    monkeypatch.delenv('TF_API_KEY')
    monkeypatch.setattr(httpx, 'Client', lambda **kw: pytest.fail('must stay offline'))
    probe.main(['--review', str(path)])
    report = json.loads(capsys.readouterr().out)
    assert report['checked_candidates'] == 1 and not report['sent']
    assert report['requires_review'] and 'насос' not in str(report)
    for args in (['--provider', 'teamorouter'], ['--send', '--output', str(tmp_path)]):
        with pytest.raises(SystemExit):
            probe.main(['--review', str(path), *args])
    result['facts'][0]['spans']['value'] = [15, 16]  # 1 instead of 10
    path.write_text(json.dumps(result), encoding='utf8')
    with pytest.raises(SystemExit):
        probe.main(['--review', str(path)])


def test_same_numbered_tokens_at_a_different_address_do_not_pass_review(tmp_path, monkeypatch):
    def respond(request):
        return httpx.Response(200, json={
            'choices': [{'finish_reason': 'stop', 'message': {'content': CONTENT}}],
        })

    monkeypatch.setenv('TF_API_KEY', 'private')
    other = probe.Fragment('other', 3, 10, probe.DEMO.text)
    probe.run([other], tmp_path, transport=httpx.MockTransport(respond))
    path, = tmp_path.glob('*.json')
    with pytest.raises(SystemExit):
        probe.main(['--review', str(path)])


@pytest.mark.parametrize('text,changes', [
    ('Завод не выпустил 8 насосов.', dict(predicate=[2, 3], value=[4, 4], object=[5, 5])),
    ('Прибыль выросла на 5%.', dict(relation='metric_change', direction='increase',
                                    value=[4, 4], object=None)),
    ('Прибыль снизилась на 5%.', dict(relation='metric_change', direction='increase',
                                       value=[4, 4], object=None, unit=[5, 5])),
    ('Завод выпустил 10 насосов.', dict(object=[5, 5])),
])
def test_bad_direction_unit_or_object(text, changes):
    with pytest.raises(ValueError):
        probe.decode(json.dumps({'facts': [dict(VALID, **changes)]}),
                     [probe.Fragment('t', 1, 0, text)])


def test_gigachat_cannot_bypass_injected_transport(tmp_path, monkeypatch):
    from presentation_ml.providers import gigachat

    monkeypatch.setenv('GIGACHAT_CREDENTIALS', 'fake-test-only')
    monkeypatch.setattr(gigachat, '_request_document', lambda **kw: pytest.fail('SDK used'))
    with pytest.raises(ValueError):
        probe.run([probe.DEMO], tmp_path, provider='gigachat',
                  transport=httpx.MockTransport(lambda req: pytest.fail('network used')))


def test_gigachat_sdk_failure_has_private_receipt(monkeypatch, tmp_path):
    from gigachat.exceptions import GigaChatException

    from presentation_ml.providers import gigachat

    def fail(**kwargs):
        raise GigaChatException('sensitive')

    monkeypatch.setenv('GIGACHAT_CREDENTIALS', 'fake-test-only')
    monkeypatch.setattr(gigachat, '_request_document', fail)
    result = probe.run([probe.DEMO], tmp_path, provider='gigachat')
    assert result['result'] == 'failed' and 'sensitive' not in json.dumps(result)


def test_selectel_keeps_prior_attempt_lock(tmp_path, monkeypatch):
    import hashlib

    monkeypatch.setenv('TF_API_KEY', 'PRIVATE')
    data = json.dumps(probe.payload([probe.DEMO]), sort_keys=True).encode()
    path = tmp_path / (hashlib.sha256(data).hexdigest() + '.json')
    path.write_text('{"result":"started"}', encoding='utf8')
    with pytest.raises(FileExistsError):
        probe.run([probe.DEMO], tmp_path,
                  transport=httpx.MockTransport(lambda _: pytest.fail('duplicate')))


def test_review_does_not_allow_a_receipt_with_other_offsets(monkeypatch, tmp_path):
    monkeypatch.setenv('TF_API_KEY', 'PRIVATE')

    def respond(request):
        return httpx.Response(200, json={
            'choices': [{'finish_reason': 'stop', 'message': {'content': CONTENT}}],
        })

    fragments = [probe.DEMO]
    saved = probe.run(fragments, tmp_path, transport=httpx.MockTransport(respond))
    path, = tmp_path.glob('*.json')
    assert probe.review(fragments, 'selectel', path)['checked_candidates'] == 1
    saved['facts'][0]['block_id'] = 'another-block'
    path.write_text(json.dumps(saved), encoding='utf8')
    with pytest.raises(ValueError):
        probe.review(fragments, 'selectel', path)
