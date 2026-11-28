"""Exercise the real provider adapter with deterministic network failures."""

from types import SimpleNamespace
from unittest.mock import patch

import httpx
from gigachat.exceptions import ResponseError

from presentation_ml.providers.gigachat import GigaChatProvider


class FailingClient:
    def __init__(self, failure):
        self.failure = failure

    def __enter__(self):
        return self

    def __exit__(self, *_):
        return False

    def get_token(self):
        return SimpleNamespace(access_token="fixture-token")

    def chat(self, _):
        if self.failure == "timeout":
            raise httpx.ReadTimeout("test upstream delay")
        if self.failure == "quota":
            raise ResponseError("https://fixture.invalid", 429, b"test upstream body", None)
        raise AssertionError("Unknown scenario")


def generate(*, text, **_):
    scenario = text.splitlines()[0]
    with (
        patch.dict(
            "os.environ", GIGACHAT_CREDENTIALS="fixture-key", GIGACHAT_MODEL="fixture-model"
        ),
        patch("gigachat.GigaChat", side_effect=lambda **_: FailingClient(scenario)),
    ):
        return GigaChatProvider().complete_json(system="", payload={}, schema={}, timeout=2)
