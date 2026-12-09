"""Консольный просмотр и поиск; только явные команды data sync* обращаются в сеть."""

from datetime import UTC, date, datetime
from functools import wraps
from pathlib import Path
from typing import Annotated
from zoneinfo import ZoneInfo

import networkx as nx
import typer

from routes_analyze import settings
from routes_analyze.collection import collect, collect_predictions
from routes_analyze.errors import ApplicationError, ConfigurationError, MissingDataError
from routes_analyze.models import TransportMode, estimate_arrival
from routes_analyze.providers.decoding import decode_fetched
from routes_analyze.providers.ekaterinburg import EkaterinburgClient
from routes_analyze.routing.models import SearchMode
from routes_analyze.routing.normalization import normalize_trips, route_details
from routes_analyze.routing.presentation import journey_lines
from routes_analyze.routing.search import find_journey
from routes_analyze.routing.topology import build_topology
from routes_analyze.snapshots import SnapshotStore, import_demo

CITY_TIME = ZoneInfo("Asia/Yekaterinburg")
app = typer.Typer(no_args_is_help=True, pretty_exceptions_enable=False)
data_app = typer.Typer(no_args_is_help=True)
stops_app = typer.Typer(no_args_is_help=True)
routes_app = typer.Typer(no_args_is_help=True)
graph_app = typer.Typer(no_args_is_help=True)
app.add_typer(data_app, name="data", help="Импорт, проверка и явное обновление снимков")
app.add_typer(stops_app, name="stops", help="Остановки по данным снимка")
app.add_typer(routes_app, name="routes", help="Маршруты и варианты движения")
app.add_typer(graph_app, name="graph", help="Анализ загруженной топологии сети")


def user_errors(function):
    @wraps(function)
    def wrapped(*args, **kwargs):
        try:
            return function(*args, **kwargs)
        except ConfigurationError as exc:
            typer.echo(f"Ошибка: {exc}", err=True)
            raise typer.Exit(2) from None
        except ApplicationError as exc:
            typer.echo(f"Ошибка: {exc}", err=True)
            raise typer.Exit(1) from None
        except OSError:
            typer.echo("Ошибка: не удалось прочитать или записать файлы данных", err=True)
            raise typer.Exit(1) from None

    return wrapped


@app.callback()
def main(
    ctx: typer.Context,
    data_dir: Annotated[
        Path, typer.Option(envvar="DATA_DIR", help="Каталог снимков данных")
    ] = Path("data"),
) -> None:
    """Общественный транспорт Екатеринбурга: каталоги, расписания и прогнозы."""
    ctx.obj = SnapshotStore(data_dir)


def read(ctx: typer.Context, command: str, params: dict):
    return decode_fetched(ctx.obj.load().fetch(command, params))


@data_app.command("import-demo")
@user_errors
def demo(ctx: typer.Context) -> None:
    """Импортировать упакованные данные 7 декабря 2026 года без сети."""
    path = import_demo(ctx.obj)
    typer.echo(f"Демонстрационный снимок сохранён: {path}")


@data_app.command("inspect")
@user_errors
def inspect_data(ctx: typer.Context) -> None:
    """Проверить целостность и показать покрытие текущего снимка."""
    snapshot = ctx.obj.load()
    typer.echo(f"Снимок: {snapshot.path.name}")
    typer.echo(f"Регион: Екатеринбург ({snapshot.manifest['region_id']})")
    typer.echo(f"Проверено ответов: {len(snapshot.records)}")
    coverage = snapshot.manifest["coverage"]
    typer.echo(f"Подробности маршрутов: {coverage.get('route_detail_ids', [])}")
    typer.echo(f"Прогнозы остановок: {coverage.get('station_ids', [])}")
    typer.echo(f"Дни расписания: {coverage.get('service_dates', [])}")
    for record in snapshot.records:
        typer.echo(f"  {record.command}: {record.received_at.astimezone(CITY_TIME).isoformat()}")


@data_app.command("sync")
@user_errors
def sync_data(
    ctx: typer.Context,
    route: Annotated[int, typer.Option(min=1, envvar="ROUTE_ID", help="ID маршрута, не его номер")],
    station: Annotated[int, typer.Option(min=1, envvar="STATION_ID", help="ID остановки")],
    service_date: Annotated[
        str | None, typer.Option("--date", envvar="SERVICE_DATE", help="День расписания YYYY-MM-DD")
    ] = None,
) -> None:
    """Явно получить выбранный набор данных с городского портала."""
    try:
        if service_date is None:
            day = datetime.now(CITY_TIME).date()
        else:
            day = date.fromisoformat(service_date)
            if day.isoformat() != service_date:
                raise ValueError("noncanonical date")
    except ValueError:
        raise ConfigurationError("Дата расписания должна иметь формат YYYY-MM-DD") from None
    configuration = settings.Settings.from_env()
    with settings.create_http_client(configuration) as http:
        client = EkaterinburgClient(
            http, configuration.client_token, endpoint=configuration.api_url
        )
        path = collect(
            client,
            ctx.obj,
            route,
            station,
            day,
            interval_seconds=configuration.request_interval_seconds,
        )
    typer.echo(f"Новый снимок сохранён: {path}")
    typer.echo(f"День расписания: {day}; прогнозы — на момент сетевых запросов.")


