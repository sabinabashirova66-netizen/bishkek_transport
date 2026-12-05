# Отчёт S0 · 05.12.2026

## Готово

- Русский стартовый экран React/TypeScript/Vite и FastAPI с проверкой соединения с БД на `GET /api/v1/health`. Остальные маршруты S0 возвращают договорённый ответ 501.
- Замороженный `contracts/openapi.yaml` фиксирует DTO, состояния прогонов, ошибки, правила качества данных и SSE. Три синтетических JSON-примера лежат в `contracts/examples/`.
- Docker Compose, локальный запуск из README, миграция `0001` и идемпотентный seed учебного сценария. Каталог будущих источников геоданных находится в `data/SOURCES.md`.
- Общая база находится в ветке `main`. Начальный коммит — `99942bd`. Проверка mypy в CI запускается по имени пакета `apps.api`.

## Проверки

- `python -m pytest tests/backend -q` — 3 теста прошли. Было одно предупреждение Starlette о псевдониме AnyIO.
- `python -m contracts.build_openapi --check`, `python -m ruff check apps/api contracts tests/backend db` и `python -m mypy -p apps.api --ignore-missing-imports` — успешно.
- В чистой копии `apps/web` прошли `npm ci --prefer-offline --no-audit` и `npm run check`: ESLint, TypeScript и production-сборка Vite.
- На PostgreSQL 16.16 прошли миграция чистой БД, два запуска seed, запрос health и проверка ответа 501. Комплексный запуск через Compose не проверен в этой среде, где отсутствует Docker CLI.
- Симулятор, картография и рабочие операции диспетчера относятся к следующим сессиям.

## Передача разработчику Б

После получения доступа к общему репозиторию разработчик Б клонирует `main` в отдельную папку, читает ТЗ и контракт и открывает свою ветку для B1.

```powershell
git clone --branch main https://github.com/sabinabashirova66-netizen/bishkek_transport.git
cd bishkek_transport
git switch -c b/b1
```

Готовый промт A1 расположен в разделе 10 ТЗ, промт B1 — в разделе 11.
