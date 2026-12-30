# Тесты и проверка сборки

[К началу](../../README.md) · [Все руководства](../README.md)

## Тесты

Из `frontend/`: `npm ci && npm test && npm run build && npm audit` — установка, тесты, типы/сборка и аудит зависимостей.

`npm test` — тесты фронтенда (Vitest):

- контракт API и Zod-валидация (`domain/presentation.test.ts`);
- операции mock-редактора: добавление, удаление, дублирование, перестановка, перенос содержимого при смене макета, разделение (`domain/operations.test.ts`);
- демо-генератор на всех примерах (`api/mock/mock-generator.test.ts`);
- серверный клиент `/api/v1`: сессии, конфликт/повтор, polling и восстановление (`api/server-api.test.ts`);
- подбор шрифта и границы элементов (`layouts/text-fit.test.ts`);
- экспорт: PPTX распаковывается и проверяется XML — текст редактируемый, нет картинок, есть все макеты, цвета/шрифт темы, заметки (`export/pptx-export.test.ts`).

Backend, из `backend/`:

```bash
uv run --locked ruff check app tests alembic
uv run --locked pytest -q
```

Без явных `PM_TEST_DATABASE_URL` и `PM_TEST_REDIS_URL` интеграционные тесты пропускаются. Для их запуска нужна **отдельная пустая БД с именем, оканчивающимся `_test`**, и отдельный тестовый Redis: тесты применяют миграции, очищают таблицы и запускают настоящие Celery-процессы. Из `backend/`:

```bash
PM_TEST_DATABASE_URL=postgresql+psycopg://USER:PASSWORD@localhost/presentation_maker_test \
PM_TEST_REDIS_URL=redis://localhost:6379/1 uv run --locked pytest -q
```

Проверяются границы схем/ID, область правки, безопасные ошибки ML, HTTP/CSRF, изоляция пользователей, идемпотентность, публикация и восстановление очереди. Общая фикстура проходит Python/JSON Schema, Zod и браузерный PPTX-экспорт. Это не приёмка реального ML.

Опциональное покрытие (из `backend/`, с теми же тестовыми URL для полного прогона):

```bash
uv run --with coverage coverage run --branch --concurrency=greenlet,thread --source=app -m pytest -q
uv run --with coverage coverage report -m
```

Browser smoke требует запущенного полного стенда с **fixture**, проверяет регистрацию, генерацию, остановку ожидания, reload, команду, скачивание PPTX и изоляцию пользователей. Из `backend/`:

```bash
uv run --with playwright python -m playwright install chromium
PM_BROWSER_URL=http://localhost:8080 uv run --with playwright python tests/browser_smoke.py
```

Для ручного frontend-сервера замените URL на `http://localhost:5173`. Ожидания smoke привязаны к фикстуре, не к произвольной реальной модели.