@stops_app.command("search")
@user_errors
def search_stops(
    ctx: typer.Context, query: Annotated[str, typer.Argument(envvar="STOP_QUERY")]
) -> None:
    """Найти все совпадения названия; ID различают посадочные площадки."""
    stops = read(ctx, "getStations.php", {}).data
    matches = [stop for stop in stops if query.strip().casefold() in stop.name.casefold()]
    for stop in matches:
        typer.echo(f"{stop.id}\t{stop.name}\t{stop.latitude:.6f}, {stop.longitude:.6f}")
    typer.echo(f"Найдено: {len(matches)}")


@routes_app.command("list")
@user_errors
def list_routes(
    ctx: typer.Context,
    mode: Annotated[
        TransportMode | None, typer.Option("--type", envvar="TRANSPORT_TYPE", help="Вид транспорта")
    ] = None,
) -> None:
    """Показать каталог: bus, trolleybus, tram или unknown."""
    routes = read(ctx, "getRoutes.php", {}).data
    matches = [route for route in routes if mode is None or route.mode == mode]
    for route in sorted(matches, key=lambda route: (route.mode.value, route.number.zfill(5))):
        typer.echo(f"{route.id}\t{route.mode.value}\t{route.number}\t{route.name}")
    typer.echo(f"Маршрутов: {len(matches)}")


@routes_app.command("show")
@user_errors
def show_route(
    ctx: typer.Context, route_id: Annotated[int, typer.Argument(min=1, envvar="ROUTE_ID")]
) -> None:
    """Показать все варианты маршрута и порядок остановок."""
    details = read(ctx, "getRouteById.php", {"id": route_id}).data
    typer.echo(f"{details.route.number}: {details.route.name}; вариантов: {len(details.variants)}")
    for variant in details.variants:
        label = "основной" if variant.is_main else "дополнительный"
        typer.echo(f"Вариант {variant.id}: {variant.name} ({label})")
        for occurrence in variant.stops:
            typer.echo(f"  {occurrence.position + 1}. {occurrence.stop.id} {occurrence.stop.name}")


@app.command("arrivals")
@user_errors
def arrivals(
    ctx: typer.Context, stop_id: Annotated[int, typer.Argument(min=1, envvar="STATION_ID")]
) -> None:
    """Показать прогнозы именно на момент сохранённого снимка."""
    result = read(ctx, "getStationForecasts.php", {"sid": stop_id})
    received = result.received_at.astimezone(CITY_TIME)
    age = int((datetime.now(UTC) - result.received_at).total_seconds())
    typer.echo(f"Исторический прогноз. Снимок: {received.isoformat()}; возраст: {age} с.")
    if result.time_basis == "file_saved_approx":
        typer.echo("Время получения приблизительное: использовано время сохранения файла аудита.")
    if not result.data:
        typer.echo("Прогнозов в этом снимке нет")
    for arrival in sorted(result.data, key=lambda arrival: arrival.arrival_in_seconds):
        estimated = estimate_arrival(result.received_at, arrival.arrival_in_seconds)
        typer.echo(
            f"{arrival.route_number} → {arrival.destination}; "
            f"прибытие {estimated.astimezone(CITY_TIME).isoformat()}; "
            f"исходный прогноз {arrival.arrival_in_seconds} с.; вариант {arrival.variant_id}"
        )


@graph_app.command("stats")
@user_errors
def graph_stats(ctx: typer.Context) -> None:
    """Показать связность загруженных вариантов, без вычисления времени поездки."""
    snapshot = ctx.obj.load()
    details = route_details(snapshot)
    if not details:
        raise MissingDataError("Нет описаний маршрутов; выполните data sync или data import-demo")
    graph = build_topology(details)
    typer.echo(f"Снимок: {snapshot.path.name}")
    typer.echo(f"Загружено маршрутов: {len(details)}")
    typer.echo(f"Вариантов: {sum(len(d.variants) for d in details)}")
    typer.echo(f"Остановок в графе: {len(graph)}")
    typer.echo(f"Направленных сегментов: {graph.number_of_edges()}")
    typer.echo(f"Слабых компонент связности: {nx.number_weakly_connected_components(graph)}")
    typer.echo(f"Сильных компонент связности: {nx.number_strongly_connected_components(graph)}")
    typer.echo("Покрытие ограничено загруженными вариантами; время движения здесь не задано.")


