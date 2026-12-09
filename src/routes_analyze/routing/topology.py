"""Направленная топология загруженных вариантов, без предположений о времени."""

from collections.abc import Sequence
from itertools import pairwise

import networkx as nx

from routes_analyze.models import RouteDetails


def build_topology(details: Sequence[RouteDetails]) -> nx.MultiDiGraph:
    graph = nx.MultiDiGraph()
    for item in details:
        for variant in item.variants:
            for occurrence in variant.stops:
                stop = occurrence.stop
                graph.add_node(
                    stop.id, name=stop.name, latitude=stop.latitude, longitude=stop.longitude
                )
            for first, second in pairwise(variant.stops):
                graph.add_edge(
                    first.stop.id,
                    second.stop.id,
                    key=(item.route.id, variant.id, first.position, second.position),
                    route_id=item.route.id,
                    variant_id=variant.id,
                    route_number=item.route.number,
                    mode=item.route.mode.value,
                    from_position=first.position,
                    to_position=second.position,
                )
    return graph
