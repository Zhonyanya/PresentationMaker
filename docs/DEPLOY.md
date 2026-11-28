# Запуск готового релиза PresentationMaker

Нужны Docker Engine или Docker Desktop и Docker Compose v2.24.4 или новее. Образы GitHub Actions собираются для Linux amd64.

## Подготовить релиз

В GitHub Actions откройте workflow **Checks**, выберите ветку **deploy** и запустите с флагом **Publish tested images from the deploy branch**. Публикация начнётся после тестов фронтенда, бэкенда и браузерного сценария на собранной паре образов. Из успешного запуска скачайте артефакт `presentationmaker-<SHA>`. В `release.env` он содержит Git SHA и ссылки на оба образа по digest.

Для закрытых пакетов нужен доступ к обоим пакетам GHCR. Войдите через `docker login ghcr.io` с учётной записью, которой доступно чтение пакетов. Для работы CI репозиторий должен иметь право публиковать эти пакеты.

## Запустить без сборки

Распакуйте комплект в пустую папку. Выполните из неё:

```sh
docker compose --env-file release.env -f compose.yaml -f compose.release.yaml pull
docker compose --env-file release.env -f compose.yaml -f compose.release.yaml up --no-build -d --wait --wait-timeout 180
```

Откройте http://localhost:8080. Маркер готовности API доступен по адресу http://localhost:8080/api/v1/health/ready. Базовый комплект запускает локальную fixture.

Для реальной генерации создайте `backend/.env` с `GIGACHAT_CREDENTIALS`, `GIGACHAT_SCOPE` и `GIGACHAT_MODEL` и добавьте override:

```sh
docker compose --env-file release.env -f compose.yaml -f compose.release.yaml -f compose.gigachat.yaml up --no-build -d --wait --wait-timeout 180
```

Проверьте через сайт генерацию и скачивание PPTX. При сбое найдите ID задания в журнале worker. Успешный readiness проверяет инфраструктуру и импорт адаптера. Доступность модели проверяется отдельной генерацией.

### Проверка через браузер

Из checkout этой версии в папке `backend` установите браузер командой
`uv run --locked --with playwright python -m playwright install chromium`.
Передайте скрипту адрес стенда через `PM_BROWSER_URL`, путь к открытому докладу
в UTF-8 через `PM_BROWSER_REPORT` и короткую фразу, которую ожидаете увидеть
на слайдах, через `PM_BROWSER_EXPECTED_TEXT`. Если регистрация закрыта,
задайте `PM_BROWSER_LOGIN` и `PM_BROWSER_PASSWORD` тестового аккаунта.

```sh
uv run --locked --with playwright python tests/browser_smoke.py
```

При заданном докладе скрипт создаёт одно задание, скачивает PPTX, проверяет
текст слайдов и выводит ID задания. При сбое выводит ID и последнее
известное состояние. Время ожидания можно задать через
`PM_BROWSER_TIMEOUT_MS`. По умолчанию это 180 секунд.

## Обновление

Сохраните комплект текущей версии. Замените файлы на комплект нового релиза в той же папке и повторите команды pull и up. Compose по умолчанию определяет имя проекта по папке. Сохраните это имя, чтобы обновление использовало прежние тома. Для возврата установите предыдущий комплект после проверки совместимости со схемой БД. Перед обновлением с миграциями сделайте и проверьте резервную копию PostgreSQL.

## Что нужно для общего стенда

Комплект по умолчанию привязан к 127.0.0.1. Для общего стенда нужны хост, доступ к GHCR, домен или внутренний адрес, HTTPS-прокси и правила доступа команды. Текущая production-конфигурация требует PostgreSQL с TLS verify-full и Redis с аутентификацией и TLS при сетевых подключениях. Подготовьте их адреса и секреты отдельно. Реальный адаптер в этом комплекте использует ключ, настроенный администратором на worker. Привязка личных ключей к аккаунтам требует отдельного изменения приложения.
