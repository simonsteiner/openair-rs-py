"""Tests for the KML export.

airspace-viewer wrote its KML with simplekml; this module writes the same
solids without it.
"""

import logging
import re
import xml.etree.ElementTree as ET
from pathlib import Path
from typing import Any

import pytest

import openair
from openair.kml import UNLIMITED_ALTITUDE_M, convert_airspace_to_kml
from openair.model import (
    Airspace,
    Altitude,
    AltitudeType,
    CircleGeometry,
    Point,
    PolygonGeometry,
)

FIXTURES = Path(__file__).parent / "fixtures"
EXAMPLE_DATA = Path(__file__).resolve().parents[2] / "example_data"
NS = {"k": "http://www.opengis.net/kml/2.2"}

TRIANGLE = [(46.9, 8.4), (46.95, 8.5), (46.8, 8.45)]
GND = Altitude(AltitudeType.GND)


def polygon(points: list[tuple[float, float]]) -> PolygonGeometry:
    return PolygonGeometry(segments=[Point(lat=lat, lng=lng) for lat, lng in points])


def airspace(lower: Altitude, upper: Altitude, **fields: Any) -> Airspace:
    fields.setdefault("name", "X")
    fields.setdefault("class_", "D")
    fields.setdefault("geom", polygon(TRIANGLE))
    return Airspace(lower_bound=lower, upper_bound=upper, **fields)


def document(airspaces: Any) -> ET.Element:
    root = ET.fromstring(convert_airspace_to_kml(airspaces))
    assert root.tag == f"{{{NS['k']}}}kml"
    found = root.find("k:Document", NS)
    assert found is not None
    return found


def placemark(item: Airspace) -> ET.Element:
    [found] = document([item]).findall("k:Placemark", NS)
    return found


def positions(element: ET.Element) -> list[tuple[float, ...]]:
    text = element.findtext(".//k:coordinates", namespaces=NS)
    assert text
    return [tuple(float(n) for n in position.split(",")) for position in text.split()]


def color(doc: ET.Element, mark: ET.Element) -> str | None:
    """Return the colour of the style a placemark points to."""
    url = mark.findtext("k:styleUrl", namespaces=NS)
    assert url is not None
    assert url.startswith("#")
    [style] = [s for s in doc.findall("k:Style", NS) if s.get("id") == url[1:]]
    return style.findtext(".//k:color", namespaces=NS)


