from copy import deepcopy

import pytest

from tools.coverage_trial import check_split, fingerprint, release


def case(i):
    return {'url': f'https://example.org/{i}', 'sha256': str(i), 'targets': [1, 2, 3],
            'source': {'blocks': [{'kind': 'text', 'id': 'a',
                                   'text': ' '.join(f'w{i}x{j}' for j in range(18))}]}}


@pytest.mark.parametrize('field', ['url', 'sha256', 'source'])
def test_overlap_with_known_or_reserved_document_blocks_trial(field):
    cases = [case(i) for i in range(12)]
    assert check_split(cases, [case(12)]) == 0
    cases[0][field] = case(12)[field]
    with pytest.raises(ValueError):
        check_split(cases, [case(12)])
    cases[0][field] = cases[1][field]
    with pytest.raises(ValueError):
        check_split(cases, [])


def test_empty_or_unreviewed_is_not_success():
    score = dict(status='empty', confirmed_targets=0, confirmed_documents=0, precision=None)
    before = dict(input_sha256='same', max_overlap=.03, reviews=dict(packet=score, prompt=score),
                  total=dict(documents=12, targets=36, changes_supported=0, false_alarms=0,
                             pairs_resolved=0))
    after = deepcopy(before)
    assert not release(before, after)['precision']
    after['reviews']['packet'].update(status='complete', confirmed_targets=12,
                                      confirmed_documents=7, precision=.95)
    assert not release(before, after)['resolved_pairs']
    after['total']['pairs_resolved'] = 6
    assert all(release(before, after).values())
    for invalid in [dict(input_sha256='different'), dict(max_overlap=None)]:
        with pytest.raises(ValueError):
            release(before, after | invalid)
    after['reviews']['packet']['status'] = 'incomplete'
    with pytest.raises(ValueError):
        release(before, after)


def test_freeze_changes_with_code_but_not_line_endings(tmp_path):
    folder = tmp_path / 'presentation_ml'
    folder.mkdir()
    module = folder / 'rule.py'
    module.write_bytes(b'old\n')
    locked = fingerprint(tmp_path)
    module.write_bytes(b'old\r\n')
    assert locked == fingerprint(tmp_path)
    module.write_bytes(b'new\n')
    assert locked != fingerprint(tmp_path)
