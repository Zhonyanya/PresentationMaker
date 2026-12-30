"""Provider boundary and prompt migration checks: no live requests."""

import hashlib
from types import SimpleNamespace

import pytest


@pytest.mark.parametrize(("failure", "code"), [
    ("timeout", "ML_PROVIDER_TIMEOUT"),
    ("oauth", "ML_PROVIDER_TIMEOUT"),
    ("protocol", "ML_PROVIDER_UNAVAILABLE"),
    ("gateway", "ML_PROVIDER_TIMEOUT"),
    ("unauthorized", "ML_PROVIDER_REJECTED"),
    ("server", "ML_PROVIDER_UNAVAILABLE"),
    ("quota", "ML_PROVIDER_BUSY"),
    ("length", "ML_PROVIDER_INCOMPLETE"),
])
def test_gigachat_reports_actionable_failure_without_exposing_the_response(
    monkeypatch, failure, code,
):
    import gigachat
    import httpx
    from gigachat import exceptions

    from app.core.errors import AppError
    from presentation_ml.providers.gigachat import _request_document

    chat_calls = []

    class Client:
        def __init__(self, **options):
            assert options["max_retries"] == 0
            assert options["verify_ssl_certs"] is True
            self.options = options

        def __enter__(self):
            return self

        def __exit__(self, *_):
            return False

        def get_token(self):
            if failure == "oauth":
                raise httpx.ConnectTimeout("private context")
            assert self.options["credentials"] == "test-only"
            return SimpleNamespace(access_token="private test token")

        def chat(self, _):
            assert self.options["credentials"] == self.options["user"] == ""
            assert self.options["password"] == ""
            assert self.options["access_token"] == "private test token"
            chat_calls.append(True)
            assert failure != "oauth"
            if failure == "protocol":
                raise httpx.RemoteProtocolError("private context")
            if failure == "timeout":
                raise httpx.ReadTimeout("private context")
            if failure != "length":
                status = {"gateway": 504, "server": 500, "quota": 429, "unauthorized": 401}[failure]
                raise exceptions.ResponseError(
                    "https://invalid.example", status, b"private body", None
                )
            return SimpleNamespace(choices=[SimpleNamespace(finish_reason="length")])

    monkeypatch.setattr(gigachat, "GigaChat", Client)
    monkeypatch.setenv("GIGACHAT_CREDENTIALS", "test-only")
    monkeypatch.setenv("GIGACHAT_MODEL", "GigaChat-3-Ultra")
    with pytest.raises(AppError) as error:
        _request_document(system="", payload={}, schema={}, timeout=5)
    assert len(chat_calls) == (0 if failure == "oauth" else 1)
    assert error.value.code == code
    assert "private" not in error.value.message
    expected_reason = {
        "timeout": "completion_read_timeout",
        "oauth": "oauth_connect_timeout",
        "protocol": "completion_remote_protocol",
    }.get(failure)
    if expected_reason:
        assert error.value.reason == expected_reason


@pytest.mark.parametrize(('operation', 'digest'), [
    ('generate', '81b11d685f67c5c72503bef9adc7d65f1090cc13f55dacd3ab1b1d3b9dbd8959'),
    ('revise', '48b726cce216e20689db03bb8f8fe1e2ef2c13479f66b0970490fdf826b0409b'),
])
def test_prompt_migration_preserves_existing_messages(operation, digest, monkeypatch):
    from presentation_ml.prompts import build_prompt

    monkeypatch.setenv('PM_ML_PROMPT_VERSION', 'v1')
    assert hashlib.sha256(build_prompt(operation).encode()).hexdigest() == digest


def test_unknown_provider_fails_before_any_fallback(monkeypatch):
    from presentation_ml.providers import get_provider

    monkeypatch.setenv('PM_ML_PROVIDER', 'not-configured')
    with pytest.raises(NotImplementedError, match='Unsupported ML provider'):
        get_provider()


def test_transport_calls_selected_provider_once(monkeypatch):
    from presentation_ml import transport

    calls = []

    class FakeProvider:
        def complete_json(self, **kwargs):
            calls.append(kwargs)
            return {'title': 'Доклад', 'slides': []}

    monkeypatch.setattr(transport, 'get_provider', lambda: FakeProvider())
    result = transport.request_document(system='rules', payload={'text': 'source'},
                                        schema={'type': 'object'}, timeout=30)
    assert result['title'] == 'Доклад'
    assert calls == [{'system': 'rules', 'payload': {'text': 'source'},
                      'schema': {'type': 'object'}, 'timeout': 30}]


def test_prompt_v2_is_explicit_and_operation_specific(monkeypatch):
    from presentation_ml.prompts import build_prompt

    monkeypatch.setenv('PM_ML_PROMPT_VERSION', 'v2')
    generated = build_prompt('generate')
    revised = build_prompt('revise')
    assert 'Самоотчёт' in generated
    assert 'document.title' in revised
    assert 'unsupported' in revised
    assert generated != revised


def test_unknown_prompt_version_is_rejected(monkeypatch):
    from presentation_ml.prompts import build_prompt

    monkeypatch.setenv('PM_ML_PROMPT_VERSION', 'unknown')
    with pytest.raises(ValueError, match='prompt version'):
        build_prompt('generate')


def test_revision_wire_prompt_separately_versions_internal_protocol():
    from presentation_ml.prompts import REVISION_WIRE_VERSION, build_revision_prompt

    assert REVISION_WIRE_VERSION == 'v3'
    prompt = build_revision_prompt()
    assert '{"unsupported":true}' not in prompt
    assert '"status":"unsupported","document":null' in prompt
    assert '"status":"applied"' in prompt


def test_prompt_v3_limits_short_sources_without_invented_followups(monkeypatch):
    from presentation_ml.prompts import build_prompt

    monkeypatch.setenv('PM_ML_PROMPT_VERSION', 'v3')
    generated = build_prompt('generate')
    assert 'ровно slideCount' in generated and 'максимум 4 слайда' not in generated
    assert 'обратную связь' in generated
    assert 'document.title' in build_prompt('revise')


def test_v4_preserves_scope_and_strength_without_changing_v3(monkeypatch):
    from presentation_ml.prompts import build_prompt

    monkeypatch.setenv('PM_ML_PROMPT_VERSION', 'v3')
    original = build_prompt('generate')
    monkeypatch.setenv('PM_ML_PROMPT_VERSION', 'v4')
    generated = build_prompt('generate')
    assert original in generated
    assert 'степень уверенности' in generated
    assert 'адресатов' in generated
    assert 'степень уверенности' in build_prompt('revise')


def test_v5_uses_source_section_coverage_without_replacing_v4(monkeypatch):
    from presentation_ml.prompts import build_prompt

    monkeypatch.setenv('PM_ML_PROMPT_VERSION', 'v4')
    original = build_prompt('generate')
    monkeypatch.setenv('PM_ML_PROMPT_VERSION', 'v5')
    assert original in build_prompt('generate')
    assert 'source_sections' in build_prompt('generate')


def test_v6_is_standalone_and_keeps_metric_identity(monkeypatch):
    from presentation_ml.prompts import build_prompt, build_revision_prompt

    monkeypatch.setenv('PM_ML_PROMPT_VERSION', 'v6')
    prompt = build_prompt('generate')
    assert 'название показателя' in prompt
    assert 'Не вычисляй' in prompt
    assert 'source_sections' in prompt
    assert 'Дополнение v3' not in prompt and 'Дополнение v4' not in prompt
    assert 'revision-wire-v3' in build_revision_prompt()
