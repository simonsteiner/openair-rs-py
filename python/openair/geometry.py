"""Turn a geometry into the points that draw it.

GeoJSON and KML have no arcs or circles, so `openair.geojson` and `openair.kml`
draw every geometry as a ring of points. Arcs (``DB``) and arc segments
(``DA``) are interpolated on a sphere, one point every `ARC_STEP_DEGREES`; a
circle (``DC``) becomes `CIRCLE_POINTS` points.

Points are ``(lat, lng)`` tuples in decimal degrees. Both exports write them
rounded by `round_coordinate`, to `COORDINATE_DECIMALS` places.

A shape that crosses the antimeridian (180 degrees of longitude) has points on
both sides of it, and drawn on a flat map its ring spans the whole world.
`split_ring_at_antimeridian` and `split_line_at_antimeridian`, from
`openair.antimeridian`, cut it into parts that each stay on one side.
"""

import math
from collections.abc import Mapping, Sequence
from typing import Any

from openair.antimeridian import (
    ANTIMERIDIAN,
    LatLng,
    RingPart,
    split_line_at_antimeridian,
    split_ring_at_antimeridian,
    split_ring_parts_at_antimeridian,
)
from openair.model import Arc, ArcSegment, CircleGeometry, Point, PolygonGeometry
from openair.units import nautical_miles_to_meters

EARTH_RADIUS_M = 6371000.0

# One interpolated point every this many degrees of sweep.
ARC_STEP_DEGREES = 5.0

# Points on the ring of a circle.
CIRCLE_POINTS = 36

# Decimal places of a written coordinate: 1e-7 degrees is about 1 cm.
COORDINATE_DECIMALS = 7

# Metres per degree of latitude used for circles.
_METERS_PER_DEGREE = 111320.0

# Counterclockwise as the model has it ("CCW") and as the ``V D=-`` record does.
_CCW_TOKENS = {"CCW", "-"}


def round_coordinate(value: float) -> float:
    """Round a written coordinate to `COORDINATE_DECIMALS` places.

    A value that rounds to zero is 0.0, never -0.0.
    """
    return round(value, COORDINATE_DECIMALS) + 0.0


def _is_clockwise(direction: str) -> bool:
    """Return True unless the direction is a counterclockwise token."""
    return direction.strip().upper() not in _CCW_TOKENS


def _bearing_deg(lat1: float, lng1: float, lat2: float, lng2: float) -> float:
    """Return the initial great-circle bearing from point 1 to point 2, in [0, 360)."""
    phi1 = math.radians(lat1)
    phi2 = math.radians(lat2)
    delta_lambda = math.radians(lng2 - lng1)
    y = math.sin(delta_lambda) * math.cos(phi2)
    x = math.cos(phi1) * math.sin(phi2) - math.sin(phi1) * math.cos(phi2) * math.cos(
        delta_lambda
    )
    return math.degrees(math.atan2(y, x)) % 360.0


def _distance_m(lat1: float, lng1: float, lat2: float, lng2: float) -> float:
    """Return the haversine distance between two points in metres."""
    phi1 = math.radians(lat1)
    phi2 = math.radians(lat2)
    delta_phi = math.radians(lat2 - lat1)
    delta_lambda = math.radians(lng2 - lng1)
    a = (
        math.sin(delta_phi / 2) ** 2
        + math.cos(phi1) * math.cos(phi2) * math.sin(delta_lambda / 2) ** 2
    )
    return 2 * EARTH_RADIUS_M * math.asin(math.sqrt(a))


def _destination(
    lat: float, lng: float, bearing_deg: float, distance_m: float
) -> LatLng:
    """Return the point a distance away from a start point along a bearing."""
    delta = distance_m / EARTH_RADIUS_M
    theta = math.radians(bearing_deg)
    phi1 = math.radians(lat)
    lambda1 = math.radians(lng)
    phi2 = math.asin(
        math.sin(phi1) * math.cos(delta)
        + math.cos(phi1) * math.sin(delta) * math.cos(theta)
    )
    lambda2 = lambda1 + math.atan2(
        math.sin(theta) * math.sin(delta) * math.cos(phi1),
        math.cos(delta) - math.sin(phi1) * math.sin(phi2),
    )
    # Fold the longitude into [-180, 180); a shape that crosses the antimeridian
    # is cut there by split_ring_at_antimeridian.
    return math.degrees(phi2), (math.degrees(lambda2) + 540.0) % 360.0 - 180.0


def _sweep_deg(angle_start: float, angle_end: float, clockwise: bool) -> float:
    """Return the signed sweep between two bearings; clockwise is positive.

    A zero sweep is a full circle.
    """
    if clockwise:
        return (angle_end - angle_start) % 360.0 or 360.0
    return -((angle_start - angle_end) % 360.0 or 360.0)


def _steps(sweep: float) -> int:
    return max(2, math.ceil(abs(sweep) / ARC_STEP_DEGREES))


