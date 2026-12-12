"""Turn a geometry into the points that draw it.

GeoJSON and KML have no arcs or circles, so `openair.geojson` and `openair.kml`
draw every geometry as a ring of points. Arcs (``DB``) and arc segments
(``DA``) are interpolated on a sphere, one point every `ARC_STEP_DEGREES`; a
circle (``DC``) becomes `CIRCLE_POINTS` points.

Points are ``(lat, lng)`` tuples in decimal degrees.

A shape that crosses the antimeridian (180 degrees of longitude) has points on
both sides of it, and drawn on a flat map its ring spans the whole world.
`split_ring_at_antimeridian` and `split_line_at_antimeridian` cut it into parts
that each stay on one side.
"""

import math
from collections.abc import Mapping, Sequence
from typing import Any, NamedTuple

from openair.model import Arc, ArcSegment, CircleGeometry, Point, PolygonGeometry
from openair.units import nautical_miles_to_meters

EARTH_RADIUS_M = 6371000.0

# One interpolated point every this many degrees of sweep.
ARC_STEP_DEGREES = 5.0

# Points on the ring of a circle.
CIRCLE_POINTS = 36

# Metres per degree of latitude used for circles.
_METERS_PER_DEGREE = 111320.0

# Longitude of the antimeridian, where shapes are cut.
ANTIMERIDIAN = 180.0

LatLng = tuple[float, float]

# Counterclockwise as the model has it ("CCW") and as the ``V D=-`` record does.
_CCW_TOKENS = {"CCW", "-"}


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


def _append(points: list[LatLng], point: LatLng) -> None:
    """Append a point unless it repeats the last one."""
    if not points or points[-1] != point:
        points.append(point)


class RingPart(NamedTuple):
    """One part of a ring cut at the antimeridian.

    ``points`` are not closed. ``cut_edges`` holds the index of each edge that
    runs along the cut, edge ``i`` going from ``points[i]`` to the next point
    (the last one back to the first). An edge of the original ring that happens
    to lie on the antimeridian is not a cut edge.
    """

    points: list[LatLng]
    cut_edges: frozenset[int]


class _Continuous(NamedTuple):
    """Points whose longitudes were moved by whole turns to make them continuous.

    ``longitudes[i]`` is ``points[i]``'s longitude plus ``360 * turns[i]``: no step
    between neighbours is over 180 degrees, and the westernmost lies in
    [-180, 180). ``east[i]`` is whether the point lies east of the
    antimeridian; a point on it counts as west.
    """

    points: Sequence[LatLng]
    longitudes: list[float]
    turns: list[int]
    east: list[bool]

    def vertex(self, i: int, east: bool) -> LatLng:
        """Return point ``i`` as it is drawn on one side, in [-180, 180]."""
        lat, lng = self.points[i]
        turns = self.turns[i] - east
        return (lat, lng + 360.0 * turns) if turns else (lat, lng)

    def crossing(self, i: int, j: int) -> tuple[float, float]:
        """Return where the edge from point i to point j crosses, and its slope.

        The slope, latitude per degree of longitude, orders crossings at the
        same latitude: two edges through a point on the antimeridian meet a
        meridian just east of it in the order of their slopes.
        """
        lng1, lng2 = self.longitudes[i], self.longitudes[j]
        lat1, lat2 = self.points[i][0], self.points[j][0]
        slope = (lat2 - lat1) / (lng2 - lng1)
        if lng2 == ANTIMERIDIAN:  # exactly, so ties stay ties
            return lat2, slope
        return lat1 + slope * (ANTIMERIDIAN - lng1), slope

    def unmoved(self) -> list[LatLng]:
        """Return the points drawn on the west side, which is all of them."""
        return [self.vertex(i, east=False) for i in range(len(self.points))]


def _cut_lng(east: bool) -> float:
    """Return the longitude a part on one side has along the cut."""
    return -ANTIMERIDIAN if east else ANTIMERIDIAN


