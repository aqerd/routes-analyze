.DEFAULT_GOAL := help

UV ?= uv
DOCKER_COMPOSE ?= docker compose
ENV_FILE ?= .env
ARGS ?=
RUN = $(UV) run --env-file "$(ENV_FILE)" --no-editable
CLI = $(RUN) routes-analyze
COMPOSE = $(DOCKER_COMPOSE) --env-file "$(ENV_FILE)"

.PHONY: help env install run demo inspect sync stops routes route arrivals lint format \
        format-check test check build docker-build docker-config docker-help \
        docker-run docker-demo docker-inspect docker-sync docker-stops docker-routes docker-route docker-arrivals \
        graph plan sync-predictions docker-graph docker-plan docker-sync-predictions \
        experiments docker-experiments

help:
	@printf '%s\n' \
	  'env / install       — создать отсутствующий .env / установить зависимости uv' \
	  'run                 — CLI; по умолчанию --help, иначе ARGS с полной командой' \
	  'demo / inspect      — импорт демонстрации / проверка снимка' \
	  'sync                — явный live-сбор (ROUTE_ID/STATION_ID/SERVICE_DATE из .env)' \
	  'stops / routes      — поиск остановок / каталог маршрутов' \
	  'route / arrivals    — варианты маршрута / прогноз остановки' \
	  'graph / plan        — статистика графа / поиск поездки; историческое время через ARGS=--at...' \
	  'sync-predictions    — явный сбор прогнозов машин выбранных маршрутов и остановок' \
	  'experiments         — воспроизводимые офлайн-сравнения режимов; JSON и таблицы' \
	  'lint / format       — Ruff check / исправление форматирования' \
	  'format-check / test — проверка форматирования / pytest' \
	  'check / build       — все проверки / wheel' \
	  'docker-build / docker-config — сборка образа / проверка Compose' \
	  'docker-help / docker-run / docker-demo / docker-inspect / docker-sync' \
	  'docker-stops / docker-routes / docker-route / docker-arrivals' \
	  'docker-graph / docker-plan / docker-sync-predictions' \
	  'docker-experiments  — те же эксперименты в контейнере' \
	  'ARGS передаёт явные аргументы, ENV_FILE выбирает dotenv-файл.' \
	  'Примеры: make stops ARGS='\''"Драмтеатр"'\''; make sync ARGS='\''--route 2161 --station 513'\'''

env:
	@if [ ! -e "$(ENV_FILE)" ]; then umask 077; cp .env.example "$(ENV_FILE)"; fi

install: | env
	$(UV) sync --frozen --no-editable

run: ARGS = --help
run: | env
	$(CLI) $(ARGS)

demo: | env
	$(CLI) data import-demo $(ARGS)

inspect: | env
	$(CLI) data inspect $(ARGS)

sync: | env
	$(CLI) data sync $(ARGS)

stops: | env
	$(CLI) stops search $(ARGS)

routes: | env
	$(CLI) routes list $(ARGS)

route: | env
	$(CLI) routes show $(ARGS)

arrivals: | env
	$(CLI) arrivals $(ARGS)

graph: | env
	$(CLI) graph stats $(ARGS)

plan: | env
	$(CLI) plan $(ARGS)

sync-predictions: | env
	$(CLI) data sync-predictions $(ARGS)

experiments: | env
	$(RUN) python experiments/run.py $(ARGS)

lint: | env
	$(RUN) ruff check .

format: | env
	$(RUN) ruff format .

format-check: | env
	$(RUN) ruff format --check .

test: | env
	$(RUN) pytest $(ARGS)

check: lint format-check test

build: | env
	$(UV) build --wheel $(ARGS)

docker-build: | env
	$(COMPOSE) build $(ARGS)

docker-config: | env
	$(COMPOSE) config --quiet

docker-help: | env
	$(COMPOSE) run --rm app --help

docker-run: ARGS = --help
docker-run: | env
	$(COMPOSE) run --rm app $(ARGS)

docker-demo: | env
	$(COMPOSE) run --rm app data import-demo $(ARGS)

docker-inspect: | env
	$(COMPOSE) run --rm app data inspect $(ARGS)

docker-sync: | env
	$(COMPOSE) run --rm app data sync $(ARGS)

docker-stops: | env
	$(COMPOSE) run --rm app stops search $(ARGS)

docker-routes: | env
	$(COMPOSE) run --rm app routes list $(ARGS)

docker-route: | env
	$(COMPOSE) run --rm app routes show $(ARGS)

docker-arrivals: | env
	$(COMPOSE) run --rm app arrivals $(ARGS)

docker-graph: | env
	$(COMPOSE) run --rm app graph stats $(ARGS)

docker-plan: | env
	$(COMPOSE) run --rm app plan $(ARGS)

docker-sync-predictions: | env
	$(COMPOSE) run --rm app data sync-predictions $(ARGS)

docker-experiments: | env
	$(COMPOSE) run --rm experiments $(ARGS)
