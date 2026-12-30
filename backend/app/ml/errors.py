"""Error codes allowed across the isolated ML process boundary."""

from app.core.errors import AppError

PROVIDER_PHASES = ("oauth", "completion")
NETWORK_FAILURES = {
    "ConnectTimeout": "connect_timeout",
    "ReadTimeout": "read_timeout",
    "WriteTimeout": "write_timeout",
    "PoolTimeout": "pool_timeout",
    "ConnectError": "connect",
    "ReadError": "read",
    "WriteError": "write",
    "RemoteProtocolError": "remote_protocol",
    "LocalProtocolError": "local_protocol",
    "ProxyError": "proxy",
}
PROVIDER_FAILURE_REASONS = frozenset(
    {"transport", "upstream_5xx", "blacklist", "upstream_4xx"}
    | {
        f"{phase}_{reason}"
        for phase in PROVIDER_PHASES
        for reason in (*NETWORK_FAILURES.values(), "timeout", "transport", "http_timeout",
                       "upstream_5xx", "upstream_4xx", "rate_limit")
    }
)


class ProviderFailure(AppError):
    def __init__(self, code, reason):
        self.reason = reason
        super().__init__(502, code, PUBLIC_ERRORS[code])


PUBLIC_ERRORS = {
    "ML_UNAVAILABLE": "ML-модуль недоступен.",
    "ML_CAPABILITY_UNAVAILABLE": "ML не поддерживает эту операцию.",
    "INVALID_ML_RESPONSE": "ML вернул документ неверного формата.",
    "GENERATION_FAILED": "Ошибка выполнения ML.",
    "NO_TABLE_COMPARISONS": "В таблицах нет распознанных сравнений по периодам.",
    "ML_PROVIDER_TIMEOUT": "Модель не успела ответить.",
    "ML_PROVIDER_UNAVAILABLE": "Сервис генерации временно недоступен.",
    "ML_PROVIDER_BUSY": "Сервис генерации отклонил запрос из-за лимита. Попробуйте позже.",
    "ML_PROVIDER_REJECTED": "Сервис генерации отклонил запрос на создание документа.",
    "ML_PROVIDER_INCOMPLETE": "Модель вернула неполный ответ.",
}
