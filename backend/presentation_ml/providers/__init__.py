"""Provider selection without initializing network clients."""

import os
from typing import Protocol


class JsonProvider(Protocol):
    def complete_json(self, *, system: str, payload: dict, schema: dict,
                      timeout: float) -> object: ...


def provider_name() -> str:
    return os.getenv('PM_ML_PROVIDER', 'deepseek').strip().lower()


def get_provider() -> JsonProvider:
    name = provider_name()
    if name == 'deepseek':
        from .deepseek import DeepSeekProvider

        return DeepSeekProvider()

    if name == 'gigachat':
        from .gigachat import GigaChatProvider

        return GigaChatProvider()
    raise NotImplementedError('Unsupported ML provider')
