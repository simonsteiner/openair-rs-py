"""Convert airspaces to KML, as solids between their lower and upper bound.

Example:
    >>> import openair
    >>> from openair.kml import convert_airspace_to_kml
    >>> airspaces = openair.parse_file("airspace.txt")  # doctest: +SKIP
    >>> kml = convert_airspace_to_kml(airspaces)  # doctest: +SKIP

The KML is written directly, without a KML library, so the package needs no
dependency for it.

Each airspace becomes one placemark in the colour of its display class:

- An airspace that starts at the ground is one polygon at its upper bound,
  extruded down to the ground.
- An airspace that starts above the ground is a ``MultiGeometry``: a top face,
  a bottom face and one wall per edge.
- A polygon of two points is a line obstacle and becomes a ``LineString``.

An airspace that crosses the antimeridian is cut there into parts on either
side, as in `openair.geojson`, and the placemark holds the geometry of each
part in one ``MultiGeometry``. No wall is drawn along the cut: a part is drawn
as a top face, a bottom face unless it starts at the ground, and one wall per
edge that is not on the cut, from its lower bound (0 m for the ground) up.

Heights above mean sea level and flight levels are ``absolute``; ground and
heights above ground are ``relativeToGround``. An unlimited upper bound is
drawn at `UNLIMITED_ALTITUDE_M`, an other altitude at 0 m. An airspace that
leaves fewer than two points is skipped and logged on the ``openair.kml``
logger.
"""

import logging
from collections.abc import Iterable, Mapping
from typing import Any
from xml.sax.saxutils import escape

from openair.colors import LINE_OBSTACLE_COLOR, get_airspace_color
from openair.geometry import (
    COORDINATE_DECIMALS,
    circle_to_points,
    polygon_to_points,
    round_coordinate,
    split_line_at_antimeridian,
    split_ring_parts_at_antimeridian,
)
from openair.model import (
    UNNAMED,
    Airspace,
    Altitude,
    AltitudeType,
    CircleGeometry,
    PolygonGeometry,
    altitude_to_numeric,
    convert_each,
)

logger = logging.getLogger(__name__)

# Where an unlimited upper bound is drawn, in metres. For display only.
UNLIMITED_ALTITUDE_M = 60000.0

ABSOLUTE = "absolute"
RELATIVE_TO_GROUND = "relativeToGround"

Ring = list[tuple[float, float]]  # (lng, lat), the order KML uses
Position = tuple[float, float, float]  # (lng, lat, altitude in metres)
NO_CUT: frozenset[int] = frozenset()


def _is_xml_char(char: str) -> bool:
    """Return whether XML 1.0 allows a character; a name read from a file may not."""
    code = ord(char)
    return (
        code in (0x9, 0xA, 0xD)
        or 0x20 <= code <= 0xD7FF
        or 0xE000 <= code <= 0xFFFD
        or code >= 0x10000
    )


def _text(value: str) -> str:
    return escape("".join(filter(_is_xml_char, value)))


def _hex_to_kml_color(hex_color: str) -> str:
    """Convert ``#rrggbb`` or ``#aarrggbb`` to KML's ``aabbggrr``, opaque by default."""
    digits = hex_color.lstrip("#").lower()
    if len(digits) == 6:
        digits = "ff" + digits
    if len(digits) != 8:
        return "ff0000ff"  # opaque red
    alpha, red, green, blue = digits[0:2], digits[2:4], digits[4:6], digits[6:8]
    return f"{alpha}{blue}{green}{red}"


def _altitude(altitude: Altitude) -> tuple[str, float]:
    """Return the KML altitude mode and the altitude in metres."""
    numeric = altitude_to_numeric(altitude)
    if numeric["ref"] == "UNLIMITED":
        return ABSOLUTE, UNLIMITED_ALTITUDE_M
    mode = RELATIVE_TO_GROUND if numeric["ref"] == "AGL" else ABSOLUTE
    return mode, numeric["meters"] or 0.0


def _starts_at_ground(lower_bound: Altitude) -> bool:
    if lower_bound.type == AltitudeType.GND:
        return True
    if lower_bound.type == AltitudeType.FEET_AGL:
        return (lower_bound.number() or 0.0) <= 0.0
    return False


def _decimal(value: float) -> str:
    """Return a number as a plain decimal of at most 7 places (about 1 cm).

    It is rounded as the GeoJSON is, by `openair.geometry.round_coordinate`.
    ``repr`` would write small numbers with an exponent (``2.7e-05``), which
    KML coordinates do not allow.
    """
    text = f"{round_coordinate(value):.{COORDINATE_DECIMALS}f}"
    return text.rstrip("0").rstrip(".")


def _coordinates(positions: Iterable[Position]) -> str:
    text = " ".join(
        f"{_decimal(lng)},{_decimal(lat)},{_decimal(alt)}"
        for lng, lat, alt in positions
    )
    return f"<coordinates>{text}</coordinates>"


def _polygon(positions: Iterable[Position], mode: str, extrude: int) -> str:
    return (
        f"<Polygon><extrude>{extrude}</extrude><altitudeMode>{mode}</altitudeMode>"
        f"<outerBoundaryIs><LinearRing>{_coordinates(positions)}</LinearRing>"
        "</outerBoundaryIs></Polygon>"
    )


def _at(ring: Ring, altitude_m: float) -> list[Position]:
    return [(lng, lat, altitude_m) for lng, lat in ring]


