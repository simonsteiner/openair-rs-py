"""Tests for turning arcs, polygons and circles into points."""

import math

import pytest

from openair.geometry import (
    CIRCLE_POINTS,
    LatLng,
    RingPart,
    circle_to_points,
    interpolate_arc,
    interpolate_arc_segment,
    polygon_to_points,
    segment_to_points,
    split_line_at_antimeridian,
    split_ring_at_antimeridian,
    split_ring_parts_at_antimeridian,
)
from openair.model import Arc, ArcSegment, CircleGeometry, Point, PolygonGeometry

CENTER = Point(lat=46.0, lng=8.0)
NM = 1852.0


def distance_m(a: LatLng, b: LatLng) -> float:
    """Haversine distance, computed here so the tests do not reuse the module's."""
    phi1, phi2 = math.radians(a[0]), math.radians(b[0])
    half_chord = (
        math.sin((phi2 - phi1) / 2) ** 2
        + math.cos(phi1) * math.cos(phi2) * math.sin(math.radians(b[1] - a[1]) / 2) ** 2
    )
    return 2 * 6371000.0 * math.asin(math.sqrt(half_chord))


def from_center(points: list[LatLng]) -> list[float]:
    return [distance_m((CENTER.lat, CENTER.lng), point) for point in points]


class TestArcSegment:
    def test_quarter_clockwise(self) -> None:
        segment = ArcSegment(center=CENTER, radius=2.0, start_angle=0, end_angle=90)
        points = interpolate_arc_segment(segment)
        # one point every 5 degrees, both ends included
        assert len(points) == 19
        assert from_center(points) == pytest.approx([2 * NM] * 19, abs=0.01)
        north, east = points[0], points[-1]
        assert north[1] == pytest.approx(CENTER.lng)
        assert north[0] > CENTER.lat
        assert east[0] == pytest.approx(CENTER.lat, abs=1e-4)
        assert east[1] > CENTER.lng
        # clockwise from north goes through north-east
        assert points[9][0] > CENTER.lat
        assert points[9][1] > CENTER.lng

    def test_counterclockwise_takes_the_other_way_round(self) -> None:
        segment = ArcSegment(
            center=CENTER, radius=2.0, start_angle=0, end_angle=90, direction="CCW"
        )
        points = interpolate_arc_segment(segment)
        assert len(points) == 55  # 270 degrees
        # counterclockwise from north goes through north-west
        assert points[9][0] > CENTER.lat
        assert points[9][1] < CENTER.lng

    def test_the_record_token_for_counterclockwise(self) -> None:
        ccw = ArcSegment(center=CENTER, radius=1, end_angle=90, direction="CCW")
        minus = ArcSegment(center=CENTER, radius=1, end_angle=90, direction="-")
        assert interpolate_arc_segment(minus) == interpolate_arc_segment(ccw)

    def test_zero_sweep_is_a_full_circle(self) -> None:
        segment = ArcSegment(center=CENTER, radius=1.0, start_angle=45, end_angle=45)
        points = interpolate_arc_segment(segment)
        assert len(points) == 73
        assert points[0] == pytest.approx(points[-1])

    def test_short_arc_still_has_a_point_in_between(self) -> None:
        segment = ArcSegment(center=CENTER, radius=1.0, start_angle=10, end_angle=12)
        assert len(interpolate_arc_segment(segment)) == 3

    def test_without_centre(self) -> None:
        assert interpolate_arc_segment(ArcSegment(radius=1.0, end_angle=90)) == []


