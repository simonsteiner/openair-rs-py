"""Convert airspaces to GeoJSON for drawing on a map.

Example:
    >>> import openair
    >>> from openair.geojson import convert_airspace_to_geojson
    >>> airspaces = openair.parse_file("airspace.txt")  # doctest: +SKIP
    >>> collection = convert_airspace_to_geojson(airspaces)  # doctest: +SKIP

Each airspace becomes one feature. Its properties are:

- ``name``: the name, or None without an ``AN`` record
- ``class``: the display class (see `openair.model.display_class`)
- ``lowerBound``, ``upperBound``: the altitudes as text (``"1524 m AMSL"``)
- ``lowerMeters``, ``lowerRef``, ``upperMeters``, ``upperRef``: the altitudes in
  metres with their reference (see `openair.model.altitude_to_numeric`)
- ``description``: name and display class in one line
- ``color``: the colour of the display class (see `openair.colors`)
- ``geometryType``: ``"line"``, only on a line obstacle

Coordinates are rounded to 7 decimal places (about 1 cm), as in the KML.
A polygon or circle becomes a closed ``Polygon`` whose ring runs
counterclockwise, as RFC 7946 asks. A polygon of two distinct points is a line
obstacle (a cable, a power line) and becomes a ``LineString``. An airspace
that crosses the antimeridian is cut there, as RFC 7946 also asks, and becomes
a ``MultiPolygon`` or ``MultiLineString`` with one part on each side. An
airspace that leaves fewer than two points is skipped and logged on the
``openair.geojson`` logger.
"""

import logging
from collections.abc import Iterable, Mapping
from typing import Any

from openair.colors import LINE_OBSTACLE_COLOR, get_airspace_color
from openair.geometry import (
    LatLng,
    circle_to_points,
    polygon_to_points,
    round_coordinate,
    split_line_at_antimeridian,
    split_ring_at_antimeridian,
)
from openair.model import (
    UNNAMED,
    Airspace,
    CircleGeometry,
    PolygonGeometry,
    altitude_to_numeric,
    altitude_to_text,
    convert_each,
)

logger = logging.getLogger(__name__)


def _positions(points: Iterable[tuple[float, float]]) -> list[list[float]]:
    """Return points as GeoJSON positions, ``[lng, lat]`` rounded to 7 places."""
    return [[round_coordinate(lng), round_coordinate(lat)] for lat, lng in points]


def _ring(coordinates: list[list[float]]) -> list[list[float]]:
    """Close a ring and turn it counterclockwise, as RFC 7946 asks of an outer ring."""
    ring = [*coordinates, coordinates[0]]
    twice_area = sum(
        x1 * y2 - x2 * y1 for (x1, y1), (x2, y2) in zip(ring, ring[1:], strict=False)
    )
    return ring[::-1] if twice_area < 0 else ring


def _area(points: list[LatLng]) -> dict[str, Any]:
    """Return the ``Polygon`` of a ring, or a ``MultiPolygon`` if it is cut."""
    rings = [_ring(_positions(part)) for part in split_ring_at_antimeridian(points)]
    if len(rings) == 1:
        return {"type": "Polygon", "coordinates": rings}
    return {"type": "MultiPolygon", "coordinates": [[ring] for ring in rings]}


def _line(points: list[LatLng]) -> dict[str, Any]:
    """Return the ``LineString`` of a line, or a ``MultiLineString`` if it is cut."""
    lines = [_positions(part) for part in split_line_at_antimeridian(points)]
    if len(lines) == 1:
        return {"type": "LineString", "coordinates": lines[0]}
    return {"type": "MultiLineString", "coordinates": lines}


def _polygon(
    geom: PolygonGeometry, properties: dict[str, Any]
) -> dict[str, Any] | None:
    points = polygon_to_points(geom)
    if len(points) > 2:
        return _area(points)
    if len(points) == 2:
        properties["geometryType"] = "line"
        properties["color"] = LINE_OBSTACLE_COLOR
        properties["description"] += " - Line Obstacle"
        return _line(points)
    return None


def _circle(geom: CircleGeometry) -> dict[str, Any] | None:
    points = circle_to_points(geom)
    if not points:
        return None
    return _area(points)


def _feature(airspace: Airspace) -> dict[str, Any] | None:
    """Return the feature of one airspace, or None if it has nothing to draw."""
    airspace_class = airspace.airspace_class
    lower = altitude_to_numeric(airspace.lower_bound)
    upper = altitude_to_numeric(airspace.upper_bound)
    properties: dict[str, Any] = {
        "name": airspace.name,
        "class": airspace_class,
        "lowerBound": altitude_to_text(airspace.lower_bound),
        "upperBound": altitude_to_text(airspace.upper_bound),
        "lowerMeters": lower["meters"],
        "lowerRef": lower["ref"],
        "upperMeters": upper["meters"],
        "upperRef": upper["ref"],
        "description": f"{airspace.name or UNNAMED} ({airspace_class})",
        "color": get_airspace_color(airspace_class),
    }
    geometry = None
    if isinstance(airspace.geom, PolygonGeometry):
        geometry = _polygon(airspace.geom, properties)
    elif isinstance(airspace.geom, CircleGeometry):
        geometry = _circle(airspace.geom)
    if geometry is None:
        return None
    return {"type": "Feature", "properties": properties, "geometry": geometry}


def convert_airspace_to_geojson(
    airspaces: Iterable[Airspace | Mapping[str, Any]],
) -> dict[str, Any]:
    """Convert airspaces to a GeoJSON ``FeatureCollection``.

    One airspace that cannot be converted does not fail the rest: it is
    skipped and logged.

    Args:
        airspaces: Airspace dicts as returned by `openair.parse_file`,
            `openair.model.Airspace` objects, or a mix of both.

    Returns:
        A ``FeatureCollection`` dict, ready for ``json.dumps``.
    """
    features = convert_each(airspaces, _feature, logger)
    return {"type": "FeatureCollection", "features": features}


__all__ = ["convert_airspace_to_geojson"]