def _faces(ring: Ring, cut_edges: frozenset[int], airspace: Airspace) -> list[str]:
    """Return the polygons of a closed ring between the bounds of an airspace.

    ``cut_edges`` are the edges of a part of an airspace cut at the
    antimeridian that run along the cut; they get no wall, so such a part is
    not one polygon extruded to the ground but faces and walls.
    """
    lower_mode, lower_m = _altitude(airspace.lower_bound)
    upper_mode, upper_m = _altitude(airspace.upper_bound)
    from_ground = _starts_at_ground(airspace.lower_bound)
    if from_ground and not cut_edges:
        return [_polygon(_at(ring, upper_m), upper_mode, extrude=1)]
    faces = [_polygon(_at(ring, upper_m), upper_mode, extrude=0)]
    if not from_ground:
        faces.append(_polygon(_at(ring, lower_m), lower_mode, extrude=0))
    # The walls take the altitude mode of the upper bound for both edges.
    edges = zip(ring, ring[1:], strict=False)
    for i, ((lng1, lat1), (lng2, lat2)) in enumerate(edges):
        if i in cut_edges:
            continue
        wall = [
            (lng1, lat1, lower_m),
            (lng2, lat2, lower_m),
            (lng2, lat2, upper_m),
            (lng1, lat1, upper_m),
            (lng1, lat1, lower_m),
        ]
        faces.append(_polygon(wall, upper_mode, extrude=0))
    return faces


def _multi(elements: list[str]) -> str:
    """Return one element as it is, several in a ``MultiGeometry``."""
    if len(elements) == 1:
        return elements[0]
    return "<MultiGeometry>" + "".join(elements) + "</MultiGeometry>"


def _parts(airspace: Airspace) -> tuple[bool, list[tuple[Ring, frozenset[int]]]]:
    """Return whether an airspace is a line obstacle, and its parts.

    A part is its points and the edges that run along a cut at the
    antimeridian (none for a line). A part of a polygon or circle is a closed
    ring. An airspace that does not cross the antimeridian has one part; one
    with fewer than two points has none.
    """
    geom = airspace.geom
    if isinstance(geom, PolygonGeometry):
        points = polygon_to_points(geom)
    elif isinstance(geom, CircleGeometry):
        points = circle_to_points(geom)
    else:
        return False, []
    if len(points) < 2:
        return False, []
    if len(points) == 2:
        lines = split_line_at_antimeridian(points)
        return True, [([(lng, lat) for lat, lng in line], NO_CUT) for line in lines]
    return False, [
        ([(lng, lat) for lat, lng in [*part.points, part.points[0]]], part.cut_edges)
        for part in split_ring_parts_at_antimeridian(points)
    ]


def _style(styles: dict[str, str], element: str, hex_color: str) -> str:
    """Register the style of a colour once and return its id."""
    color = _hex_to_kml_color(hex_color)
    style_id = f"{'line' if element == 'LineStyle' else 'poly'}-{color}"
    styles[style_id] = (
        f'<Style id="{style_id}"><{element}><color>{color}</color></{element}></Style>'
    )
    return style_id


def _placemark(airspace: Airspace, styles: dict[str, str]) -> str | None:
    """Return the placemark of one airspace, or None if it has nothing to draw."""
    is_line, parts = _parts(airspace)
    if not parts:
        return None
    airspace_class = airspace.airspace_class
    if is_line:
        style_id = _style(styles, "LineStyle", LINE_OBSTACLE_COLOR)
        geometry = _multi(
            [
                f"<LineString>{_coordinates(_at(line, 0.0))}</LineString>"
                for line, _ in parts
            ]
        )
    else:
        style_id = _style(styles, "PolyStyle", get_airspace_color(airspace_class))
        geometry = _multi(
            [face for ring, cut in parts for face in _faces(ring, cut, airspace)]
        )
    description = (
        f"{airspace.name or UNNAMED} ({airspace_class})\n"
        f"Lower: {airspace.lower_bound.to_text()}\n"
        f"Upper: {airspace.upper_bound.to_text()}"
    )
    name = f"<name>{_text(airspace.name)}</name>" if airspace.name else ""
    return (
        f"<Placemark>{name}<description>{_text(description)}</description>"
        f"<styleUrl>#{style_id}</styleUrl>{geometry}</Placemark>"
    )


def convert_airspace_to_kml(airspaces: Iterable[Airspace | Mapping[str, Any]]) -> str:
    """Convert airspaces to a KML document.

    One airspace that cannot be converted does not fail the rest: it is
    skipped and logged.

    Args:
        airspaces: Airspace dicts as returned by `openair.parse_file`,
            `openair.model.Airspace` objects, or a mix of both.

    Returns:
        The KML document as a string. Write it to a file as UTF-8.
    """
    styles: dict[str, str] = {}
    placemarks = convert_each(
        airspaces, lambda airspace: _placemark(airspace, styles), logger
    )
    lines = [
        '<?xml version="1.0" encoding="UTF-8"?>',
        '<kml xmlns="http://www.opengis.net/kml/2.2">',
        "<Document>",
        *styles.values(),
        *placemarks,
        "</Document>",
        "</kml>",
        "",
    ]
    return "\n".join(lines)


__all__ = ["UNLIMITED_ALTITUDE_M", "convert_airspace_to_kml"]