def _departure(at: str | None) -> datetime:
    if at is None:
        return datetime.now(UTC)
    try:
        stamp = datetime.fromisoformat(at)
        if stamp.tzinfo is None or stamp.utcoffset() is None:
            raise ValueError("missing timezone")
        return stamp.astimezone(UTC)
    except (ValueError, OverflowError):
        raise ConfigurationError("--at: требуется ISO datetime с явным часовым поясом") from None


@app.command("plan")
@user_errors
def plan_journey(
    ctx: typer.Context,
    origin: Annotated[
        int, typer.Argument(min=1, envvar="FROM_STOP_ID", help="ID начальной остановки")
    ],
    destination: Annotated[
        int, typer.Argument(min=1, envvar="TO_STOP_ID", help="ID конечной остановки")
    ],
    mode: Annotated[SearchMode, typer.Option(envvar="ROUTING_MODE")] = SearchMode.FASTEST,
    at: Annotated[
        str | None, typer.Option(help="Историческое время ISO с часовым поясом; иначе now")
    ] = None,
) -> None:
    """Найти поездку по сохранённым прогнозам машин, без сетевых запросов."""
    departure = _departure(at)
    configuration = settings.RoutingSettings.from_env()
    snapshot = ctx.obj.load()
    stops = {s.id: s for s in decode_fetched(snapshot.fetch("getStations.php", {})).data}
    for details in route_details(snapshot):
        for variant in details.variants:
            for occurrence in variant.stops:
                stops.setdefault(occurrence.stop.id, occurrence.stop)
    if origin not in stops or destination not in stops:
        raise ConfigurationError("Начального или конечного ID остановки нет в каталоге снимка")
    trips = ()
    typer.echo(f"Снимок: {snapshot.path.name}")
    typer.echo("Историческое воспроизведение --at" if at is not None else "Поиск для now")
    typer.echo(f"Отправление: {departure.astimezone(CITY_TIME).isoformat()}; режим {mode.value}")
    if origin != destination:
        data = normalize_trips(snapshot, max_context_skew=configuration.max_context_skew)
        data.validate_time(departure, replay=at is not None, max_age=configuration.max_forecast_age)
        trips = data.trips
        typer.echo(f"Доступно поездок: {len(trips)}")
        if data.source_times:
            typer.echo(
                "Ответы прогноза и контекста: "
                f"{min(data.source_times).astimezone(CITY_TIME).isoformat()} — "
                f"{max(data.source_times).astimezone(CITY_TIME).isoformat()}"
            )
        if data.approximate_time:
            typer.echo("Время получения приблизительное: использовано время сохранения аудита.")
        for notice in data.notices:
            typer.echo(notice)
    typer.echo(
        "Модель: стоянка 0 с; "
        f"буфер пересадки {configuration.transfer_buffer.total_seconds():g} с; "
        f"горизонт {configuration.horizon.total_seconds():g} с; пересадки на одном ID остановки."
    )
    try:
        result = find_journey(
            trips,
            origin,
            destination,
            departure,
            mode=mode,
            transfer_buffer=configuration.transfer_buffer,
            horizon=configuration.horizon,
        )
    except (ValueError, OverflowError) as exc:
        raise ConfigurationError("Некорректный диапазон времени или параметры поиска") from exc
    if result is None:
        typer.echo("Путь не найден в покрытии этого снимка и заданном горизонте.")
        return
    for line in journey_lines(result, stops, CITY_TIME):
        typer.echo(line)


@data_app.command("sync-predictions")
@user_errors
def sync_predictions(
    ctx: typer.Context,
    route: Annotated[
        list[int], typer.Option(min=1, envvar="ROUTE_ID", help="ID маршрута; можно повторять")
    ],
    station: Annotated[
        list[int], typer.Option(min=1, envvar="STATION_ID", help="ID остановки; можно повторять")
    ],
) -> None:
    """Явно собрать прогнозы машин выбранных маршрутов и остановок."""
    configuration = settings.Settings.from_env()
    routing = settings.RoutingSettings.from_env()
    with settings.create_http_client(configuration) as http:
        client = EkaterinburgClient(
            http, configuration.client_token, endpoint=configuration.api_url
        )
        path = collect_predictions(
            client,
            ctx.obj,
            route,
            station,
            max_vehicles=routing.max_vehicles,
            interval_seconds=configuration.request_interval_seconds,
            max_context_skew=routing.max_context_skew,
        )
    typer.echo(f"Снимок прогнозов сохранён: {path}")