class TestArc:
    def arc(self, direction: str = "CW") -> Arc:
        """Return the arc from 3 NM north of the centre to 3 NM east of it."""
        quarter = ArcSegment(center=CENTER, radius=3.0, start_angle=0, end_angle=90)
        north, *_, east = interpolate_arc_segment(quarter)
        return Arc(
            center=CENTER,
            start=Point(lat=north[0], lng=north[1]),
            end=Point(lat=east[0], lng=east[1]),
            direction=direction,
        )

    def test_keeps_the_exact_ends_and_the_radius(self) -> None:
        arc = self.arc()
        assert arc.start is not None
        assert arc.end is not None
        points = interpolate_arc(arc)
        # the sweep comes from computed bearings, so it may round up one step
        assert len(points) in (19, 20)
        assert points[0] == (arc.start.lat, arc.start.lng)
        assert points[-1] == (arc.end.lat, arc.end.lng)
        assert from_center(points) == pytest.approx([3 * NM] * len(points), abs=0.01)

    def test_counterclockwise(self) -> None:
        points = interpolate_arc(self.arc("CCW"))
        assert len(points) in (55, 56)  # 270 degrees
        assert points[9][1] < CENTER.lng

    def test_radius_is_blended_when_the_ends_disagree(self) -> None:
        arc = self.arc()
        assert arc.end is not None
        # move the end 10 % further out along its bearing
        arc.end = Point(
            lat=arc.end.lat, lng=CENTER.lng + (arc.end.lng - CENTER.lng) * 1.1
        )
        distances = from_center(interpolate_arc(arc))
        assert distances == sorted(distances)
        assert distances[0] == pytest.approx(3 * NM, abs=0.01)
        assert distances[-1] == pytest.approx(3.3 * NM, rel=1e-3)

    def test_incomplete_arc_has_no_points(self) -> None:
        assert interpolate_arc(Arc(center=CENTER, start=Point(46.1, 8.0))) == []
        assert interpolate_arc(Arc()) == []


class TestPolygon:
    def test_segment_to_points(self) -> None:
        assert segment_to_points(Point(lat=46.5, lng=8.5)) == [(46.5, 8.5)]
        assert segment_to_points("not a segment") == []

    def test_points_in_order_and_not_closed(self) -> None:
        geom = PolygonGeometry(
            segments=[Point(46.0, 8.0), Point(46.1, 8.0), Point(46.1, 8.1)]
        )
        assert polygon_to_points(geom) == [(46.0, 8.0), (46.1, 8.0), (46.1, 8.1)]
        assert polygon_to_points(PolygonGeometry()) == []

    def test_a_point_repeating_the_one_before_is_dropped(self) -> None:
        arc = TestArc().arc()
        assert arc.start is not None
        assert arc.end is not None
        # the DP record before a DB record usually repeats the start of the arc
        geom = PolygonGeometry(
            segments=[Point(46.0, 8.0), arc.start, arc, arc.end, Point(46.0, 8.0)]
        )
        points = polygon_to_points(geom)
        assert len(points) == 1 + len(interpolate_arc(arc))
        assert all(a != b for a, b in zip(points, points[1:], strict=False))
        # the closing point repeats the first, so it goes too
        assert points[0] != points[-1]

    def test_polygon_closed_back_to_its_start_is_two_points(self) -> None:
        geom = PolygonGeometry(
            segments=[Point(46.0, 8.0), Point(46.1, 8.1), Point(46.0, 8.0)]
        )
        assert polygon_to_points(geom) == [(46.0, 8.0), (46.1, 8.1)]


class TestCircle:
    def test_ring_of_points_starting_north(self) -> None:
        geom = CircleGeometry(centerpoint={"lat": 46.0, "lng": 8.0}, radius=3.0)
        points = circle_to_points(geom)
        assert len(points) == CIRCLE_POINTS == 36
        assert points[0] == pytest.approx((46.0 + 3 * NM / 111320, 8.0))
        # the flat projection is within half a percent of the radius
        assert from_center(points) == pytest.approx([3 * NM] * 36, rel=5e-3)
        east = points[9]
        assert east[0] == pytest.approx(46.0)
        assert east[1] > 8.0

    def test_centre_forms(self) -> None:
        as_dict = CircleGeometry(centerpoint={"lat": 46.0, "lng": 8.0}, radius=1.0)
        as_list = CircleGeometry(centerpoint=[46.0, 8.0], radius=1.0)
        as_tuple = CircleGeometry(centerpoint=(46.0, 8.0), radius=1.0)
        assert circle_to_points(as_list) == circle_to_points(as_dict)
        assert circle_to_points(as_tuple) == circle_to_points(as_dict)

    @pytest.mark.parametrize(
        "geom",
        [
            CircleGeometry(radius=1.0),
            CircleGeometry(centerpoint={"lat": 46.0, "lng": 8.0}),
            CircleGeometry(centerpoint={"lat": 46.0, "lng": 8.0}, radius=-1.0),
            CircleGeometry(centerpoint={"lat": 46.0, "lng": 8.0}, radius=math.nan),
            CircleGeometry(centerpoint={"lat": 46.0}, radius=1.0),  # type: ignore[arg-type]
            CircleGeometry(centerpoint=[46.0], radius=1.0),
            CircleGeometry(centerpoint=["46", "8"], radius=1.0),  # type: ignore[list-item]
        ],
    )
    def test_circle_that_cannot_be_drawn_has_no_points(
        self, geom: CircleGeometry
    ) -> None:
        assert circle_to_points(geom) == []


