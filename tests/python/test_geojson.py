"""Tests for the GeoJSON export.

Ported from the test suites of xctsk-viewer and airspace-viewer, which carried
their own copies of this code.
"""

import json
import logging
from pathlib import Path
from typing import Any

import pytest

import openair
from openair.geojson import convert_airspace_to_geojson
from openair.model import (
    Airspace,
    Altitude,
    AltitudeType,
    ArcSegment,
    CircleGeometry,
    Point,
    PolygonGeometry,
    convert_raw_airspace,
)

FIXTURES = Path(__file__).parent / "fixtures"
EXAMPLE_DATA = Path(__file__).resolve().parents[2] / "example_data"

TRIANGLE = [(46.9, 8.4), (46.95, 8.5), (46.8, 8.45)]


def polygon(points: list[tuple[float, float]]) -> PolygonGeometry:
    return PolygonGeometry(segments=[Point(lat=lat, lng=lng) for lat, lng in points])


def _signed_area(ring: list[list[float]]) -> float:
    """Return twice the signed area of a ring; positive is counterclockwise."""
    return sum(
        x1 * y2 - x2 * y1 for (x1, y1), (x2, y2) in zip(ring, ring[1:], strict=False)
    )


def features(airspaces: Any) -> list[dict[str, Any]]:
    collection = convert_airspace_to_geojson(airspaces)
    assert collection["type"] == "FeatureCollection"
    result: list[dict[str, Any]] = collection["features"]
    return result


def properties(airspaces: Any) -> list[dict[str, Any]]:
    return [feature["properties"] for feature in features(airspaces)]