def interpolate_arc(arc: Arc) -> list[LatLng]:
    """Return the points along an arc (``DB`` record).

    The start and end coordinates are returned exactly. They may lie at
    slightly different distances from the centre, so the radius is interpolated
    linearly along the sweep and the points in between join both ends smoothly.
    An arc without a centre, start or end has no points.
    """
    if arc.center is None or arc.start is None or arc.end is None:
        return []
    center = (arc.center.lat, arc.center.lng)
    start = (arc.start.lat, arc.start.lng)
    end = (arc.end.lat, arc.end.lng)
    radius_start = _distance_m(*center, *start)
    radius_end = _distance_m(*center, *end)
    angle_start = _bearing_deg(*center, *start)
    sweep = _sweep_deg(
        angle_start, _bearing_deg(*center, *end), _is_clockwise(arc.direction)
    )
    steps = _steps(sweep)

    points = [start]
    for i in range(1, steps):
        fraction = i / steps
        radius = radius_start + (radius_end - radius_start) * fraction
        points.append(_destination(*center, angle_start + sweep * fraction, radius))
    points.append(end)
    return points


def interpolate_arc_segment(segment: ArcSegment) -> list[LatLng]:
    """Return the points along an arc segment (``DA`` record).

    An arc segment without a centre has no points.
    """
    if segment.center is None:
        return []
    radius_m = nautical_miles_to_meters(segment.radius)
    sweep = _sweep_deg(
        segment.start_angle, segment.end_angle, _is_clockwise(segment.direction)
    )
    steps = _steps(sweep)
    return [
        _destination(
            segment.center.lat,
            segment.center.lng,
            segment.start_angle + sweep * i / steps,
            radius_m,
        )
        for i in range(steps + 1)
    ]


def segment_to_points(segment: Any) -> list[LatLng]:
    """Return the points of one segment; none for anything that is not a segment."""
    if isinstance(segment, Point):
        return [(segment.lat, segment.lng)]
    if isinstance(segment, Arc):
        return interpolate_arc(segment)
    if isinstance(segment, ArcSegment):
        return interpolate_arc_segment(segment)
    return []


def polygon_to_points(geom: PolygonGeometry) -> list[LatLng]:
    """Return the distinct points of a polygon in order, not closed.

    A point that repeats the one before it is dropped, which is what happens
    where an arc starts on the preceding ``DP`` record. So is a last point that
    repeats the first, as in a file that closes its polygon itself: A, B, A is
    two points, a line obstacle.
    """
    points: list[LatLng] = []
    for segment in geom.segments:
        for point in segment_to_points(segment):
            if not points or points[-1] != point:
                points.append(point)
    if len(points) > 1 and points[-1] == points[0]:
        points.pop()
    return points


def _center(centerpoint: Any) -> LatLng | None:
    """Return the centre of a circle, whichever form it was given in."""
    lat: Any = None
    lng: Any = None
    if isinstance(centerpoint, Mapping):
        lat, lng = centerpoint.get("lat"), centerpoint.get("lng")
    elif isinstance(centerpoint, Sequence) and not isinstance(centerpoint, str):
        if len(centerpoint) >= 2:
            lat, lng = centerpoint[0], centerpoint[1]
    else:
        lat = getattr(centerpoint, "lat", None)
        lng = getattr(centerpoint, "lng", None)
    numbers = (int, float)
    if isinstance(lat, numbers) and isinstance(lng, numbers):
        return float(lat), float(lng)
    return None


def circle_to_points(geom: CircleGeometry) -> list[LatLng]:
    """Return `CIRCLE_POINTS` points on a circle, starting north and not closed.

    A circle without a usable centre or with a radius of zero has no points.
    The ring is computed on a flat projection around the centre, which is close
    enough for the radii airspaces have.
    """
    center = _center(geom.centerpoint)
    if center is None or math.isnan(geom.radius) or geom.radius <= 0:
        return []
    lat, lng = center
    radius_deg = nautical_miles_to_meters(geom.radius) / _METERS_PER_DEGREE
    points = []
    for i in range(CIRCLE_POINTS):
        angle = i * (360 / CIRCLE_POINTS) * math.pi / 180
        points.append(
            (
                lat + radius_deg * math.cos(angle),
                lng + radius_deg * math.sin(angle) / math.cos(math.radians(lat)),
            )
        )
    return points


__all__ = [
    "ANTIMERIDIAN",
    "ARC_STEP_DEGREES",
    "CIRCLE_POINTS",
    "COORDINATE_DECIMALS",
    "LatLng",
    "RingPart",
    "circle_to_points",
    "interpolate_arc",
    "interpolate_arc_segment",
    "polygon_to_points",
    "round_coordinate",
    "segment_to_points",
    "split_line_at_antimeridian",
    "split_ring_at_antimeridian",
    "split_ring_parts_at_antimeridian",
]
