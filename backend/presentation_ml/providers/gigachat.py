"""Lazy official SDK transport. Never logs payloads, responses or credentials."""

import json
import os

from app.core.errors import AppError
from app.ml.errors import NETWORK_FAILURES, PUBLIC_ERRORS, ProviderFailure
from app.ml.provider_metrics import time_provider_phase


def _provider_error(code):
    return AppError(502, code, PUBLIC_ERRORS[code])


def _request_document(*, system, payload, schema, timeout, model=None,
                      max_tokens=None, usage=None):
    # Import inside invocation: readiness must not initialize the model or SDK.
    import httpx
    from gigachat import GigaChat
    from gigachat.exceptions import LengthFinishReasonError, ResponseError

    credentials = os.getenv("GIGACHAT_CREDENTIALS", "").strip()
    model = model or os.getenv("GIGACHAT_MODEL", "").strip()
    if not credentials or not model:
        raise RuntimeError("GigaChat credentials and model must be configured")
    options = dict(model=model,
                   base_url="https://api.giga.chat/v1", timeout=timeout,
                   verify_ssl_certs=True, max_retries=0)
    if os.getenv("GIGACHAT_CA_BUNDLE"):
        options["ca_bundle_file"] = os.environ["GIGACHAT_CA_BUNDLE"]
    # No application-level retries: a second generation can incur extra cost.
    scope = os.getenv("GIGACHAT_SCOPE", "GIGACHAT_API_PERS")
    phase = "oauth"
    try:
        with time_provider_phase(phase), GigaChat(
            **options, credentials=credentials, scope=scope
        ) as auth_client:
            token = auth_client.get_token()
        if token is None:
            raise ProviderFailure("ML_PROVIDER_REJECTED", "oauth_upstream_4xx")
        phase = "completion"
        # Explicitly override SDK environment credentials to prevent a refresh and replay on 401.
        with time_provider_phase(phase), GigaChat(
            **options, access_token=token.access_token, credentials="", user="", password=""
        ) as client:
            response = client.chat({
                "model": model, "messages": [
                    {"role": "system", "content": system},
                    {"role": "user", "content": json.dumps(payload, ensure_ascii=False)},
                ],
                "temperature": 0.2, "stream": False,
                **({"max_tokens": max_tokens} if max_tokens is not None else {}),
                "response_format": {"type": "json_schema", "schema": schema, "strict": True},
            })
    except httpx.TransportError as exc:
        timeout_error = isinstance(exc, httpx.TimeoutException)
        code = "ML_PROVIDER_TIMEOUT" if timeout_error else "ML_PROVIDER_UNAVAILABLE"
        fallback = "timeout" if timeout_error else "transport"
        reason = NETWORK_FAILURES.get(type(exc).__name__, fallback)
        raise ProviderFailure(code, f"{phase}_{reason}") from None
    except LengthFinishReasonError:
        raise _provider_error("ML_PROVIDER_INCOMPLETE") from None
    except ResponseError as exc:
        if exc.status_code in (408, 504):
            code, reason = "ML_PROVIDER_TIMEOUT", "http_timeout"
        elif exc.status_code == 429:
            code, reason = "ML_PROVIDER_BUSY", "rate_limit"
        elif exc.status_code >= 500:
            code, reason = "ML_PROVIDER_UNAVAILABLE", "upstream_5xx"
        else:
            code, reason = "ML_PROVIDER_REJECTED", "upstream_4xx"
        raise ProviderFailure(code, f"{phase}_{reason}") from None
    if usage is not None:
        for field in ('prompt_tokens', 'completion_tokens'):
            count = getattr(getattr(response, 'usage', None), field, None)
            if type(count) is int and count >= 0:
                usage[field] = count
    choice = response.choices[0] if response.choices else None
    if choice and choice.finish_reason == "blacklist":
        raise ProviderFailure("ML_PROVIDER_REJECTED", "blacklist")
    if choice is None or choice.finish_reason != "stop":
        raise _provider_error("ML_PROVIDER_INCOMPLETE")
    content = choice.message.content
    if not isinstance(content, str) or len(content.encode()) > 8_000_000:
        raise ValueError("Invalid GigaChat document size")
    return json.loads(content)


class GigaChatProvider:
    def complete_json(self, *, system, payload, schema, timeout):
        return _request_document(system=system, payload=payload, schema=schema, timeout=timeout)
