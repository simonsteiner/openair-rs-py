"""Tests for the typed model, the display class, colours and unit conversions.

Ported from the test suites of xctsk-viewer and airspace-viewer, which carried
their own copies of this code.
"""

import ast
import re
import sys
from collections import Counter
from pathlib import Path

import pytest

import openair
from openair.colors import (
    AIRSPACE_COLORS,
    DEFAULT_COLOR,
    LINE_OBSTACLE_COLOR,
    get_airspace_color,
)
from openair.model import (
    Airspace,
    Altitude,
    AltitudeType,
    Arc,
    ArcSegment,
    CircleGeometry,
    Point,
    PolygonGeometry,
    altitude_to_numeric,
    altitude_to_text,
    convert_raw_airspace,
    display_class,
)
from openair.types import Airspace as RawAirspace
from openair.units import feet_to_meters, nautical_miles_to_meters

FIXTURES = Path(__file__).parent / "fixtures"
EXAMPLE_DATA = Path(__file__).resolve().parents[2] / "example_data"

ARCS = """\
AC R
AN ARCS
AL GND
AH 2500ft AMSL
DP 48:36:33 N 006:06:24 E
V X=48:36:05 N 006:03:28 E
V D=-
DB 48:35:09 N 006:06:08 E, 48:36:33 N 006:06:24 E
V D=+
DA 2,90,180
"""


class TestAltitude:
    def test_to_text(self) -> None:
        assert Altitude(AltitudeType.GND).to_text() == "GND"
        assert Altitude(AltitudeType.UNLIMITED).to_text() == "Unlimited"
        assert Altitude(AltitudeType.FLIGHT_LEVEL, 75).to_text() == "FL 75"
        # feet become whole metres, truncated
        assert Altitude(AltitudeType.FEET_AMSL, 5000).to_text() == "1524 m AMSL"
        assert Altitude(AltitudeType.FEET_AGL, 1000).to_text() == "304 m AGL"

    def test_to_text_without_a_number_is_zero(self) -> None:
        assert Altitude(AltitudeType.FEET_AMSL).to_text() == "0 m AMSL"
        assert Altitude(AltitudeType.FEET_AGL, "abc").to_text() == "0 m AGL"

    def test_text_accepts_objects_and_dicts(self) -> None:
        assert altitude_to_text(Altitude(AltitudeType.GND)) == "GND"
        assert altitude_to_text({"type": "FeetAmsl", "val": 5000}) == "1524 m AMSL"
        assert altitude_to_text({"type": "Bogus"}) == "?(None)"
        assert altitude_to_text("FL 95") == "FL 95"

    def test_numeric_resolves_meters_and_reference(self) -> None:
        assert altitude_to_numeric(Altitude(AltitudeType.GND)) == {
            "meters": 0.0,
            "ref": "AGL",
        }
        assert altitude_to_numeric({"type": "FeetAmsl", "val": 5000}) == {
            "meters": 1524.0,
            "ref": "AMSL",
        }
        assert altitude_to_numeric({"type": "FeetAgl", "val": 1000}) == {
            "meters": 304.8,
            "ref": "AGL",
        }
        assert altitude_to_numeric({"type": "FlightLevel", "val": 95}) == {
            "meters": 2895.6,
            "ref": "FL",
        }

    def test_numeric_keeps_unknown_distinct_from_unlimited(self) -> None:
        assert altitude_to_numeric(Altitude(AltitudeType.UNLIMITED)) == {
            "meters": None,
            "ref": "UNLIMITED",
        }
        # A value that is not a number must not collapse to sea or ground level.
        assert altitude_to_numeric({"type": "FeetAmsl", "val": "abc"}) == {
            "meters": None,
            "ref": "AMSL",
        }
        assert altitude_to_numeric({"type": "FeetAgl"}) == {
            "meters": None,
            "ref": "AGL",
        }
        assert altitude_to_numeric({"type": "FlightLevel"}) == {
            "meters": None,
            "ref": "FL",
        }
        unknown = {"meters": None, "ref": "UNKNOWN"}
        assert altitude_to_numeric({"type": "Other", "val": "4500.0.5FT"}) == unknown
        assert altitude_to_numeric({"type": "Bogus"}) == unknown
        assert altitude_to_numeric("not an altitude") == unknown