class TestSolid:
    def test_airspace_from_the_ground_is_one_extruded_polygon(self) -> None:
        mark = placemark(airspace(GND, Altitude(AltitudeType.FEET_AMSL, 5000)))
        assert mark.find("k:MultiGeometry", NS) is None
        [poly] = mark.findall("k:Polygon", NS)
        assert poly.findtext("k:extrude", namespaces=NS) == "1"
        assert poly.findtext("k:altitudeMode", namespaces=NS) == "absolute"
        # positions are lng,lat,metres and the ring is closed
        assert positions(poly) == [
            (8.4, 46.9, 1524.0),
            (8.5, 46.95, 1524.0),
            (8.45, 46.8, 1524.0),
            (8.4, 46.9, 1524.0),
        ]

    def test_zero_feet_above_ground_is_the_ground(self) -> None:
        upper = Altitude(AltitudeType.FEET_AGL, 1000)
        mark = placemark(airspace(Altitude(AltitudeType.FEET_AGL, 0), upper))
        [poly] = mark.findall("k:Polygon", NS)
        assert poly.findtext("k:extrude", namespaces=NS) == "1"
        assert poly.findtext("k:altitudeMode", namespaces=NS) == "relativeToGround"
        assert positions(poly)[0][2] == pytest.approx(304.8)

    def test_airspace_above_the_ground_has_faces_and_walls(self) -> None:
        lower = Altitude(AltitudeType.FEET_AMSL, 5000)
        mark = placemark(airspace(lower, Altitude(AltitudeType.FLIGHT_LEVEL, 95)))
        [solid] = mark.findall("k:MultiGeometry", NS)
        top, bottom, *walls = solid.findall("k:Polygon", NS)
        assert {p.findtext("k:extrude", namespaces=NS) for p in solid} == {"0"}
        assert {p.findtext("k:altitudeMode", namespaces=NS) for p in solid} == {
            "absolute"
        }
        assert [p[2] for p in positions(top)] == pytest.approx([2895.6] * 4)
        assert {p[2] for p in positions(bottom)} == {1524.0}
        # one wall per edge of the closed ring, each a closed quad between the bounds
        assert len(walls) == 3
        first = positions(walls[0])
        assert [p[:2] for p in first] == [
            (8.4, 46.9),
            (8.5, 46.95),
            (8.5, 46.95),
            (8.4, 46.9),
            (8.4, 46.9),
        ]
        assert [p[2] for p in first] == pytest.approx(
            [1524.0, 1524.0, 2895.6, 2895.6, 1524.0]
        )

    def test_altitudes_are_rounded_to_a_tenth_of_a_metre(self) -> None:
        # the same metres as the GeoJSON gives: 8202 ft is 2499.9696 m unrounded
        mark = placemark(airspace(GND, Altitude(AltitudeType.FEET_AMSL, 8202)))
        assert {position[2] for position in positions(mark)} == {2500.0}

    def test_heights_above_ground_are_relative_to_ground(self) -> None:
        lower = Altitude(AltitudeType.FEET_AGL, 1000)
        mark = placemark(airspace(lower, Altitude(AltitudeType.FEET_AGL, 2000)))
        modes = {p.findtext("k:altitudeMode", namespaces=NS) for p in mark.iter()}
        assert modes - {None} == {"relativeToGround"}

    def test_unlimited_and_other_upper_bounds(self) -> None:
        unlimited = placemark(airspace(GND, Altitude(AltitudeType.UNLIMITED)))
        assert positions(unlimited)[0][2] == UNLIMITED_ALTITUDE_M == 60000.0
        other = placemark(airspace(GND, Altitude(AltitudeType.OTHER, "4500.0.5FT")))
        assert other.findtext(".//k:altitudeMode", namespaces=NS) == "absolute"
        assert positions(other)[0][2] == 0.0

    def test_circle(self) -> None:
        geom = CircleGeometry(centerpoint={"lat": 46.0, "lng": 8.0}, radius=1.0)
        mark = placemark(
            airspace(GND, Altitude(AltitudeType.FEET_AMSL, 3000), geom=geom)
        )
        ring = positions(mark)
        # 36 points around the circle plus the closing point
        assert len(ring) == 37
        assert ring[0] == ring[-1]
        assert ring[0] == pytest.approx((8.0, 46.0 + 1852 / 111320, 914.4))

    def test_two_point_polygon_is_a_red_line(self) -> None:
        cable = airspace(
            GND, Altitude(AltitudeType.FEET_AGL, 300), geom=polygon(TRIANGLE[:2])
        )
        doc = document([cable])
        [mark] = doc.findall("k:Placemark", NS)
        assert mark.find("k:Polygon", NS) is None
        [line] = mark.findall("k:LineString", NS)
        assert [p[:2] for p in positions(line)] == [(8.4, 46.9), (8.5, 46.95)]
        assert color(doc, mark) == "ff0000ff"
        assert doc.find("k:Style/k:LineStyle", NS) is not None

    def test_polygon_closed_back_to_its_start_is_a_line(self) -> None:
        geom = polygon([TRIANGLE[0], TRIANGLE[1], TRIANGLE[0]])
        doc = document([airspace(GND, Altitude(AltitudeType.FEET_AGL, 300), geom=geom)])
        [mark] = doc.findall("k:Placemark", NS)
        assert mark.find("k:Polygon", NS) is None
        [line] = mark.findall("k:LineString", NS)
        assert [p[:2] for p in positions(line)] == [(8.4, 46.9), (8.5, 46.95)]

    def test_coordinates_are_plain_decimals(self) -> None:
        # a small circle on the prime meridian and the equator gives
        # coordinates near 0, which repr writes with an exponent
        geom = CircleGeometry(centerpoint={"lat": 0.0, "lng": 0.0}, radius=1.0)
        text = convert_airspace_to_kml([airspace(GND, GND, geom=geom)])
        coordinates = " ".join(re.findall(r"<coordinates>(.*?)</coordinates>", text))
        assert "e" not in coordinates
        assert "0.0166367,0" in coordinates


