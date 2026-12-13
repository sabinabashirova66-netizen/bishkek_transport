# Диспетчерская · Ак-Жар

Прототип по [ТЗ](TZ_AkZhar_TOPIS_Prototype_Codex.md). FastAPI реализует каталог сценариев, симуляцию, решения диспетчера и сравнение прогонов по [OpenAPI](contracts/openapi.yaml). Русский интерфейс React использует локальную векторную карту MapLibre. В рабочей сборке симуляция и карта используют один учебный коридор OpenStreetMap.

## Проверка интеграции A7

Для проверки из ветки `a/a7` запустите Docker Compose по инструкции ниже. Запрос `GET http://localhost:8000/api/v1/scenarios` возвращает каталог сценариев. Для воспроизведения используйте seed 42.

| Сценарий | ID |
| --- | --- |
| Сбой интервала | `a7-headway` |
| Перегруз | `a7-overload` |
| Перегруз без резерва | `a7-overload-no-reserve` |
| Отказ датчиков | `a7-sensor-failure` |

Для двух последних вариантов достаточно выбрать соответствующий ID. После сборки интерфейса и установки Playwright и Chromium можно выполнить `python -m scripts.a7_smoke --browser` в окружении backend. Команда поднимает временный API на SQLite и проверяет оба основных сценария.

Результаты приведены в [A7](docs/A7_REPORT.md) и [B7](docs/B7_REPORT.md).

## Версии

Python 3.12, Node 20, PostgreSQL 16, Docker Compose v2+. Точные версии Python-зависимостей закреплены в `apps/api/requirements*.txt`, npm — в `apps/web/package-lock.json`.

## Docker

```powershell
Copy-Item .env.example .env
docker compose up --build --wait
```

Открыть http://localhost:5173 и http://localhost:8000/docs. API при старте выполняет Alembic и идемпотентный seed. Проверка: `curl http://localhost:8000/api/v1/health`. Остановка: `docker compose down`. Том БД сохраняется.

## Локально

```powershell
py -3.12 -m venv .venv
.\.venv\Scripts\python -m pip install -r apps/api/requirements-dev.txt
$env:PYTHONPATH = (Get-Location).Path
.\.venv\Scripts\python -m alembic -c db/alembic.ini upgrade head
.\.venv\Scripts\python -m apps.api.integration_seed
.\.venv\Scripts\python -m uvicorn apps.api.main:app --reload
```

Локально API использует SQLite-файл `akzhar.db`, если `DATABASE_URL` не задан. Во втором терминале:

```powershell
cd apps/web
npm ci
npm run dev
```

Локальный запуск и Compose используют реальный API. Контрактный fixture доступен в режиме разработки при явной установке `VITE_DATA_SOURCE=fixture`. Карта использует локальные векторные файлы и не обращается к растровым OSM-тайлам.

## Проверки

Из корня репозитория с активным `PYTHONPATH`:

```powershell
.\.venv\Scripts\python -m contracts.build_openapi --check
.\.venv\Scripts\python -m pytest tests/backend
.\.venv\Scripts\python -m ruff check apps/api contracts tests/backend db
.\.venv\Scripts\python -m mypy -p apps.api --ignore-missing-imports
cd apps/web
npm run check
```

Проверка `smoke:map` отдельно валидирует GeoJSON, стабильные ID, порядок остановок, дорожную непрерывность и направление `oneway`.

При согласованном изменении DTO обновить контракт `python -m contracts.build_openapi`, затем проверить diff и согласовать его с Б. Примеры в `contracts/examples/` содержат синтетические значения для проверки формата API.

## Сквозная проверка и A6

Из корня проекта запустите:

~~~powershell
.\.venv\Scripts\python -m scripts.a7_smoke
~~~

Команда создаёт временную SQLite, применяет миграции, дважды загружает сеть, запускает API и проводит обе проверки с seed 42. Она сравнивает по три политики в каждом сценарии, подтверждает исполнение HOLD и выпуска резерва и перечитывает сохранённые результаты после перезапуска API. Для запущенного Compose используйте эту же команду с `--base-url http://127.0.0.1:8000`. В этом режиме миграции и seed выполняет контейнер API, а проверка добавляет собственные прогоны в запущенную базу.

