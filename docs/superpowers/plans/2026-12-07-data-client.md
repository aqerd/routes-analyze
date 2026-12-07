# Клиент данных Екатеринбурга — Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [x]`) syntax for tracking.

**Goal:** CLI для получения и просмотра данных городского транспорта с проверяемыми офлайн-снимками.

**Architecture:** Неизменяемые модели, HTTPX-адаптер, атомарное файловое хранилище и Typer CLI. Один пакет; сетевой доступ только по явной команде сбора.

**Tech Stack:** Python 3.12, uv, HTTPX, Typer, pytest, Ruff, Docker Compose.

**Spec:** ../specs/2026-12-07-ekaterinburg-data-client-design.md (согласована пользователем 7 декабря 2026 года).

## Global Constraints

- Регион 66002; `Asia/Yekaterinburg`; сетевые временные отметки — aware UTC.
- Прогнозы сохраняют время получения; старые снимки не становятся live-данными.
- Номер маршрута строковый; направление определяется вариантом и последовательностью остановок.
- Python 3.12; uv.lock; Ruff, pytest; Docker Compose.
- TLS проверяется; t и wuid не сохраняются в снимках и ошибках.
- Нет фонового polling, автоматических повторов, скрытого обращения в сеть и NetworkX до следующего этапа.

## Review Focus

1. Повреждённый manifest, path traversal и неполный набор — отказ чтения, без сети (Task 3).
2. HTTP 200 с r=fail и ошибка JSON — понятная ошибка провайдера/схемы без токена (Task 2).
3. Данные прогноза из прошлого — историческое время, а не новый отсчёт ожидания (Tasks 1, 4).
4. Неизвестный тип транспорта, повтор остановки в варианте, ведущий ноль — сохранение семантики (Tasks 1, 2).
5. Ошибка live-сбора не меняет latest; станция вне маршрута не запускает расписание (Tasks 3, 4).

## Task 1: Окружение и модели

**Files:** pyproject.toml, .python-version, .gitignore, src/routes_analyze/{__init__,models,errors}.py, tests/test_models.py.

**Interfaces:** Stop, RouteSummary, RouteStop, RouteVariant, RouteDetails, StopArrival, VehicleArrival, ScheduledStopTime, ScheduleBatch, TripAssignment, VehicleAssignment, Fetched[T]. Fetched хранит raw envelope и безопасные параметры; arrival_at у Fetched-прогноза рассчитывается отдельно от текущих часов.

- [x] Написать тесты: Stop отвергает bool ID и NaN/вне диапазона; номер `043` сохраняется; повтор Stop в RouteStop допустим; прогноз +172 секунды от 07:00 UTC даёт 07:02:52 UTC; service time 25:10:00 даёт 90600 секунд; неверное время отвергается.
- [x] `uv run --no-editable pytest tests/test_models.py` → RED из-за отсутствующих моделей.
- [x] Реализовать dataclass-модели, ошибки и функции `parse_service_time(value: str) -> int`, `estimate_arrival(received_at: datetime, seconds: int) -> datetime`.
- [x] Та же команда → PASS; сохранить локальный коммит.

## Task 2: Протокол API и декодирование

**Files:** src/routes_analyze/providers/{__init__,ekaterinburg,decoding}.py, settings.py, tests/{conftest,test_ekaterinburg}.py.

**Consumes:** модели Task 1, успешные JSON из аудита.
**Produces:** EkaterinburgClient(http: httpx.Client, token: str, clock=UTC clock) и семь методов get_stops/get_routes/get_route/get_stop_arrivals/get_vehicle_arrivals/get_schedule/get_vehicle_assignment, возвращающих Fetched.

- [x] Написать тесты MockTransport: реальные ответы → 1596 остановок/102 маршрута/16 вариантов трамвая/54 расписания; идентификаторы и повторы сохраняются; запрос содержит reg=66002, ct=26 и нужные параметры; неизвестный тип → unknown; r=fail, HTTP 429 с Retry-After, timeout, malformed JSON, неправильный обязательный ID → типизированные ошибки без t.
- [x] `uv run --no-editable pytest tests/test_ekaterinburg.py` → RED.
- [x] Реализовать строгие декодеры, безопасные ошибки и синхронный адаптер. get_schedule использует YYYY-MM-DD и кириллические типы. Нет повторов. Проверить TLS обычным HTTPX; при необходимости выбрать корректное хранилище CA.
- [x] `uv run --no-editable pytest` → PASS; локальный коммит.