def _turns(points: Sequence[LatLng], closed: bool) -> list[int] | None:
    """Return the whole turns that make each longitude continuous with the last.

    Returns None for a ring that goes around a pole, or for a shape 360 degrees
    of longitude or wider: neither can be cut at the antimeridian into parts.
    """
    turns: list[int] = []
    longitudes: list[float] = []
    for _, lng in points:
        turn = round((longitudes[-1] - lng) / 360.0) if longitudes else 0
        turns.append(turn)
        longitudes.append(lng + 360.0 * turn)
    if closed and abs(longitudes[-1] - longitudes[0]) > 180.0:
        return None
    if max(longitudes) - min(longitudes) >= 360.0:
        return None
    shift = math.floor((min(longitudes) + 180.0) / 360.0)
    return [turn - shift for turn in turns]


def _continuous(points: Sequence[LatLng], closed: bool) -> _Continuous | None:
    turns = _turns(points, closed)
    if turns is None:
        return None
    longitudes = [
        lng + 360.0 * turn for (_, lng), turn in zip(points, turns, strict=True)
    ]
    east = [lng > ANTIMERIDIAN for lng in longitudes]
    return _Continuous(points, longitudes, turns, east)


class _Chain:
    """A run of a ring on one side of the antimeridian, between two crossings."""

    def __init__(self, east: bool, start: int, lat: float) -> None:
        self.east = east
        self.start = start  # index of the crossing it starts at
        self.end = start  # index of the crossing it ends at, set when it does
        self.points = [(lat, _cut_lng(east))]


def _chains(ring: _Continuous) -> tuple[list[_Chain], list[tuple[float, float]]]:
    """Cut a ring that crosses the antimeridian into chains.

    Returns the chains and each crossing as `_Continuous.crossing` gives it; a
    chain starts and ends at a crossing, given by its index.
    """
    n = len(ring.points)
    start = next(i for i in range(n) if ring.east[i - 1] != ring.east[i])
    order = [*range(start, n), *range(start)]
    crossings = [ring.crossing(order[-1], order[0])]
    chains: list[_Chain] = []
    chain = _Chain(ring.east[order[0]], 0, crossings[0][0])
    for position, i in enumerate(order):
        _append(chain.points, ring.vertex(i, chain.east))
        following = order[(position + 1) % n]
        if ring.east[i] == ring.east[following]:
            continue
        if position == n - 1:
            chain.end = 0
        else:
            crossings.append(ring.crossing(i, following))
            chain.end = len(crossings) - 1
        lat = crossings[chain.end][0]
        _append(chain.points, (lat, _cut_lng(chain.east)))
        chains.append(chain)
        chain = _Chain(not chain.east, chain.end, lat)
    return chains, crossings


def _partners(crossings: list[tuple[float, float]]) -> dict[int, int]:
    """Pair the crossings that bound the same stretch of the antimeridian inside the ring.

    Sorted by latitude, then slope, the antimeridian enters and leaves the
    inside of a simple ring in turn, so the crossings pair up first with
    second, third with fourth.
    """
    order = sorted(range(len(crossings)), key=crossings.__getitem__)
    partners = {}
    for low, high in zip(order[::2], order[1::2], strict=True):
        partners[low], partners[high] = high, low
    return partners


def _on_the_cut(chains: list[_Chain]) -> set[frozenset[int]]:
    """Return the crossings of each chain that runs only along the antimeridian.

    Such a chain is an edge of the ring lying on the antimeridian, with the
    inside of the ring on the other side. It makes no part of its own, and the
    part on the other side runs along the same stretch: that stretch is a real
    edge there, not a cut.
    """
    return {
        frozenset((chain.start, chain.end))
        for chain in chains
        if all(lng == _cut_lng(chain.east) for _, lng in chain.points)
    }


def _join(
    first: _Chain,
    by_start: dict[int, _Chain],
    partners: dict[int, int],
    on_the_cut: set[frozenset[int]],
) -> RingPart | None:
    """Join a chain with the chains that close a part with it, along the cut.

    Returns None if a chain is missing, which happens to a ring that crosses
    itself.
    """
    points = list(first.points)
    cut_edges = set()
    end = first.end
    while partners[end] != first.start:
        chain = by_start.pop(partners[end], None)
        if chain is None:
            return None
        if (
            points[-1] != chain.points[0]
            and frozenset((end, chain.start)) not in on_the_cut
        ):
            cut_edges.add(len(points) - 1)
        for point in chain.points:
            _append(points, point)
        end = chain.end
    if len(points) > 1 and points[-1] == points[0]:
        points.pop()
    elif frozenset((end, first.start)) not in on_the_cut:
        cut_edges.add(len(points) - 1)
    return RingPart(points, frozenset(cut_edges))