Для воспроизведения исторического A6 с трёхостановочной сетью из корня проекта:

~~~powershell
$env:DATABASE_URL = "sqlite:///./a6-$([guid]::NewGuid()).db"
.\.venv\Scripts\python -m alembic -c db/alembic.ini upgrade head
.\.venv\Scripts\python -m apps.api.experiment --seed 42 --output a6-results.json
Remove-Item Env:DATABASE_URL
~~~

Сверьте хеши manifest, команды и метрики с [A6_RESULTS.json](docs/A6_RESULTS.json). UUID прогонов и сравнений создаются заново. Подробности и расшифровка метрик находятся в [отчёте A6](docs/A6_REPORT.md).

## Диспетчерская и учебные сценарии

Создайте прогон с seed 42. Скорость применяется, пока открыта вкладка управления этим прогоном. Пауза останавливает автоматический ход, а кнопка «Шаг +60 с» продвигает время на минуту. Во вкладке «Анализ» карта и графики получают один снимок API. Диспетчер принимает или отклоняет предложение в панели и проверяет результат в журнале. После завершения трёх политик с одинаковым сценарием и seed откройте «Сравнение» и скачайте JSON с ответом сервера.

| Сценарий | ID | Что проверить |
| --- | --- | --- |
| Сбой интервалов | `a7-headway` | Короткий интервал и предложение HOLD при наличии места |
| Перегруз | `a7-overload` | Повторное заполнение, ограниченная посадка и выпуск резерва |
| Перегруз без резерва | `a7-overload-no-reserve` | Причина недоступности выпуска |
| Отказ счётчиков | `a7-sensor-failure` | GPS продолжает поступать, посадки, высадки и загрузка отсутствуют |

Учебный коридор использует 15 остановок и геометрию улиц OpenStreetMap, полученную через Overpass 5 декабря 2026 года. Атрибуция OpenStreetMap и лицензия ODbL 1.0 указаны в [источниках карты](data/SOURCES.md). Официальный маршрут № 31 и допустимые развороты не подтверждены. Удержание разрешено только в модели на остановке «Улица 3-я».

На учебном коридоре заданы 35 мест, оборот 48 минут, 12 машин на линии и одна резервная по умолчанию. Спрос, время движения и отказ счётчиков заданы сценарно. Модель использует один пассажирский ход и упрощённый возврат, а оперативный интерфейс показывает только доступные наблюдения. Сравнение в интерфейсе использует список прогонов, сохранённый этим браузером. Историческая сеть A6 используется отдельно для воспроизводимости эксперимента.

## Браузерная проверка B7

Соберите frontend и установите Playwright в рабочую копию из корня репозитория. API должен быть запущен по инструкции выше.

~~~powershell
npm --prefix apps/web run build
npm --prefix apps/web install --no-save --package-lock=false playwright
Set-Location apps/web
npx playwright install chromium
Set-Location ../..
$env:B5_API_URL = 'http://127.0.0.1:8000'
foreach ($scenario in 'a7-headway', 'a7-overload') {
    $env:B5_SCENARIO_ID = $scenario
    node tests/frontend/b5-run.e2e.mjs
    if ($LASTEXITCODE) { break }
}
~~~

Тест использует открытый API и временный frontend-прокси. Он блокирует внешние запросы, проверяет ширины 390 и 1366 px и управляемый обрыв SSE. Критерии вне автоматизации перечислены в [отчёте B7](docs/B7_REPORT.md).

## Совместная работа

См. [порядок работы](docs/WORKFLOW.md) и [отчёт S0](docs/S0_REPORT.md). Разработчик Б получает доступ к общему репозиторию, клонирует ветку `main` и начинает B1 в отдельной ветке.

```powershell
git clone --branch main https://github.com/sabinabashirova66-netizen/bishkek_transport.git
cd bishkek_transport
git switch -c b/b1
```
