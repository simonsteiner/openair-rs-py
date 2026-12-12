"""Cut a shape that crosses the antimeridian into parts that each stay on one side.

A shape that crosses the antimeridian (180 degrees of longitude) has points on
both sides of it, and drawn on a flat map its ring spans the whole world. RFC
7946 (section 3.1.9) asks GeoJSON to cut it there, and KML is cut the same way.
`split_ring_at_antimeridian` and `split_line_at_antimeridian` do the cut;
`split_ring_parts_at_antimeridian` also says which edges of each part run along
the cut, where KML draws no wall. `openair.geometry` re-exports all three.

Points are ``(lat, lng)`` tuples in decimal degrees.
"""

import math
from collections.abc import Sequence
from typing import NamedTuple

# Longitude of the antimeridian, where shapes are cut.
ANTIMERIDIAN = 180.0

LatLng = tuple[float, float]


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


def _join(
    first: _Chain, by_start: dict[int, _Chain], partners: dict[int, int]
) -> list[LatLng] | None:
    """Join a chain with the chains that close a part with it, along the cut.

    Returns None if a chain is missing, which happens to a ring that crosses
    itself.
    """
    points = list(first.points)
    target = partners[first.end]
    while target != first.start:
        chain = by_start.pop(target, None)
        if chain is None:
            return None
        for point in chain.points:
            _append(points, point)
        target = partners[chain.end]
    if len(points) > 1 and points[-1] == points[0]:
        points.pop()
    return points


def _join_side(
    chains: list[_Chain], partners: dict[int, int]
) -> list[list[LatLng]] | None:
    """Return the rings the chains on one side make, or None as `_join` does."""
    by_start = {chain.start: chain for chain in chains}
    rings = []
    while by_start:
        ring = _join(by_start.pop(next(iter(by_start))), by_start, partners)
        if ring is None:
            return None
        rings.append(ring)
    return rings


def _on_line(points: list[LatLng], i: int, line: float) -> bool:
    """Return whether edge ``i`` (to the next point, cyclically) lies on the line."""
    return points[i][1] == line and points[(i + 1) % len(points)][1] == line


def _touch(points: list[LatLng], line: float) -> tuple[int, int] | None:
    """Return an edge on the line and a vertex of the ring inside it, if any."""
    n = len(points)
    on_line = [j for j in range(n) if points[j][1] == line]
    for i in range(n):
        if not _on_line(points, i, line):
            continue
        low, high = sorted((points[i][0], points[(i + 1) % n][0]))
        for j in on_line:
            if low < points[j][0] < high:
                return i, j
    return None


def _cyclic(points: list[LatLng], start: int, stop: int) -> list[LatLng]:
    """Return the points from ``start`` to ``stop`` inclusive, wrapping round."""
    n = len(points)
    return [points[(start + k) % n] for k in range((stop - start) % n + 1)]


def _untouched(points: list[LatLng], line: float) -> list[list[LatLng]]:
    """Split a ring where it touches its own edge on the line.

    A ring whose vertex lies inside one of its edges on the antimeridian
    touches itself there, which GeoJSON viewers and validators reject; the two
    rings either side of the vertex meet there instead. Rings with no area,
    all of whose points lie on the line, are dropped.
    """
    touch = _touch(points, line)
    if touch is None:
        if len(points) < 3 or all(lng == line for _, lng in points):
            return []
        return [points]
    i, j = touch
    return _untouched(_cyclic(points, i + 1, j), line) + _untouched(
        _cyclic(points, j, i), line
    )


def _spans(rings: list[list[LatLng]], line: float) -> list[tuple[float, float]]:
    """Return the latitudes each edge on the line spans, as (low, high)."""
    spans = []
    for ring in rings:
        for i, (lat, _) in enumerate(ring):
            if _on_line(ring, i, line):
                end = ring[(i + 1) % len(ring)][0]
                spans.append((min(lat, end), max(lat, end)))
    return spans


def _stretches(
    start: float, end: float, other_side: list[tuple[float, float]]
) -> list[tuple[float, bool]]:
    """Return where an edge on the line from ``start`` to ``end`` changes.

    Each item is the latitude a stretch of the edge ends at and whether the
    other side has an edge along it, which makes the stretch a cut.
    """
    breaks = {lat for span in other_side for lat in span}
    inner = sorted(
        (b for b in breaks if min(start, end) < b < max(start, end)),
        reverse=end < start,
    )
    stretches: list[tuple[float, bool]] = []
    previous = start
    for stop in [*inner, end]:
        middle = (previous + stop) / 2
        cut = any(low < middle < high for low, high in other_side)
        if stretches and stretches[-1][1] == cut:
            stretches.pop()
        stretches.append((stop, cut))
        previous = stop
    return stretches


def _with_cut_edges(
    points: list[LatLng], line: float, other_side: list[tuple[float, float]]
) -> RingPart:
    """Return a ring with the edges where the other side meets it marked as cut.

    An edge on the antimeridian is a cut where the ring goes on across it,
    which is where the other side has an edge too; elsewhere it is a real edge
    of the ring. An edge that is both is split where it changes.
    """
    out: list[LatLng] = []
    cut_edges = set()
    for i, point in enumerate(points):
        out.append(point)
        if not _on_line(points, i, line):
            continue
        end = points[(i + 1) % len(points)][0]
        stretches = _stretches(point[0], end, other_side)
        for k, (stop, cut) in enumerate(stretches):
            if cut:
                cut_edges.add(len(out) - 1)
            if k < len(stretches) - 1:
                out.append((stop, line))
    return RingPart(out, frozenset(cut_edges))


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
    sides = []
    for east in (False, True):
        rings = _join_side([c for c in chains if c.east == east], partners)
        if rings is None:
            return [RingPart(list(points), frozenset())]  # crosses itself
        line = _cut_lng(east)
        sides.append([piece for r in rings for piece in _untouched(r, line)])
    spans = [_spans(sides[0], ANTIMERIDIAN), _spans(sides[1], -ANTIMERIDIAN)]
    return [
        _with_cut_edges(r, _cut_lng(bool(side)), spans[1 - side])
        for side in (0, 1)
        for r in sides[side]
    ]


def split_ring_at_antimeridian(points: Sequence[LatLng]) -> list[list[LatLng]]:
    """Cut a ring that crosses the antimeridian into rings on either side of it.

    This is what RFC 7946 (section 3.1.9) asks of GeoJSON. Arcs and polygons
    whose points lie on both sides of 180 degrees give longitudes that jump by
    almost 360 degrees, and a ring drawn through them wraps around the map.

    Each part runs along the antimeridian where it was cut, at longitude 180
    on the west side and -180 on the east side, and is not closed; parts west
    of the antimeridian come first. A ring that only touches the antimeridian
    is not cut. A ring that crosses it is also cut where it touches it, from
    either side, into parts that meet there, so no part touches itself.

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
    "LatLng",
    "RingPart",
    "split_line_at_antimeridian",
    "split_ring_at_antimeridian",
    "split_ring_parts_at_antimeridian",
]
