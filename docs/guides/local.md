# Локальный запуск и режимы работы

[К началу](../../README.md) · [Все руководства](../README.md)

## Быстрый старт

Для запуска без сборки используйте [комплект релиза](../DEPLOY.md).

### Полный стенд одной командой (рекомендуется)

Нужны **Docker Engine / Docker Desktop и Docker Compose v2**. Из корня репозитория:

```bash
docker compose up --build -d --wait --wait-timeout 180
```

Откройте **http://localhost:8080**, создайте аккаунт (пароль 15–128 символов), вставьте доклад и скачайте PPTX. OpenAPI: http://localhost:8080/docs. На первой сборке нужен интернет для загрузки образов и зависимостей; Node.js, Python, PostgreSQL и Redis на хост устанавливать не нужно. Копировать `.env` тоже не нужно.

Compose сам создаёт PostgreSQL/Redis, применяет миграции **до** API и worker, запускает отдельные ML/maintenance-worker и один Beat. Nginx отдаёт собранный frontend и проксирует `/api` с того же origin. API и оба worker имеют health-checks; публикация наружу — только `127.0.0.1:8080`. Проверка:

```bash
docker compose ps -a
curl --fail http://localhost:8080/api/v1/health/ready
docker compose logs --tail=100 api worker maintenance beat
docker compose down
```

`migrate` с `Exited (0)` — норма. `down` сохраняет данные в именованных томах; повторный `up` их использует. **Не добавляйте `--volumes` / `-v`, если данные нужны.** После изменения кода повторите команду с `--build`. Если порт занят: `PM_WEB_PORT=8081 docker compose up --build -d --wait --wait-timeout 180`, затем http://localhost:8081; используйте тот же `PM_WEB_PORT` в дальнейших командах Compose.