def span(part: list[LatLng]) -> float:
    longitudes = [lng for _, lng in part]
    return max(longitudes) - min(longitudes)


class TestAntimeridian:
    """Shapes that cross 180 degrees of longitude are cut into parts."""

    def test_arc_segment_is_cut_into_a_part_on_each_side(self) -> None:
        # V X=17:00:00 S 179:59:00 E, DA 5,0,180: folded, its longitudes ran
        # from -179.994 to 179.998 and the ring spanned the map
        center = Point(lat=-17.0, lng=179 + 59 / 60)
        segment = ArcSegment(center=center, radius=5.0, start_angle=0, end_angle=180)
        points = interpolate_arc_segment(segment)
        assert all(-180.0 <= lng < 180.0 for _, lng in points)
        west, east = split_ring_at_antimeridian(points)
        assert max(lng for _, lng in west) == 180.0
        assert min(lng for _, lng in east) == -180.0
        assert all(lng > 179.9 for _, lng in west)
        assert all(lng < -179.9 for _, lng in east)
        # every arc point is in one part, plus two crossings in each
        assert len(west) + len(east) == len(points) + 4

    def test_polygon_with_points_on_both_sides(self) -> None:
        # each part keeps the direction of the ring, here clockwise
        ring = [(-10.0, 179.0), (-10.0, -179.0), (-11.0, -179.0), (-11.0, 179.0)]
        assert split_ring_at_antimeridian(ring) == [
            [(-11.0, 180.0), (-11.0, 179.0), (-10.0, 179.0), (-10.0, 180.0)],
            [(-10.0, -180.0), (-10.0, -179.0), (-11.0, -179.0), (-11.0, -180.0)],
        ]

    def test_crossing_points_lie_on_the_edges_they_cut(self) -> None:
        ring = [(0.0, 179.0), (2.0, -179.0), (-2.0, -179.0)]
        west, east = split_ring_at_antimeridian(ring)
        assert (1.0, 180.0) in west
        assert (-1.0, 180.0) in west
        assert (1.0, -180.0) in east
        assert (-1.0, -180.0) in east

    def test_circle_past_180_is_cut_and_folded(self) -> None:
        geom = CircleGeometry(centerpoint={"lat": -17.0, "lng": 179.99}, radius=5.0)
        points = circle_to_points(geom)
        assert max(lng for _, lng in points) > 180.0  # not folded by itself
        parts = split_ring_at_antimeridian(points)
        assert len(parts) == 2
        for part in parts:
            assert all(-180.0 <= lng <= 180.0 for _, lng in part)
            assert span(part) < 0.2

    def test_concave_ring_is_cut_into_three(self) -> None:
        # a U whose arms reach east across the antimeridian: the base stays
        # west, and each arm leaves a part of its own east
        u_shape = [
            (0.0, 179.0),
            (0.0, -179.0),
            (1.0, -179.0),
            (1.0, 179.5),
            (2.0, 179.5),
            (2.0, -179.0),
            (3.0, -179.0),
            (3.0, 179.0),
        ]
        west, *east = split_ring_at_antimeridian(u_shape)
        assert sorted(west) == sorted(
            [(0.0, 179.0), (0.0, 180.0), (1.0, 180.0), (1.0, 179.5),
             (2.0, 179.5), (2.0, 180.0), (3.0, 180.0), (3.0, 179.0)]
        )  # fmt: skip
        assert sorted(map(sorted, east)) == [
            [(0.0, -180.0), (0.0, -179.0), (1.0, -180.0), (1.0, -179.0)],
            [(2.0, -180.0), (2.0, -179.0), (3.0, -180.0), (3.0, -179.0)],
        ]

    def test_ring_that_does_not_cross_is_unchanged(self) -> None:
        ring = [(46.0, 8.0), (46.1, -0.0), (46.1, 8.1)]
        [part] = split_ring_at_antimeridian(ring)
        assert part == ring
        assert math.copysign(1.0, part[1][1]) == -1.0  # -0.0 stays -0.0

    def test_ring_touching_180_from_the_west_is_not_cut(self) -> None:
        ring = [(0.0, 179.0), (1.0, 180.0), (2.0, 179.0)]
        assert split_ring_at_antimeridian(ring) == [ring]
        ring = [(0.0, -179.0), (1.0, -180.0), (2.0, -179.0)]
        assert split_ring_at_antimeridian(ring) == [ring]

    def test_ring_touching_180_from_the_east_is_cut_where_it_touches(self) -> None:
        # a point on 180 counts as west: the west part keeps it on its edge and
        # the east side is two parts meeting there; once this fell back to the
        # whole ring, which spans the map
        ring = [
            (0.0, 175.0),
            (10.0, 175.0),
            (10.0, -175.0),
            (5.0, 180.0),
            (0.0, -175.0),
        ]
        assert split_ring_parts_at_antimeridian(ring) == [
            RingPart([(0.0, 180.0), (0.0, 175.0), (10.0, 175.0), (10.0, 180.0), (5.0, 180.0)], frozenset({3, 4})),
            RingPart([(10.0, -180.0), (10.0, -175.0), (5.0, -180.0)], frozenset({2})),
            RingPart([(5.0, -180.0), (0.0, -175.0), (0.0, -180.0)], frozenset({2})),
        ]  # fmt: skip

    def test_ring_touching_180_from_the_west_is_cut_where_it_touches(self) -> None:
        # as one part the west side would run along 180 from 0 to 10 degrees
        # north through its own point (5, 180), touching itself there
        ring = [
            (5.0, 180.0),
            (0.0, 175.0),
            (0.0, -175.0),
            (10.0, -175.0),
            (10.0, 175.0),
        ]
        assert split_ring_parts_at_antimeridian(ring) == [
            RingPart([(10.0, 180.0), (10.0, 175.0), (5.0, 180.0)], frozenset({2})),
            RingPart([(5.0, 180.0), (0.0, 175.0), (0.0, 180.0)], frozenset({2})),
            RingPart([(0.0, -180.0), (0.0, -175.0), (10.0, -175.0), (10.0, -180.0)], frozenset({3})),
        ]  # fmt: skip

    def test_notch_from_the_west_on_180_is_a_wall_of_the_east_part(self) -> None:
        # the notch's edge from 3 to 7 degrees north runs along 180 with the
        # ring east of it: the west side is two parts, and the east part's
        # edge along 180 is cut from 0 to 3 and 7 to 10 and real in between
        ring = [
            (0.0, 175.0), (3.0, 175.0), (3.0, 180.0), (7.0, 180.0),
            (7.0, 175.0), (10.0, 175.0), (10.0, -175.0), (0.0, -175.0),
        ]  # fmt: skip
        assert split_ring_parts_at_antimeridian(ring) == [
            RingPart([(0.0, 180.0), (0.0, 175.0), (3.0, 175.0), (3.0, 180.0)], frozenset({3})),
            RingPart([(7.0, 180.0), (7.0, 175.0), (10.0, 175.0), (10.0, 180.0)], frozenset({3})),
            RingPart(
                [(10.0, -180.0), (10.0, -175.0), (0.0, -175.0), (0.0, -180.0), (3.0, -180.0), (7.0, -180.0)],
                frozenset({3, 5}),
            ),
        ]  # fmt: skip

    def test_crossings_at_one_point_pair_by_slope(self) -> None:
        # two edges cross at the point (0.233023, 180); rounding put one of
        # them a hair lower, and pairing by latitude alone joined the wrong
        # chains and gave up. The west side also touches 180 at
        # (-0.079931, 180), so it is two parts meeting there
        ring = [
            (0.508293, -179.3767011099627), (0.233023, -180.0),
            (-1.256338, -179.98648021697818), (-1.656379, -180.0),
            (-0.293157, 179.6845124970705), (-0.079931, -180.0),
            (0.304259, 178.2030745718289), (0.845788, 179.79558214779013),
        ]  # fmt: skip
        parts = split_ring_at_antimeridian(ring)
        assert len(parts) == 4
        assert all(span(part) < 2.0 for part in parts)

    def test_cut_edges_are_only_the_cut(self) -> None:
        # the notch's edge from 7 to 3 degrees north runs along 180 but is a
        # boundary of the ring, so it is not a cut edge
        notch = [
            (0.0, 175.0), (10.0, 175.0), (10.0, -175.0), (7.0, -175.0),
            (7.0, 180.0), (3.0, 180.0), (3.0, -175.0), (0.0, -175.0),
        ]  # fmt: skip
        west, *east = split_ring_parts_at_antimeridian(notch)
        assert west.points == [
            (0.0, 180.0), (0.0, 175.0), (10.0, 175.0), (10.0, 180.0), (7.0, 180.0), (3.0, 180.0)
        ]  # fmt: skip
        assert west.cut_edges == {3, 5}
        assert [part.cut_edges for part in east] == [{3}, {3}]

    def test_edge_on_180_with_the_ring_east_of_it_is_not_cut(self) -> None:
        # the edge from 8 to 5 degrees north runs along 180 with the ring east
        # of it: the east part's edge there is a boundary, the one from 2 to 0
        # degrees north is the cut
        ring = [
            (0.0, 175.0), (0.0, -175.0), (10.0, -175.0), (8.0, -179.0),
            (8.0, 180.0), (5.0, 180.0), (2.0, -179.0), (2.0, 175.0),
        ]  # fmt: skip
        west, east = split_ring_parts_at_antimeridian(ring)
        assert west == RingPart(
            [(2.0, 180.0), (2.0, 175.0), (0.0, 175.0), (0.0, 180.0)], frozenset({3})
        )
        assert east.points == [
            (0.0, -180.0), (0.0, -175.0), (10.0, -175.0), (8.0, -179.0),
            (8.0, -180.0), (5.0, -180.0), (2.0, -179.0), (2.0, -180.0),
        ]  # fmt: skip
        assert east.cut_edges == {7}

    def test_point_moved_by_a_turn_is_given_on_its_neighbours_side(self) -> None:
        # kept as -180, the ring would run 179, -180, 179 and wrap the map
        assert split_ring_at_antimeridian([(0.0, 179.0), (1.0, -180.0), (2.0, 179.0)]) == [
            [(0.0, 179.0), (1.0, 180.0), (2.0, 179.0)]
        ]  # fmt: skip

    def test_ring_around_a_pole_is_left_as_it_is(self) -> None:
        ring = [(85.0, lng) for lng in (-180.0, -90.0, 0.0, 90.0)]
        assert split_ring_at_antimeridian(ring) == [ring]

    def test_line_is_cut_into_two(self) -> None:
        line = [(-10.0, 179.0), (-12.0, -179.0)]
        assert split_line_at_antimeridian(line) == [
            [(-10.0, 179.0), (-11.0, 180.0)],
            [(-11.0, -180.0), (-12.0, -179.0)],
        ]

    def test_line_that_does_not_cross_is_unchanged(self) -> None:
        line = [(-10.0, 179.0), (-12.0, 179.5)]
        assert split_line_at_antimeridian(line) == [line]
        line = [(-10.0, 180.0), (-12.0, -179.5)]  # starts on the antimeridian
        assert split_line_at_antimeridian(line) == [[(-10.0, -180.0), (-12.0, -179.5)]]
