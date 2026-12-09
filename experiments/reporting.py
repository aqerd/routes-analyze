"""Markdown tables for the coursework; no research claims from artificial timings."""


def tables_markdown(document: dict) -> str:
    rows = document["results"]
    lines = [
        "# Результаты экспериментов",
        "",
        "`api_historical` — реальный сохранённый прогноз API; время получения приблизительное.",
        "`controlled_model` — реальные остановки/варианты, но искусственные времена и машины.",
        "Модельные строки не являются наблюдениями реальной работы городского транспорта.",
        "",
        "## Поездки",
        "",
        "| Сценарий | Тип данных | Режим | Полное время, с | В транспорте, с | "
        "Ожидание, с | Буфер, с | Пересадки |",
        "|---|---|---|---:|---:|---:|---:|---:|",
    ]
    for row in rows:
        lines.append(
            f"| {row['scenario_id']} | {row['data_kind']} | {row['mode']} | "
            f"{row['duration_seconds']:.6f} | {row['ride_seconds']:.6f} | "
            f"{row['waiting_seconds']:.6f} | {row['transfer_seconds']:.6f} | {row['transfers']} |"
        )
    lines.extend(
        [
            "",
            "Ожидание не включает выделенный буфер пересадки. "
            "Полное время = движение + ожидание + буфер.",
            "Микросекунды сохраняют арифметику временных отметок, а не характеризуют точность API.",
            "",
            "## Выполнение поиска",
            "",
            "Измеряется вызов find_journey: построение событийного графа и Dijkstra, "
            "без HTTP, чтения файлов и нормализации.",
            "Режимы чередуются; сохраняются все замеры, медиана и межквартильный диапазон.",
            "",
            "| Сценарий | Режим | Поездки | Посещения | Вершины | Рёбра | "
            "Медиана, мс | Q1, мс | Q3, мс |",
            "|---|---|---:|---:|---:|---:|---:|---:|---:|",
        ]
    )
    for row in rows:
        graph = row["graph"]
        timing = row["timing_summary_ms"]
        lines.append(
            f"| {row['scenario_id']} | {row['mode']} | {graph['trips']} | {graph['visits']} | "
            f"{graph['vertices']} | {graph['edges']} | {timing['median']:.4f} | "
            f"{timing['q1']:.4f} | {timing['q3']:.4f} |"
        )
    protocol = document["protocol"]
    lines.extend(
        [
            "",
            f"Для каждого режима и сценария: прогревов — {protocol['warmups']}, "
            f"измерений — {protocol['repetitions']}.",
            "Малые графы и один процесс не позволяют сделать вывод "
            "о масштабировании на весь город.",
            "Время выполнения зависит от среды; перенос в Docker и повтор запуска изменяют замеры.",
            "",
            "Полные участки поездок, времена источников, версии и SHA-256 "
            "находятся в results.json.",
            "",
        ]
    )
    return "\n".join(lines)
