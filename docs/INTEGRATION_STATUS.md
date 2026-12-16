# Интеграция A8–A11 · 16 декабря 2026

Ветка `integration/a8-a11`. База `origin/main` — `35a6253fd80edf0cdd8950f8c31aee5a2e2035a5`. В неё через PR №3 вошли A7 и правки B7, включая заголовки скачивания JSON в OpenAPI. Дерево актуального main совпало с общей базой `98fdae7`. Последняя передача A11 — `bf75c244cc856a4bdd1fea98895d9bfcfd274abc`, [docs/A11_REPORT.md](A11_REPORT.md). SHA коммита, содержащего эту передачу, выводит `git log -1 --format=%H integration/a8-a11 -- docs/INTEGRATION_STATUS.md`.

После `git fetch origin '+refs/heads/*:refs/remotes/origin/*'` применён один `git merge --squash origin/a/a11` поверх актуального main. Восемь коммитов стека включают A8 (источники и качество наблюдений, метаданные ручных прогонов), A9 (автоматические тройки и восстановление), A10 (каталог, экспорт и ограничения резерва) и A11 (проверки и передача). ТЗ сверено по файлу `TZ_AkZhar_v2_A_B.md` из [PR №4](https://github.com/sabinabashirova66-netizen/bishkek_transport/pull/4), коммит `86abad0`. Исходная рабочая копия с двумя пользовательскими изменениями оставлена на своей ветке.

## Запуск

Из корня интеграционной рабочей копии, со свободными портами 8000 и 5173. Для нового чистого тома указывайте ранее не использованное имя проекта.

```sh
docker compose -p akzhar-integration-a8-a11 up --build --wait
docker compose -p akzhar-integration-a8-a11 exec -T api alembic -c db/alembic.ini current
curl -fsS http://127.0.0.1:5173/api/v1/health
```

Интерфейс открывается на `http://127.0.0.1:5173/`. При проверке Compose создал том `akzhar-integration-a8-a11_postgres_data` с PostgreSQL 16.8. Alembic показал `0005 (head)`, health через Vite вернул `{"status":"ok","database":"ok"}`. Для остановки с сохранением данных используйте `docker compose -p akzhar-integration-a8-a11 stop`.

## Выполненные проверки

```sh
python3 -m venv /tmp/akzhar-integration-a8-a11-venv
. /tmp/akzhar-integration-a8-a11-venv/bin/activate
pip install -r apps/api/requirements-dev.txt
python -m contracts.build_openapi --check
python -m pytest tests/backend
python -m ruff check apps/api contracts tests/backend db
python -m mypy -p apps.api --ignore-missing-imports
npm --prefix apps/web ci
npm --prefix apps/web run check
python3 -B -m scripts.a7_smoke --base-url http://127.0.0.1:5173
```

- OpenAPI совпал с генератором. Поля `paths` и `components` в фактическом ответе `GET http://127.0.0.1:8000/openapi.json` совпали с YAML. Через веб-прокси `GET /api/v1/network` вернул 15 остановок, а `GET /api/v1/scenarios` — четыре сценария (интервал, перегруз, перегруз без резерва, отказ датчиков).
- Backend прошёл 73 теста, Ruff и mypy. Starlette выдал предупреждение об устаревшем псевдониме AnyIO.
- Frontend прошёл все этапы `npm run check`, включая сборку Vite. Vite предупредил о размере чанка, `npm ci` сообщил об 11 уязвимостях в дереве зависимостей. Требуется отдельный разбор зависимостей.
- Ручной smoke через прокси подтвердил геометрию, страничный журнал, восстановление SSE по курсору, JSON-выгрузку, HOLD для `a7-headway`, выпуск резерва для `a7-overload`, конфликт за один резерв (201 и 409) и сравнение шести сохранённых завершённых прогонов. Прогон HOLD — `a49ce81c-f882-4bc8-b65a-4df637fa989f`, резерв — `d359425b-9490-42e0-9c8e-d1e04e083e51`.

## Проверка в Chromium

На странице Compose, при блокировке внешних запросов Playwright, проверены карта, атрибуция OpenStreetMap и четыре сценария на 390 и 1366 px. Для сквозной проверки собранный frontend обслуживает прокси теста, который обращается к API через Compose.

```sh
npm --prefix apps/web install --no-save --package-lock=false playwright
B5_API_URL=http://127.0.0.1:5173 B5_CHROMIUM=/usr/bin/chromium B5_SCENARIO_ID=a7-headway node tests/frontend/b5-run.e2e.mjs
B5_API_URL=http://127.0.0.1:5173 B5_CHROMIUM=/usr/bin/chromium B5_SCENARIO_ID=a7-overload node tests/frontend/b5-run.e2e.mjs
```

Оба браузерных сценария прошли. Проверены движение, посадка и высадка, выполнение решения, скорость, переход на опрос и восстановление SSE, сравнение и скачивание JSON.

## Восстановление PostgreSQL

Перед повторением выберите новые имена файлов в `/tmp`: скрипты создают их эксклюзивно.

```sh
python3 -B -m scripts.a8_smoke save-a8 /tmp/akzhar-integration-a8-before.json
python3 -B -m scripts.a9_smoke --release --save /tmp/akzhar-integration-a11-before.json
```

Запись A8 прошла для четырёх вариантов наблюдений. A11 завершил шесть автоматических групп (18 прогонов) для `a7-headway` и `a7-overload` с дверными счётчиками и полным карточным учётом. Повторные карточные группы дали одинаковые команды и метрики. HEADWAY выполнил HOLD, CAPACITY_AWARE выпустил резерв.

```sh
docker compose -p akzhar-integration-a8-a11 stop api db
docker compose -p akzhar-integration-a8-a11 up --no-build --wait db api
curl -fsS http://127.0.0.1:5173/api/v1/health
python3 -B -m scripts.a8_smoke check-a8 /tmp/akzhar-integration-a8-before.json
python3 -B -m scripts.a9_smoke --verify /tmp/akzhar-integration-a11-before.json
```

После запуска на том же томе health снова вернул `ok`. Совпали четыре снимка и полные журналы A8, а также каталог, метрики и экспорт всех шести групп A11. Для ручного прогона HOLD до и после остановки сверены JSON `GET /api/v1/runs/{id}/snapshot`, `/metrics` и все страницы `/events` через веб-прокси. Снимок, метрики и все 1519 событий совпали.

## Открытые задачи

Интерфейс A7 подключён к интегрированному API. Настройки источников и качества наблюдений, запуск автоматической тройки и серверный каталог сохранённых прогонов доступны через API и ещё требуют подключения в интерфейсе. Полная приёмка ТЗ v2 остаётся открытой.

Первый шаг следующей сессии — подключить параметры сценария и показ качества наблюдений к живым DTO A8, затем проверить полный и частичный карточный учёт и отказ датчиков из браузера.