class TestGeometry:
    def test_polygon_becomes_closed_polygon_feature(self) -> None:
        [feature] = features([Airspace(name="P", class_="D", geom=polygon(TRIANGLE))])
        assert feature["type"] == "Feature"
        assert feature["geometry"]["type"] == "Polygon"
        [ring] = feature["geometry"]["coordinates"]
        # the ring is closed, positions are [lng, lat], and the clockwise
        # triangle is turned counterclockwise as RFC 7946 asks
        assert ring == [[8.4, 46.9], [8.45, 46.8], [8.5, 46.95], [8.4, 46.9]]

    def test_polygon_closed_in_the_file_is_not_closed_twice(self) -> None:
        geom = polygon([*TRIANGLE, TRIANGLE[0]])
        [feature] = features([Airspace(name="P", class_="D", geom=geom)])
        assert len(feature["geometry"]["coordinates"][0]) == 4

    def test_counterclockwise_polygon_keeps_its_order(self) -> None:
        geom = polygon(TRIANGLE[::-1])
        [feature] = features([Airspace(name="P", class_="D", geom=geom)])
        [ring] = feature["geometry"]["coordinates"]
        assert ring == [[8.45, 46.8], [8.5, 46.95], [8.4, 46.9], [8.45, 46.8]]

    def test_polygon_closed_back_to_its_start_is_a_line(self) -> None:
        geom = polygon([TRIANGLE[0], TRIANGLE[1], TRIANGLE[0]])
        [feature] = features([Airspace(name="Cable", class_="Q", geom=geom)])
        assert feature["geometry"] == {
            "type": "LineString",
            "coordinates": [[8.4, 46.9], [8.5, 46.95]],
        }

    def test_two_point_polygon_becomes_linestring(self) -> None:
        cable = Airspace(name="Cable", class_="Q", geom=polygon(TRIANGLE[:2]))
        [feature] = features([cable])
        assert feature["geometry"] == {
            "type": "LineString",
            "coordinates": [[8.4, 46.9], [8.5, 46.95]],
        }
        assert feature["properties"]["geometryType"] == "line"
        assert feature["properties"]["color"] == "#ff0000"
        assert feature["properties"]["description"] == "Cable (Danger) - Line Obstacle"

    def test_circle_becomes_polygon_approximation(self) -> None:
        geom = CircleGeometry(centerpoint={"lat": 46.5, "lng": 8.2}, radius=3.0)
        [feature] = features([Airspace(name="C", class_="R", geom=geom)])
        assert feature["geometry"]["type"] == "Polygon"
        [ring] = feature["geometry"]["coordinates"]
        # 36 points around the circle plus the closing point
        assert len(ring) == 37
        assert ring[0] == ring[-1]
        assert "geometryType" not in feature["properties"]

    def test_circle_accepts_list_form_centerpoint(self) -> None:
        geom = CircleGeometry(centerpoint=[46.5, 8.2], radius=3.0)
        [feature] = features([Airspace(name="C", class_="R", geom=geom)])
        assert len(feature["geometry"]["coordinates"][0]) == 37

    def test_arcs_are_drawn(self) -> None:
        center = Point(lat=46.0, lng=8.0)
        geom = PolygonGeometry(
            segments=[
                center,
                ArcSegment(center=center, radius=2.0, start_angle=0, end_angle=90),
            ]
        )
        [feature] = features([Airspace(name="Sector", class_="D", geom=geom)])
        [ring] = feature["geometry"]["coordinates"]
        # the centre, 19 points along the quarter arc, and the closing point
        assert len(ring) == 21
        assert ring[0] == ring[-1] == [8.0, 46.0]

    def test_coordinates_are_rounded_to_7_decimals(self) -> None:
        # the same circle as the KML test: points near 0 on both axes
        geom = CircleGeometry(centerpoint={"lat": 0.0, "lng": 0.0}, radius=1.0)
        [feature] = features([Airspace(name="C", class_="R", geom=geom)])
        [ring] = feature["geometry"]["coordinates"]
        assert [0.0166367, 0.0] in ring
        assert all(value == round(value, 7) for position in ring for value in position)
        # a value rounded to zero is written 0.0, not -0.0
        assert "-0.0," not in json.dumps(ring)
        assert "-0.0]" not in json.dumps(ring)

    def test_parsed_arc_records(self) -> None:
        text = (
            "AC R\nAN ARC\nAL GND\nAH FL 95\n"
            "DP 46:00:00 N 008:00:00 E\n"
            "V X=46:00:00 N 008:00:00 E\nDA 2,0,90\n"
        )
        [feature] = features(openair.parse_string(text))
        assert len(feature["geometry"]["coordinates"][0]) == 21


class TestAntimeridian:
    """RFC 7946 section 3.1.9: a geometry that crosses 180 degrees is cut there."""

    # an arc around a centre one minute west of the antimeridian
    ARC = (
        "AC R\nAN Dateline\nAL GND\nAH FL 95\nV X=17:00:00 S 179:59:00 E\nDA 5,0,180\n"
    )

    def test_arc_across_180_becomes_multipolygon(self) -> None:
        [feature] = features(openair.parse_string(self.ARC))
        geometry = feature["geometry"]
        assert geometry["type"] == "MultiPolygon"
        west, east = geometry["coordinates"]
        for [ring] in (west, east):
            assert len(ring) >= 4
            assert ring[0] == ring[-1]
            assert _signed_area(ring) > 0
        assert all(179.9 < lng <= 180.0 for lng, _ in west[0])
        assert all(-180.0 <= lng < -179.9 for lng, _ in east[0])

    def test_polygon_with_points_on_both_sides(self) -> None:
        geom = polygon(
            [(-10.0, 179.0), (-10.0, -179.0), (-11.0, -179.0), (-11.0, 179.0)]
        )
        [feature] = features([Airspace(name="P", class_="D", geom=geom)])
        assert feature["geometry"] == {
            "type": "MultiPolygon",
            "coordinates": [
                [[[180.0, -11.0], [180.0, -10.0], [179.0, -10.0], [179.0, -11.0], [180.0, -11.0]]],
                [[[-180.0, -10.0], [-180.0, -11.0], [-179.0, -11.0], [-179.0, -10.0], [-180.0, -10.0]]],
            ],
        }  # fmt: skip

    def test_circle_across_180_becomes_multipolygon(self) -> None:
        geom = CircleGeometry(centerpoint={"lat": -17.0, "lng": 179.99}, radius=5.0)
        [feature] = features([Airspace(name="C", class_="R", geom=geom)])
        assert feature["geometry"]["type"] == "MultiPolygon"
        for [ring] in feature["geometry"]["coordinates"]:
            assert ring[0] == ring[-1]
            assert all(-180.0 <= lng <= 180.0 for lng, _ in ring)

    def test_line_obstacle_across_180_becomes_multilinestring(self) -> None:
        cable = Airspace(
            name="Cable", class_="Q", geom=polygon([(-10.0, 179.0), (-12.0, -179.0)])
        )
        [feature] = features([cable])
        assert feature["geometry"] == {
            "type": "MultiLineString",
            "coordinates": [
                [[179.0, -10.0], [180.0, -11.0]],
                [[-180.0, -11.0], [-179.0, -12.0]],
            ],
        }
        assert feature["properties"]["geometryType"] == "line"