class TestDisplayClass:
    @pytest.mark.parametrize(
        ("ac", "ay", "expected"),
        [
            # standard classes are unchanged
            ("A", None, "A"),
            ("D", None, "D"),
            ("CTR", None, "CTR"),
            # legacy classes get the names openair-rs-py 0.1.x returned
            ("R", None, "Restricted"),
            ("Q", None, "Danger"),
            ("P", None, "Prohibited"),
            ("GP", None, "GliderProhibited"),
            ("W", None, "WaveWindow"),
            ("FFVL", None, "Ffvl"),
            ("NOTAM ref", None, "NotamRef"),
            # the type does not override a real class
            ("D", "CTR", "D"),
            ("D", "TMA", "D"),
            ("R", "RTBA", "Restricted"),
            # an unclassified airspace is shown by its type
            ("UNC", "R", "Restricted"),
            ("UNC", "CTR", "CTR"),
            ("UNC", "TMA", "TMA"),
            ("UNC", "FIS", "FIS"),
            ("UNC", "NONE", "UNC"),
            ("UNC", None, "UNC"),
            # tokens nobody maps pass through
            ("XYZ", None, "XYZ"),
            ("FOO", None, "FOO"),
        ],
    )
    def test_display_class(self, ac: str, ay: str | None, expected: str) -> None:
        assert display_class(ac, ay) == expected

    @pytest.mark.parametrize("legacy", ["CTR", "R", "Q", "P", "GP", "W", "RMZ", "TMZ"])
    def test_normalization_does_not_change_the_display_class(self, legacy: str) -> None:
        text = (
            f"AC {legacy}\nAN X\nAL GND\nAH FL 95\nV X=46:00:00 N 008:00:00 E\nDC 1\n"
        )
        [raw] = openair.parse_string(text)
        [normalized] = openair.parse_string(text, normalize_legacy_classes=True)
        assert normalized["class"] == "UNC"
        assert (
            convert_raw_airspace(normalized).airspace_class
            == convert_raw_airspace(raw).airspace_class
        )

    def test_every_coloured_class_is_reachable_from_a_token(self) -> None:
        # a colour keyed by a name no token maps to would never be used
        tokens = ("A", "B", "C", "D", "E", "CTR", "R", "Q", "P", "GP", "W")
        assert set(AIRSPACE_COLORS) <= {display_class(token) for token in tokens}

    def test_colours(self) -> None:
        assert get_airspace_color("Restricted") == "#ffc107"
        assert get_airspace_color("Danger") == "#4caf50"
        assert get_airspace_color("Prohibited") == "#ff5722"
        assert get_airspace_color("CTR") == "#f44336"
        assert get_airspace_color("D") == "#9c27b0"
        assert get_airspace_color("FOO") == DEFAULT_COLOR == "#999999"

    def test_every_colour_is_lower_case(self) -> None:
        # one spelling, so the GeoJSON "color" property compares as text
        colours = [*AIRSPACE_COLORS.values(), DEFAULT_COLOR, LINE_OBSTACLE_COLOR]
        assert all(re.fullmatch("#[0-9a-f]{6}", colour) for colour in colours)


class TestConvertRawAirspace:
    def test_polygon(self) -> None:
        raw: RawAirspace = {
            "name": "TEST CTR",
            "class": "D",
            "lowerBound": {"type": "Gnd"},
            "upperBound": {"type": "FeetAmsl", "val": 5000},
            "geom": {
                "type": "Polygon",
                "segments": [
                    {"type": "Point", "lat": 46.9, "lng": 8.4},
                    {"type": "Point", "lat": 46.95, "lng": 8.5},
                    {"type": "Point", "lat": 46.8, "lng": 8.45},
                ],
            },
        }
        airspace = convert_raw_airspace(raw)
        assert isinstance(airspace, Airspace)
        assert airspace.name == "TEST CTR"
        assert airspace.airspace_class == "D"
        assert isinstance(airspace.geom, PolygonGeometry)
        assert airspace.geom.segments[0] == Point(lat=46.9, lng=8.4)
        assert len(airspace.geom.segments) == 3
        assert airspace.upper_bound.to_text() == "1524 m AMSL"

    def test_circle_keeps_the_centerpoint_dict(self) -> None:
        raw: RawAirspace = {
            "name": "TEST CIRCLE",
            "class": "R",
            "lowerBound": {"type": "Gnd"},
            "upperBound": {"type": "FlightLevel", "val": 130},
            "geom": {
                "type": "Circle",
                "centerpoint": {"lat": 46.5, "lng": 8.2},
                "radius": 3.0,
            },
        }
        airspace = convert_raw_airspace(raw)
        assert isinstance(airspace.geom, CircleGeometry)
        assert airspace.geom.radius == 3.0
        assert airspace.geom.centerpoint == {"lat": 46.5, "lng": 8.2}

    def test_arcs_become_arc_and_arc_segment(self) -> None:
        [raw] = openair.parse_string(ARCS)
        geom = convert_raw_airspace(raw).geom
        assert isinstance(geom, PolygonGeometry)
        point, arc, arc_segment = geom.segments
        assert isinstance(point, Point)
        assert isinstance(arc, Arc)
        assert arc.direction == "CCW"
        assert arc.center is not None
        assert (arc.center.lat, arc.center.lng) == pytest.approx((48.60139, 6.05778))
        assert arc.end == point
        assert isinstance(arc_segment, ArcSegment)
        assert arc_segment.direction == "CW"
        assert arc_segment.center == arc.center
        assert (arc_segment.radius, arc_segment.start_angle, arc_segment.end_angle) == (
            2.0,
            90.0,
            180.0,
        )

    def test_missing_keys_get_defaults(self) -> None:
        airspace = convert_raw_airspace({"name": "X", "class": "E"})
        assert airspace.lower_bound == Altitude(AltitudeType.GND)
        assert airspace.upper_bound == Altitude(AltitudeType.GND)
        assert airspace.geom == PolygonGeometry()
        assert Airspace().upper_bound == Altitude(AltitudeType.UNLIMITED)

    def test_unknown_altitude_type_falls_back_to_other(self) -> None:
        raw = {"name": "X", "class": "E", "lowerBound": {"type": "Bogus", "val": 1}}
        assert convert_raw_airspace(raw).lower_bound.type == AltitudeType.OTHER

    def test_keeps_tokens_and_shows_display_class(self) -> None:
        raw: RawAirspace = {
            "name": "V2 DANGER",
            "class": "UNC",
            "type": "Q",
            "lowerBound": {"type": "Gnd"},
            "upperBound": {"type": "FlightLevel", "val": 95},
            "geom": {"type": "Polygon", "segments": []},
            "frequency": "123.450",
        }
        airspace = convert_raw_airspace(raw)
        assert airspace.class_ == "UNC"
        assert airspace.type_ == "Q"
        assert airspace.airspace_class == "Danger"

    def test_name_none(self) -> None:
        raw: RawAirspace = {
            "name": None,
            "class": "D",
            "lowerBound": {"type": "Gnd"},
            "upperBound": {"type": "Unlimited"},
            "geom": {"type": "Polygon", "segments": []},
        }
        assert convert_raw_airspace(raw).name is None


