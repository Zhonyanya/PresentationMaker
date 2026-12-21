import json

import httpx
import pytest

from tools import fact_api_probe as probe


def answer(**changes):
    fact = dict(sentence=1, relation='produces', status='reported', negated=False,
                subject=[1, 1], predicate=[2, 2], value=[3, 3], object=[4, 4])
    return json.dumps({'facts': [dict(fact, **changes)]})


def test_default_is_offline_and_text_free(monkeypatch, capsys):
    def forbidden(*args, **kwargs):
        pytest.fail('unexpected client')

    monkeypatch.setattr(httpx, 'Client', forbidden)
    monkeypatch.setenv('TF_API_KEY', 'PRIVATE')
    probe.main([])
    output = json.loads(capsys.readouterr().out)
    assert output['sentences'] == 1 and output['sent'] is False
    assert 'PRIVATE' not in str(output) and 'насос' not in str(output)


def test_restores_original_offsets_without_copying_text():
    sample = probe.Fragment('t', 3, 50, 'Завод выпустил 12,5 тонны сырья.')
    item, = probe.decode(answer(object=[4, 5]), [sample])
    assert item['block_id'] == 't' and item['page'] == 3
    assert item['spans']['value'] == [65, 69]
    assert item['spans']['object'] == [70, 81]
    assert 'сырья' not in json.dumps(item, ensure_ascii=False)
    assert probe.decode('{"facts":[]}', [sample]) == []


def test_second_sentence_and_disjoint_qualifiers():
    sample = probe.Fragment('t', 1, 0, 'Выручка не выросла на 5% в 2024 году.')
    content = json.dumps({'facts': [dict(
        sentence=2, relation='metric_change', status='reported', direction='increase',
        negated=True, subject=[1, 1], predicate=[3, 3], negation=[2, 2],
        value=[5, 5], unit=[6, 6], period=[8, 9],
    )]})
    item, = probe.decode(content, [probe.DEMO, sample])
    spans = item['spans']
    assert sample.text[slice(*spans['period'])] == '2024 году'
    assert sample.text[slice(*spans['negation'])] == 'не'
    assert sample.text[slice(*spans['value'])] == '5'


def test_send_requires_both_flags_and_explicit_document(tmp_path, monkeypatch):
    def forbidden(*args, **kwargs):
        pytest.fail('unexpected client')

    monkeypatch.setattr(httpx, 'Client', forbidden)
    for args in (['--send'], ['--output', str(tmp_path)], ['--document', 'f1'],
                 ['--send', '--output', str(tmp_path), '--cases', 'pack.json']):
        with pytest.raises(SystemExit):
            probe.main(args)


@pytest.mark.parametrize('bad', [
    'no JSON', '{}', answer(sentence=2), answer(subject=[0, 1]),
    answer(value=[True, 3]), answer(value=[2, 2]), answer(value=[3, 999]),
    answer(value=[4, 3]), answer(value='15'), answer(extra='invented'),
    answer(period=[1, 2]), answer(status='confirmed'), answer(negated=1),
])
def test_bad_proposals_are_rejected(bad):
    with pytest.raises(ValueError):
        probe.decode(bad, [probe.DEMO])


def test_live_is_one_selectel_call_only_and_cannot_replay(tmp_path, monkeypatch):
    seen = []

    def respond(request):
        seen.append(request)
        assert str(request.url) == 'https://api.tf.selcloud.ru/v1/chat/completions'
        assert request.headers['authorization'] == 'Bearer PRIVATE'
        body = json.loads(request.content)
        assert body['model'] == 'deepseek-v4.1-flash-1017'
        assert body['max_tokens'] == 500
        assert 'насос' in body['messages'][1]['content']
        assert 'PRIVATE' not in str(body)
        return httpx.Response(200, json={
            'choices': [{'finish_reason': 'stop', 'message': {'content': answer()}}],
            'usage': {'prompt_tokens': 345, 'completion_tokens': 90, 'secret': 'PRIVATE'},
        })

    monkeypatch.setenv('TF_API_KEY', 'PRIVATE')
    transport = httpx.MockTransport(respond)
    path = tmp_path / 'attempts'
    probe.run([probe.DEMO], path, transport=transport)
    with pytest.raises(FileExistsError):
        probe.run([probe.DEMO], path, transport=transport)
    assert len(seen) == 1
    receipt, = path.glob('*.json')
    text = receipt.read_text(encoding='utf8')
    data = json.loads(text)
    assert data['result'] == 'candidates' and len(data['facts']) == 1
    assert data['usage'] == {'prompt_tokens': 345, 'completion_tokens': 90}
    assert 'PRIVATE' not in text and 'насос' not in text


@pytest.mark.parametrize('failure', ['timeout', 'redirect', '429', 'malformed', 'truncated'])
def test_failure_is_recorded_without_retry_or_body(tmp_path, monkeypatch, failure):
    calls = []

    def respond(request):
        calls.append(request)
        if failure == 'timeout':
            raise httpx.ReadTimeout('PRIVATE')
        if failure == 'redirect':
            return httpx.Response(302, headers={'location': 'https://example.com'})
        if failure == '429':
            return httpx.Response(429, text='PRIVATE')
        return httpx.Response(200, json={'choices': [{
            'finish_reason': 'length' if failure == 'truncated' else 'stop',
            'message': {'content': answer() if failure == 'truncated' else 'PRIVATE'},
        }]})

    monkeypatch.setenv('TF_API_KEY', 'PRIVATE')
    result = probe.run([probe.DEMO], tmp_path, transport=httpx.MockTransport(respond))
    assert result['result'] == 'failed' and len(calls) == 1
    receipt, = tmp_path.glob('*.json')
    assert 'PRIVATE' not in receipt.read_text(encoding='utf8')
    assert json.loads(receipt.read_bytes())['result'] == 'failed'


def test_cli_rejects_modified_pack_and_missing_key(tmp_path, monkeypatch):
    monkeypatch.delenv('TF_API_KEY', raising=False)
    path = tmp_path / 'pack.json'
    path.write_text('[]')
    with pytest.raises(SystemExit):
        probe.main(['--cases', str(path), '--document', 'f2'])
    with pytest.raises(SystemExit):
        probe.main(['--send', '--output', str(tmp_path)])
    assert list(tmp_path.iterdir()) == [path]


def test_frozen_selection_never_sends_labels_or_other_sentences():
    from presentation_ml.source_document import text_blocks

    texts = ['Выпуск превысил 12 тысяч единиц.', 'Проект стоит 5 миллионов рублей.',
             'Число заявок достигло 40 тысяч.', 'Секретное значение составило 77 единиц.']
    doc = text_blocks('\n\n'.join(texts))
    batch = probe.select(doc)
    assert [s.text for s in batch] == texts[:3]
    assert 'Секретное' not in str(probe.payload(batch))
    for f in batch:
        block, = [b for b in doc.blocks if b.id == f.block_id]
        assert block.text[f.start:f.start + len(f.text)] == f.text