class TestProperties:
    def test_colour_and_bounds(self) -> None:
        airspace = Airspace(
            name="P",
            class_="D",
            lower_bound=Altitude(AltitudeType.GND),
            upper_bound=Altitude(AltitudeType.FEET_AMSL, 5000),
            geom=polygon(TRIANGLE),
        )
        assert properties([airspace]) == [
            {
                "name": "P",
                "class": "D",
                "lowerBound": "GND",
                "upperBound": "1524 m AMSL",
                "lowerMeters": 0.0,
                "lowerRef": "AGL",
                "upperMeters": 1524.0,
                "upperRef": "AMSL",
                "description": "P (D)",
                "color": "#9c27b0",
            }
        ]

    def test_airspace_without_name(self) -> None:
        airspace = Airspace(name=None, class_="UNC", type_="R", geom=polygon(TRIANGLE))
        [props] = properties([airspace])
        assert props["name"] is None
        assert props["class"] == "Restricted"
        assert props["color"] == "#ffc107"
        assert props["description"] == "Unnamed airspace (Restricted)"

    def test_classes_fixture(self) -> None:
        props = {
            p["name"]: p
            for p in properties(openair.parse_file(FIXTURES / "classes.txt"))
        }
        assert props["Restricted Legacy"]["class"] == "Restricted"
        assert props["Restricted Legacy"]["color"] == "#ffc107"
        assert props["Danger Legacy"]["color"] == "#4caf50"
        assert props["Control Zone"]["color"] == "#f44336"
        assert props["Control Zone"]["upperBound"] == "?(4500.0.5FT)"
        assert props["Control Zone"]["upperMeters"] is None
        assert props["Control Zone"]["upperRef"] == "UNKNOWN"
        assert props["Restricted V2"]["class"] == "Restricted"
        assert props["Unknown Class"]["class"] == "FOO"
        assert props["Unknown Class"]["color"] == "#999999"
        assert props["Unknown Class"]["upperRef"] == "UNLIMITED"
        assert props[None]["class"] == "D"
        assert props[None]["lowerMeters"] == 304.8

    def test_openair_v2_tokens_fixture(self) -> None:
        # raw AC/AY tokens, an airspace without a name, an unknown class and a
        # malformed altitude all convert
        props = properties(openair.parse_file(FIXTURES / "openair_v2_tokens.txt"))
        assert [
            (p["name"], p["class"], p["color"], p["upperBound"]) for p in props
        ] == [
            ("LEGACY RESTRICTED", "Restricted", "#ffc107", "?(4500.0.5FT)"),
            ("V2 DANGER", "Danger", "#4caf50", "FL 95"),
            (None, "D", "#9c27b0", "1524 m AMSL"),
            ("UNKNOWN CLASS", "XYZ", "#999999", "914 m AMSL"),
        ]

    def test_dicts_adapted_from_another_source(self) -> None:
        # xctsk-viewer builds airspace dicts from an API instead of a file; they
        # get the same classes and colours as parsed ones
        def adapted(ac: str) -> dict[str, Any]:
            return {
                "name": f"FROM API {ac}",
                "class": ac,
                "lowerBound": {"type": "FlightLevel", "val": 65},
                "upperBound": {"type": "FeetAmsl", "val": 9500},
                "geom": {
                    "type": "Polygon",
                    "segments": [
                        {"type": "Point", "lat": lat, "lng": lng}
                        for lat, lng in TRIANGLE
                    ],
                },
            }

        props = properties([adapted("R"), adapted("P"), adapted("D")])
        assert [(p["class"], p["color"]) for p in props] == [
            ("Restricted", "#ffc107"),
            ("Prohibited", "#ff5722"),
            ("D", "#9c27b0"),
        ]