## Task 3: Снимки и упакованная демонстрация

**Files:** snapshots.py, demo_data/*.json, tests/test_snapshots.py.

**Consumes:** Fetched и его raw envelope.
**Produces:** SnapshotStore(root: Path).publish(records: Sequence[Fetched], coverage: dict) -> Path; load() -> Snapshot; Snapshot.fetch(command, params) -> Fetched[raw data]; import_demo(store) -> Path. Декодирование прочитанного raw выполняют те же декодеры Task 2 без HTTP.

- [x] Написать тесты: сохранение/чтение исходных времён и SHA-256; испорченный файл/версия/путь за корень отвергаются; сбой публикации сохраняет latest; повторный импорт создаёт другой набор; загрузка демонстрации из ресурсов пакета.
- [x] `uv run --no-editable pytest tests/test_snapshots.py` → RED.
- [x] Реализовать manifest schema_version=1, проверку региона и относительных путей, атомарное завершение каталога и указателя latest; сформировать demo из успешных ответов и времён аудита, отмеченных file_saved_approx.
- [x] `uv run --no-editable pytest` → PASS; локальный коммит.

## Task 4: Сбор и консольные команды

**Files:** collection.py, cli.py, __main__.py, tests/test_cli.py.

**Consumes:** адаптер, декодеры и SnapshotStore.
**Produces:** collect(client, store, route_id: int, stop_id: int, service_date: date, pause: Callable) -> Path; CLI data import-demo/inspect/sync, stops search, routes list/show, arrivals. --data-dir — глобальная опция. Коды 0/1/2 по спецификации.

- [x] Написать тесты CliRunner: офлайн-импорт/поиск четырёх Площадей/список/все варианты; отсутствующее покрытие без HTTP; исторический прогноз с сохранённой датой; пустой прогноз код 0; неверные параметры код 2; сбой API код 1 и без traceback/токена. Тесты сбора: несовместимая остановка не вызывает расписание; отказ одного ответа не публикует latest.
- [x] `uv run --no-editable pytest tests/test_cli.py` → RED.
- [x] Реализовать команды, фильтры, вывод времён Екатеринбурга и явный последовательный сбор с паузой 1 секунду. Значение t только из окружения для sync.
- [x] `uv run --no-editable pytest` → PASS; локальный коммит.

## Task 5: Docker, документация и выпуск первого этапа

**Files:** Dockerfile, compose.yaml, .env.example, .dockerignore, README.md, docs/verification.md.

- [x] Добавить конфигурацию образа Python 3.12 с uv, CA/tzdata, lock frozen и ресурсами demo; Compose app с /app/data.
- [x] Запустить `uv run --no-editable ruff check .`, `uv run --no-editable ruff format --check .`, `uv run --no-editable pytest` → PASS.
- [x] Собрать wheel и проверить импорт demo установленным пакетом вне исходного каталога.
- [x] `docker compose config`, сборка образа, import-demo, поиск остановок, просмотр №84 и arrivals → успешный запуск. Если инфраструктура недоступна, сохранить точную причину, продолжить остальные проверки.
- [x] Минимальный live-smoke (каталоги/выбранный маршрут/прогноз/расписание) с валидным TLS; сохранить результаты, не рабочее t.
- [x] Независимое ревью всего кода; исправления важных замечаний с регрессионными тестами; повторить затронутые проверки.
- [x] Синхронизировать код в /Users/ruslan/Documents/Code/routes_analyze без удаления имеющихся docs; сохранить план и отчёт в outputs.

## Execution rulings

Пользователь уже согласовал спецификацию и поручил продолжать реализацию; повторное подтверждение того же объёма не требуется. Исполнение — inline, один независимый обзор в конце.

Исходная папка не является git-репозиторием и содержит только ранее созданные docs. Для соблюдения sandbox разработка и локальные коммиты ведутся в work/routes_analyze, затем результат копируется в указанную папку. Git worktree неприменим к пустому неинициализированному проекту. Это не меняет назначение проекта.