class TestAntimeridian:
    """An airspace that crosses 180 degrees is cut there, as in the GeoJSON."""

    RECTANGLE = [(-10.0, 179.0), (-10.0, -179.0), (-11.0, -179.0), (-11.0, 179.0)]

    @staticmethod
    def walls(polygons: list[ET.Element]) -> list[list[tuple[float, ...]]]:
        """Return the walls: polygons at two altitudes."""
        all_positions = [positions(p) for p in polygons]
        return [p for p in all_positions if len({q[2] for q in p}) == 2]

    def test_airspace_from_the_ground_has_no_wall_along_the_cut(self) -> None:
        # one polygon extruded to the ground would extrude its edge on the cut
        # too, so each part is a top face and walls
        upper = Altitude(AltitudeType.FEET_AMSL, 5000)
        mark = placemark(airspace(GND, upper, geom=polygon(self.RECTANGLE)))
        [multi] = mark.findall("k:MultiGeometry", NS)
        polygons = multi.findall("k:Polygon", NS)
        assert {p.findtext("k:extrude", namespaces=NS) for p in polygons} == {"0"}
        tops = [positions(p) for p in polygons if len(positions(p)) == 5]
        tops = [top for top in tops if {q[2] for q in top} == {1524.0}]
        # KML keeps the direction of the file, here clockwise
        assert [[q[:2] for q in top] for top in tops] == [
            [(180.0, -11.0), (179.0, -11.0), (179.0, -10.0), (180.0, -10.0), (180.0, -11.0)],
            [(-180.0, -10.0), (-179.0, -10.0), (-179.0, -11.0), (-180.0, -11.0), (-180.0, -10.0)],
        ]  # fmt: skip
        # no bottom face; three walls on each side, from 0 m up
        walls = self.walls(polygons)
        assert len(polygons) == 2 + len(walls) == 8
        for wall in walls:
            assert {q[2] for q in wall} == {0.0, 1524.0}
            assert {abs(q[0]) for q in wall} != {180.0}

    def test_airspace_above_the_ground_has_no_wall_along_the_cut(self) -> None:
        lower = Altitude(AltitudeType.FEET_AMSL, 5000)
        upper = Altitude(AltitudeType.FLIGHT_LEVEL, 95)
        mark = placemark(airspace(lower, upper, geom=polygon(self.RECTANGLE)))
        [multi] = mark.findall("k:MultiGeometry", NS)
        polygons = multi.findall("k:Polygon", NS)
        # top, bottom and three walls on each side; the fourth edge of each
        # part runs along the cut
        assert len(polygons) == 2 * (2 + 3)
        walls = self.walls(polygons)
        assert len(walls) == 6
        for wall in walls:
            assert {abs(lng) for lng, _, _ in wall} != {180.0}

    @pytest.mark.parametrize(
        ("ring", "wall"),
        [
            # the notch's west edge runs along 180 from 7 to 3 degrees north,
            # with the airspace west of it
            (
                [
                    (0.0, 175.0), (10.0, 175.0), (10.0, -175.0), (7.0, -175.0),
                    (7.0, 180.0), (3.0, 180.0), (3.0, -175.0), (0.0, -175.0),
                ],
                [3.0, 7.0],
            ),
            # an edge along 180 from 8 to 5 degrees north, with the airspace
            # east of it
            (
                [
                    (0.0, 175.0), (0.0, -175.0), (10.0, -175.0), (8.0, -179.0),
                    (8.0, 180.0), (5.0, 180.0), (2.0, -179.0), (2.0, 175.0),
                ],
                [5.0, 8.0],
            ),
            # a notch from the west along 180 from 3 to 7 degrees north
            (
                [
                    (0.0, 175.0), (3.0, 175.0), (3.0, 180.0), (7.0, 180.0),
                    (7.0, 175.0), (10.0, 175.0), (10.0, -175.0), (0.0, -175.0),
                ],
                [3.0, 7.0],
            ),
        ],
    )  # fmt: skip
    def test_boundary_on_180_keeps_its_wall(
        self, ring: list[tuple[float, float]], wall: list[float]
    ) -> None:
        # a boundary of the airspace with nothing on the other side, not a cut
        lower = Altitude(AltitudeType.FEET_AMSL, 5000)
        upper = Altitude(AltitudeType.FLIGHT_LEVEL, 95)
        mark = placemark(airspace(lower, upper, geom=polygon(ring)))
        walls = self.walls(mark.findall("k:MultiGeometry/k:Polygon", NS))
        on_180 = [
            sorted({q[1] for q in w})
            for w in walls
            if {abs(q[0]) for q in w} == {180.0}
        ]
        assert on_180 == [wall]

    def test_line_obstacle_is_two_lines(self) -> None:
        geom = polygon([(-10.0, 179.0), (-12.0, -179.0)])
        mark = placemark(airspace(GND, Altitude(AltitudeType.FEET_AGL, 300), geom=geom))
        [multi] = mark.findall("k:MultiGeometry", NS)
        west, east = multi.findall("k:LineString", NS)
        assert [p[:2] for p in positions(west)] == [(179.0, -10.0), (180.0, -11.0)]
        assert [p[:2] for p in positions(east)] == [(-180.0, -11.0), (-179.0, -12.0)]

    def test_parsed_arc_stays_in_range(self) -> None:
        text = (
            "AC R\nAN Dateline\nAL GND\nAH FL 95\n"
            "V X=17:00:00 S 179:59:00 E\nDA 5,0,180\n"
        )
        mark = document(openair.parse_string(text)).find("k:Placemark", NS)
        assert mark is not None
        polygons = mark.findall("k:MultiGeometry/k:Polygon", NS)
        assert len(self.walls(polygons)) == len(polygons) - 2  # two top faces
        for face in polygons:
            longitudes = [lng for lng, _, _ in positions(face)]
            assert max(longitudes) - min(longitudes) < 0.1