class TestParsedFiles:
    def test_classes_fixture(self) -> None:
        raw = openair.parse_file(FIXTURES / "classes.txt")
        airspaces = [convert_raw_airspace(r) for r in raw]
        assert [a.airspace_class for a in airspaces] == [
            "Restricted",
            "Danger",
            "CTR",
            "Restricted",
            "FOO",
            "D",
        ]
        assert [a.class_ for a in airspaces] == ["R", "Q", "CTR", "UNC", "FOO", "D"]
        # an airspace without "AN" has no name
        assert airspaces[-1].name is None

    def test_malformed_altitude_is_other_and_shown_verbatim(self) -> None:
        raw = openair.parse_file(FIXTURES / "classes.txt")
        upper_bound = convert_raw_airspace(raw[2]).upper_bound
        assert upper_bound.type == AltitudeType.OTHER
        assert upper_bound.to_text() == "?(4500.0.5FT)"

    def test_circle_centerpoint(self) -> None:
        raw = openair.parse_file(FIXTURES / "classes.txt")
        geom = convert_raw_airspace(raw[0]).geom
        assert isinstance(geom, CircleGeometry)
        assert geom.centerpoint == {"lat": 46.0, "lng": 8.0}

    def test_switzerland_display_classes(self) -> None:
        # the names (and so the colours) openair-rs-py 0.1.x produced for this file
        raw = openair.parse_file(EXAMPLE_DATA / "Switzerland.txt")
        assert Counter(convert_raw_airspace(r).airspace_class for r in raw) == {
            "C": 35,
            "CTR": 2,
            "D": 73,
            "Danger": 30,
            "E": 10,
            "Prohibited": 162,
            "Restricted": 22,
        }

    @pytest.mark.parametrize(
        "path", sorted(EXAMPLE_DATA.glob("*.txt")), ids=lambda p: p.name
    )
    def test_every_example_converts(self, path: Path) -> None:
        raw = openair.parse_file(path)
        assert raw
        for r in raw:
            convert_raw_airspace(r)


def test_units() -> None:
    assert feet_to_meters(1) == pytest.approx(0.3048)
    assert feet_to_meters(1000) == pytest.approx(304.8)
    assert nautical_miles_to_meters(1) == pytest.approx(1852)


@pytest.mark.parametrize(
    "module", ["model", "geometry", "geojson", "kml", "colors", "units"]
)
def test_export_module_imports_only_the_standard_library(module: str) -> None:
    # the export adds no dependency: no simplekml, no shapely
    source = Path(openair.__file__).parent / f"{module}.py"
    imported: set[str] = set()
    for node in ast.walk(ast.parse(source.read_text(encoding="utf-8"))):
        if isinstance(node, ast.Import):
            imported.update(alias.name.split(".")[0] for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module and not node.level:
            imported.add(node.module.split(".")[0])
    assert imported <= sys.stdlib_module_names | {"openair"}