class TestCollection:
    def test_accepts_dicts_objects_and_a_mix(self) -> None:
        raw = openair.parse_file(FIXTURES / "classes.txt")
        typed = [convert_raw_airspace(r) for r in raw]
        from_dicts = convert_airspace_to_geojson(raw)
        assert convert_airspace_to_geojson(typed) == from_dicts
        assert convert_airspace_to_geojson([*raw[:3], *typed[3:]]) == from_dicts
        assert convert_airspace_to_geojson(iter(raw)) == from_dicts

    def test_airspace_with_nothing_to_draw_is_skipped_and_logged(
        self, caplog: pytest.LogCaptureFixture
    ) -> None:
        airspaces = [
            Airspace(name="Empty", class_="D", geom=PolygonGeometry()),
            Airspace(name="One point", class_="D", geom=polygon(TRIANGLE[:1])),
            Airspace(name="No radius", class_="D", geom=CircleGeometry()),
            Airspace(name="No geometry", class_="D"),
            Airspace(name="Fine", class_="D", geom=polygon(TRIANGLE)),
        ]
        with caplog.at_level(logging.WARNING, logger="openair.geojson"):
            names = [p["name"] for p in properties(airspaces)]
        assert names == ["Fine"]
        assert [r.getMessage() for r in caplog.records] == [
            f"Skipping airspace {name!r}: no geometry to draw"
            for name in ("Empty", "One point", "No radius", "No geometry")
        ]

    def test_one_bad_item_does_not_fail_the_rest(
        self, caplog: pytest.LogCaptureFixture
    ) -> None:
        fine = Airspace(name="Fine", class_="D", geom=polygon(TRIANGLE))
        with caplog.at_level(logging.WARNING, logger="openair.geojson"):
            names = [p["name"] for p in properties([object(), fine])]
        assert names == ["Fine"]
        assert "not convertible" in caplog.text

    def test_nothing_is_printed(self, capsys: pytest.CaptureFixture[str]) -> None:
        convert_airspace_to_geojson(openair.parse_file(FIXTURES / "classes.txt"))
        assert capsys.readouterr() == ("", "")

    @pytest.mark.parametrize(
        "path", sorted(EXAMPLE_DATA.glob("*.txt")), ids=lambda p: p.name
    )
    def test_every_example_converts_whole(self, path: Path) -> None:
        raw = openair.parse_file(path)
        collection = convert_airspace_to_geojson(raw)
        # every airspace in the example files has something to draw
        assert len(collection["features"]) == len(raw) > 0
        assert json.loads(json.dumps(collection)) == collection
        for feature in collection["features"]:
            geometry = feature["geometry"]
            if geometry["type"] == "Polygon":
                [ring] = geometry["coordinates"]
                assert ring[0] == ring[-1]
                assert len(ring) >= 4
                assert _signed_area(ring) > 0
            else:
                assert geometry["type"] == "LineString"
                assert len(geometry["coordinates"]) == 2
