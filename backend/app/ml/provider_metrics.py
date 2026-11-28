"""Collect bounded provider phase timings in the ML subprocess."""

from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from time import monotonic

provider_timings: ContextVar[dict[str, int] | None] = ContextVar(
    "provider_timings", default=None
)


@contextmanager
def time_provider_phase(phase: str) -> Iterator[None]:
    started = monotonic()
    try:
        yield
    finally:
        if (timings := provider_timings.get()) is not None:
            timings[phase] = round((monotonic() - started) * 1000)