**Это локальный development-стенд с фиксированной fixture, не настоящий ИИ и не production.** Демонстрационные пароли, открытая регистрация и HTTP намеренно ограничены локальным доступом. Не выставляйте стенд в интернет. Для production нужны реальный ML-модуль в backend-образе, HTTPS, секреты и настройки из [раздела эксплуатации](operations.md#production-эксплуатация); одного `PM_ENVIRONMENT=production` недостаточно.

**Если установлен Podman вместо Docker** (проверено на rootless Podman 5.8.9), нужен Compose-провайдер. При установленном `uv`:

```bash
uvx --from podman-compose==1.6.0 podman-compose up --build -d
curl --fail http://localhost:8080/api/v1/health/ready
uvx --from podman-compose==1.6.0 podman-compose down
```

У этого провайдера нет флага Docker Compose `--wait`: порядок запуска задают `depends_on` и health-checks, а результат проверяйте через ready и `podman ps -a`. Не смешивайте команды Docker и Podman для одного стенда.

### Автономная демонстрация

Рекомендуется **Node.js 24 LTS** (`cd frontend && nvm use`, если установлен nvm); также поддерживаются Node 20.19+ и 22.12+. Версии ограничены в `frontend/package.json`, выбранная LTS — в `frontend/.nvmrc`. Все команды фронтенда выполняются из `frontend/`:

```bash
cd frontend
npm ci             # 1. зависимости по lock-файлу
VITE_API_MODE=mock npm run dev  # 2. запуск → http://localhost:5173
npm run build      # 3. production-сборка → папка dist/
npm run preview    #    посмотреть собранную версию
npm test           #    тесты (Vitest)
npm run typecheck  #    проверка типов
```

`frontend/dist/` — обычная статика. `npm run preview` — локальная проверка сборки, не production-сервер. Команды с `NAME=value` показаны для bash/zsh; в PowerShell используйте `$env:NAME="value"` перед командой. `VITE_*` из старого `.env.local` могут менять режим сборки: проверьте их при переходе между mock и HTTP.

### Серверный сценарий без Docker (разработка)

Нужны Python 3.13–3.14 (проверен 3.13), `uv`, PostgreSQL и Redis. Из `backend/` установите зависимости и настройте окружение:

```bash
uv sync --locked --python 3.13
cp -n .env.example .env
```

Создайте отдельную БД `presentation_maker`, настройте `PM_DATABASE_URL`, `PM_REDIS_URL` и `PM_ALLOWED_ORIGINS` в `backend/.env`. Затем выполните миграции и запустите **каждый сервер отдельной командой в своём терминале**, также из `backend/`:

```bash
uv run --locked alembic upgrade head
uv run --locked uvicorn app.main:app --host 127.0.0.1 --port 8000 --no-access-log --no-proxy-headers
uv run --locked celery -A app.worker:celery worker --queues=celery --hostname=ml@%h --concurrency=1 --loglevel=INFO
uv run --locked celery -A app.worker:celery worker --queues=pm.maintenance --hostname=maintenance@%h --concurrency=1 --loglevel=INFO
uv run --locked celery -A app.worker:celery beat --loglevel=INFO --schedule=./celerybeat-schedule
```

Нужен один Beat; отдельный maintenance-worker обязателен, чтобы обслуживание не ждало окончания ML. Файл расписания создаётся в `backend/` и исключён из Git. Backend на хосте работает на Linux и macOS; Windows не поддерживается (watchdog ML использует POSIX-группы процессов). **На macOS запускайте оба worker с `--pool=solo`** (вместо `--concurrency=1`): пул prefork в Celery на macOS не выполняет задачи. Тест `test_worker_hardening.py` проверяет зомби-процессы через `/proc`, поэтому полноценно проходит только на Linux.

Из `frontend/`:

```bash
npm ci
VITE_API_MODE=http VITE_DEV_PROXY_TARGET=http://127.0.0.1:8000 npm run dev
```

Открывайте **http://localhost:5173**: этот Origin разрешён в примере backend. `http://127.0.0.1:5173` — другой Origin. В `backend/.env.example` явно включён `fixture`; для реального модуля нужны `PM_ML_ADAPTER=module` и `PM_ML_MODULE=presentation_ml`. Production запрещает fixture. Интерфейс — в [ML-контракте](../../ML_CONTRACT.md).

## Пользовательский сценарий

1. **Создание.** Название (необязательно), текст доклада или плана, примерное число слайдов. Текст можно вставить, загрузить из `.txt`/`.md`/`.docx`/`.pdf` или перетащить файл в поле. Есть три демо-примера. Файлы разбираются в браузере. Backend получает текст и, при наличии брендбука, его название, цвета и имена шрифтов.
2. **Генерация.** В mock этапы имитируются и помечены как «Демо». В HTTP сначала нужен вход/регистрация; сервер принимает задание, интерфейс опрашивает его статус без выдуманных процентов. Ошибка задания не уничтожает предыдущий успешный документ.
3. **Правки.** В HTTP — просмотр 16:9, выбор слайдов и текстовые команды ко всей презентации либо указанным номерам. Ручное изменение полей, drag-and-drop, добавление и удаление скрыты. ML-правка обязана сохранять ID, число и порядок слайдов. В mock остаётся ручной редактор с инспектором, перестановкой, дублированием, удалением и автосохранением в браузере.
4. **Экспорт.** «Скачать PPTX» → имя файла, заметки докладчика, проверка перегруженных слайдов → файл.

В HTTP остановка ожидания, закрытие вкладки и logout **не отменяют серверную задачу**. После перезагрузки восстанавливаются текущий серверный документ и известная активная задача, но не приватный текст формы. В localStorage хранятся только ссылки на presentation/job, привязанные к пользователю; архива и списка работ в UI нет.

Горячие клавиши **ручного mock-редактора**: `↑/↓` — соседний слайд, `Alt+↑/↓` — переместить слайд, `Delete` — удалить слайд (когда фокус в списке слайдов), `Пробел` на миниатюре — взять и перенести стрелками. В списке пунктов: `Enter` — новый пункт, `Backspace` в пустом — удалить, `Alt+↑/↓` — порядок.

## Дизайн интерфейса

Редакционный стиль: тёплая бумажная основа, чернильный чёрный, один терракотовый акцент, линии в 1 px, без градиентов и «стекла».

- Шрифты: **Noto Serif Display** (заголовки) и **Inter Tight** (интерфейс), оба с кириллицей, подключаются локально через `@fontsource` — работают без доступа к Google Fonts.
- Токены цветов, радиусов и теней — `frontend/src/index.css`. Общие параметры анимаций — `frontend/src/components/app/motion.ts` (библиотека `motion`).
- Анимации учитывают системную настройку «Уменьшить движение» (`MotionConfig reducedMotion="user"`).
- Дизайн интерфейса и оформление слайдов — разные системы: слайды строго следуют `presentation-theme.ts`.

## Демонстрационный режим

Включён по умолчанию (`VITE_API_MODE=mock`).

- Генератор: `frontend/src/api/mock/mock-generator.ts` и `frontend/src/api/mock/text-analysis.ts`. Он выделяет заголовки (`#`, нумерация, короткие строки без точки, ЗАГЛАВНЫЕ), абзацы, списки и пары вида «Проблемы: … / Решения: …», раскладывает их по макетам и подгоняет число слайдов к запрошенному. Формулировки берутся из исходного текста, полный текст блока уходит в заметки докладчика. **Это не ИИ** — интерфейс честно помечает режим бейджем «Демо-режим».
- Ответ mock-генератора проходит ту же Zod-валидацию, что и ответ сервера.
- Проверить экран ошибки: откройте `http://localhost:5173/?mockFailEvery=1` — каждая генерация завершится ошибкой сервера.