class TestPlacemark:
    def test_name_description_and_colour(self) -> None:
        item = airspace(
            GND, Altitude(AltitudeType.FLIGHT_LEVEL, 95), name="TRA", class_="R"
        )
        doc = document([item])
        [mark] = doc.findall("k:Placemark", NS)
        assert mark.findtext("k:name", namespaces=NS) == "TRA"
        assert mark.findtext("k:description", namespaces=NS) == (
            "TRA (Restricted)\nLower: GND\nUpper: FL 95"
        )
        # KML colours are aabbggrr: amber #ffc107, opaque
        assert color(doc, mark) == "ff07c1ff"

    def test_airspace_above_the_ground_is_coloured_too(self) -> None:
        # simplekml left these in the default colour: it dropped the styles of
        # the polygons inside a MultiGeometry
        item = airspace(
            Altitude(AltitudeType.FEET_AMSL, 5000),
            Altitude(AltitudeType.FLIGHT_LEVEL, 95),
            class_="Q",
        )
        doc = document([item])
        [mark] = doc.findall("k:Placemark", NS)
        assert mark.find("k:MultiGeometry", NS) is not None
        assert color(doc, mark) == "ff50af4c"

    def test_one_style_per_colour(self) -> None:
        upper = Altitude(AltitudeType.FLIGHT_LEVEL, 95)
        items = [
            airspace(GND, upper, class_=ac) for ac in ("R", "R", "Q", "FOO", "BAR")
        ]
        doc = document(items)
        colors = [
            s.findtext(".//k:color", namespaces=NS) for s in doc.findall("k:Style", NS)
        ]
        assert colors == ["ff07c1ff", "ff50af4c", "ff999999"]

    def test_airspace_without_name(self) -> None:
        mark = placemark(airspace(GND, Altitude(AltitudeType.UNLIMITED), name=None))
        assert mark.find("k:name", NS) is None
        assert mark.findtext("k:description", namespaces=NS) == (
            "Unnamed airspace (D)\nLower: GND\nUpper: Unlimited"
        )

    def test_text_is_escaped(self) -> None:
        name = 'R&D <"TRA"> \x0b zone'
        mark = placemark(airspace(GND, Altitude(AltitudeType.UNLIMITED), name=name))
        # the vertical tab is not allowed in XML and is dropped
        assert mark.findtext("k:name", namespaces=NS) == 'R&D <"TRA">  zone'


