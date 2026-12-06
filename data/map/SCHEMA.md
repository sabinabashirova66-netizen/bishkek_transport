# GeoJSON-схема B2 и контрольная точка с разработчиком А

Схема согласована с `contracts/openapi.yaml` без изменения замороженного контракта. Готовая форма импорта — `network.json`.

- CRS: WGS 84 (`EPSG:4326`), координаты `[longitude, latitude]`.
- `stops.geojson`: `Point`; обязательные свойства `id`, `name`, `sequence`, `provenance`, `route31_status`, `coordinate_source`. Значение `provenance` остаётся `scenario`, пока официальный источник не подтвердит обслуживание точки маршрутом № 31.
- `route.geojson`: один `LineString`; ID `route-31-study-akzhar-ibraimova-outbound`, direction ID `direction-akzhar-to-ibraimova`, `official_geometry_confirmed=false`.
- `streets.geojson`: `LineString`; свойства `osm_id`, `name`, `highway`, `oneway`, `source`.
- ID остановок из `data/SOURCES.md` считаются стабильными. Их нельзя перенумеровывать по позиции: порядок задаётся отдельным полем `sequence` и массивом `Route.stop_sequence`.
- `network.json` соответствует DTO `Network`: `Stop.position`, `Route.geometry`, `RouteStop`, `road_segments`, `approved_turnbacks`, `attribution`.

Для импорта А должен сохранять строковые ID без добавления `provisional`. Обновление координаты или названия не меняет ID. Новая официальная схема может изменить `provenance` и геометрию отдельным проверяемым изменением.
