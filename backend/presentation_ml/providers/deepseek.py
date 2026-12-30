"""One TeamoRouter request per stage. No automatic retries or provider fallback."""

import asyncio
import json
import os

import httpx

from app.core.errors import AppError
from app.ml.errors import PUBLIC_ERRORS, ProviderFailure
from app.ml.provider_metrics import time_provider_phase

URL = "https://api.teamorouter.com/v1/chat/completions"
MODEL = "deepseek-flash-1214"


def _invalid(_):
    raise ValueError("Invalid JSON constant")


def _unique(pairs):
    result = dict(pairs)
    if len(result) != len(pairs):
        raise ValueError("Duplicate JSON field")
    return result


def _parse(raw):
    try:
        return json.loads(raw, object_pairs_hook=_unique, parse_constant=_invalid)
    except (ValueError, RecursionError, OverflowError):
        raise ValueError("Invalid provider JSON") from None


async def _send(body, key, timeout, limit):
    headers = {"Authorization": "Bearer " + key, "Accept-Encoding": "identity"}
    async with (
        asyncio.timeout(timeout),
        httpx.AsyncClient(timeout=timeout, trust_env=False, follow_redirects=False) as client,
        client.stream("POST", URL, json=body, headers=headers) as response,
    ):
        status = response.status_code
        if status in (408, 504):
            raise ProviderFailure("ML_PROVIDER_TIMEOUT", "completion_http_timeout")
        if status == 429:
            raise ProviderFailure("ML_PROVIDER_BUSY", "completion_rate_limit")
        if status >= 500:
            raise ProviderFailure("ML_PROVIDER_UNAVAILABLE", "completion_upstream_5xx")
        if status != 200:
            raise ProviderFailure("ML_PROVIDER_REJECTED", "completion_upstream_4xx")
        raw = bytearray()
        async for part in response.aiter_bytes():
            if len(raw) + len(part) > limit:
                raise ValueError("Provider response too large")
            raw.extend(part)
        return _parse(raw)


def complete(*, system, payload, schema, timeout, phase):
    key = os.getenv("TEAMOROUTER_API_KEY", "").strip()
    if not key or not key.isascii() or not key.isprintable():
        raise AppError(503, "ML_UNAVAILABLE", PUBLIC_ERRORS["ML_UNAVAILABLE"])
    semantic = phase == "semantic"
    body = dict(
        model=MODEL,
        temperature=0.2,
        thinking={"type": "disabled"},
        max_tokens=8192 if semantic else 16384,
        response_format={"type": "json_object"},
        messages=[
            dict(
                role="system",
                content=system + "\nJSON Schema:\n" + json.dumps(schema, ensure_ascii=False),
            ),
            dict(role="user", content=json.dumps(payload, ensure_ascii=False)),
        ],
    )
    try:
        with time_provider_phase(phase):
            envelope = asyncio.run(_send(body, key, timeout, 512_000 if semantic else 8_000_000))
    except (httpx.TimeoutException, TimeoutError):
        raise ProviderFailure("ML_PROVIDER_TIMEOUT", "completion_timeout") from None
    except httpx.HTTPError:
        raise ProviderFailure("ML_PROVIDER_UNAVAILABLE", "completion_transport") from None
    choices = envelope.get("choices") if isinstance(envelope, dict) else None
    if not isinstance(choices, list) or len(choices) != 1 or not isinstance(choices[0], dict):
        raise ValueError("Invalid provider choices")
    choice = choices[0]
    if choice.get("finish_reason") != "stop":
        raise AppError(502, "ML_PROVIDER_INCOMPLETE", PUBLIC_ERRORS["ML_PROVIDER_INCOMPLETE"])
    message = choice.get("message")
    if not isinstance(message, dict) or not isinstance(message.get("content"), str):
        raise ValueError("Invalid provider message")
    # Keep extraction JSON intact for the size, duplicate-key and schema checks in semantic.py.
    if semantic:
        return message["content"]
    document = _parse(message["content"])
    if not isinstance(document, dict):
        raise ValueError("Expected a JSON object")
    return document


class DeepSeekProvider:
    def complete_json(self, *, system, payload, schema, timeout):
        return complete(
            system=system, payload=payload, schema=schema, timeout=timeout, phase="completion"
        )