class TestDocument:
    def test_classes_fixture(self) -> None:
        raw = openair.parse_file(FIXTURES / "classes.txt")
        kml = convert_airspace_to_kml(raw)
        assert kml.startswith('<?xml version="1.0" encoding="UTF-8"?>\n')
        assert "Restricted Legacy (Restricted)" in kml
        marks = ET.fromstring(kml).findall(".//k:Placemark", NS)
        assert [m.findtext("k:name", namespaces=NS) for m in marks] == [
            "Restricted Legacy",
            "Danger Legacy",
            "Control Zone",
            "Restricted V2",
            "Unknown Class",
            None,
        ]
        # only the last one starts above the ground
        assert [m.find("k:MultiGeometry", NS) is not None for m in marks] == [
            False,
            False,
            False,
            False,
            False,
            True,
        ]

    def test_accepts_dicts_and_objects(self) -> None:
        from openair.model import convert_raw_airspace

        raw = openair.parse_file(FIXTURES / "classes.txt")
        typed = [convert_raw_airspace(r) for r in raw]
        assert convert_airspace_to_kml(typed) == convert_airspace_to_kml(raw)

    def test_empty(self) -> None:
        assert list(document([])) == []

    def test_airspace_with_nothing_to_draw_is_skipped_and_logged(
        self, caplog: pytest.LogCaptureFixture
    ) -> None:
        items = [
            airspace(GND, GND, name="Empty", geom=PolygonGeometry()),
            airspace(GND, GND, name="No geometry", geom=None),
            object(),
            airspace(GND, GND, name="Fine"),
        ]
        with caplog.at_level(logging.WARNING, logger="openair.kml"):
            marks = document(items).findall("k:Placemark", NS)
        assert [m.findtext("k:name", namespaces=NS) for m in marks] == ["Fine"]
        assert [r.getMessage() for r in caplog.records] == [
            "Skipping airspace 'Empty': no geometry to draw",
            "Skipping airspace 'No geometry': no geometry to draw",
            "Skipping airspace None: not convertible",
        ]

    @pytest.mark.parametrize("name", ["Switzerland.txt", "Germany.txt", "pao2025.txt"])
    def test_example_is_well_formed(self, name: str) -> None:
        raw = openair.parse_file(EXAMPLE_DATA / name)
        doc = document(raw)
        marks = doc.findall("k:Placemark", NS)
        assert len(marks) == len(raw)
        style_ids = {s.get("id") for s in doc.findall("k:Style", NS)}
        assert {m.findtext("k:styleUrl", namespaces=NS) for m in marks} == {
            f"#{style_id}" for style_id in style_ids
        }