def _join_side(
    chains: list[_Chain], partners: dict[int, int], on_the_cut: set[frozenset[int]]
) -> list[RingPart] | None:
    """Return the parts the chains on one side make, or None as `_join` does."""
    by_start = {chain.start: chain for chain in chains}
    parts = []
    while by_start:
        first = by_start.pop(next(iter(by_start)))
        part = _join(first, by_start, partners, on_the_cut)
        if part is None:
            return None
        if len(part.points) >= 3:
            parts.append(part)
    return parts


def split_ring_parts_at_antimeridian(points: Sequence[LatLng]) -> list[RingPart]:
    """Cut a ring that crosses the antimeridian into parts, saying where it was cut.

    As `split_ring_at_antimeridian`, with each part's cut edges: KML draws no
    wall along them.
    """
    ring = _continuous(points, closed=True) if len(points) >= 3 else None
    if ring is None:
        return [RingPart(list(points), frozenset())]
    if not any(ring.east):
        return [RingPart(ring.unmoved(), frozenset())]
    chains, crossings = _chains(ring)
    partners = _partners(crossings)
    on_the_cut = _on_the_cut(chains)
    parts = []
    for east in (False, True):
        side = _join_side([c for c in chains if c.east == east], partners, on_the_cut)
        if side is None:
            return [RingPart(list(points), frozenset())]  # crosses itself
        parts += side
    return parts


def split_ring_at_antimeridian(points: Sequence[LatLng]) -> list[list[LatLng]]:
    """Cut a ring that crosses the antimeridian into rings on either side of it.

    This is what RFC 7946 (section 3.1.9) asks of GeoJSON. Arcs and polygons
    whose points lie on both sides of 180 degrees give longitudes that jump by
    almost 360 degrees, and a ring drawn through them wraps around the map.

    Each part runs along the antimeridian where it was cut, at longitude 180
    on the west side and -180 on the east side, and is not closed; parts west
    of the antimeridian come first. A point on the antimeridian counts as
    west: a ring that touches it from the west is not cut there, and a ring
    that crosses it and also touches it from the east is cut into parts that
    meet there.

    A ring that does not cross is the one part. A point whose longitude no
    step moved keeps its value; one moved by a whole turn is given on the
    side of its neighbours, so a ring through 179, -180 and 179 comes out with
    180 and does not wrap. A ring around a pole cannot be cut into parts, and
    neither can a ring that crosses itself where the cut would need it not to;
    both are returned as they were given.
    """
    return [part.points for part in split_ring_parts_at_antimeridian(points)]


def split_line_at_antimeridian(points: Sequence[LatLng]) -> list[list[LatLng]]:
    """Cut a line that crosses the antimeridian into lines on either side of it.

    The line counterpart of `split_ring_at_antimeridian`: each part ends at
    longitude 180 or starts at -180 where it was cut. A line that does not
    cross the antimeridian is the one part.
    """
    line = _continuous(points, closed=False) if points else None
    if line is None:
        return [list(points)]
    if not any(line.east):
        return [line.unmoved()]
    parts: list[list[LatLng]] = [[]]
    for i, east in enumerate(line.east):
        if i and line.east[i - 1] != east:
            lat = line.crossing(i - 1, i)[0]
            _append(parts[-1], (lat, _cut_lng(not east)))
            parts.append([(lat, _cut_lng(east))])
        _append(parts[-1], line.vertex(i, east))
    return [part for part in parts if len(part) >= 2]


__all__ = [
    "ANTIMERIDIAN",
    "ARC_STEP_DEGREES",
    "CIRCLE_POINTS",
    "LatLng",
    "RingPart",
    "circle_to_points",
    "interpolate_arc",
    "interpolate_arc_segment",
    "polygon_to_points",
    "segment_to_points",
    "split_line_at_antimeridian",
    "split_ring_at_antimeridian",
    "split_ring_parts_at_antimeridian",
]
