"""A typed view of the airspace dicts, used by `openair.geojson` and `openair.kml`.

`parse_file` and `parse_string` return plain dicts (see `openair.types`).
`convert_raw_airspace` turns one of them into the dataclasses below, which add
what a map needs: altitudes as text and in metres, and the display class.

The model carries the fields the exports use. Frequency, call sign, transponder
code and activation times stay on the dict.

Example:
    >>> from openair.model import convert_raw_airspace
    >>> raw = {"class": "R", "upperBound": {"type": "FlightLevel", "val": 95}}
    >>> airspace = convert_raw_airspace(raw)
    >>> airspace.class_, airspace.airspace_class, airspace.upper_bound.to_text()
    ('R', 'Restricted', 'FL 95')
"""

import logging
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from enum import Enum
from typing import Any, Literal, TypeVar

from openair.types import Coord
from openair.units import feet_to_meters

# The names openair-rs-py 0.1.x returned as ``class``. Colours, legends and
# statistics are keyed by them, so a raw ``AC`` token is shown under its name.
# This is the 0.1.x table, not the glossary's legacy classes: it also names
# tokens such as ``FIR`` and ``NOTAM``, and ``display_class`` maps the ``AY``
# type of an ``AC UNC`` airspace through it too.
# Tokens that are not listed ("A"-"G", "CTR", unknown ones) are shown as they are.
LEGACY_CLASS_NAMES: dict[str, str] = {
    "OTHER": "Other",
    "P": "Prohibited",
    "R": "Restricted",
    "Q": "Danger",
    "GP": "GliderProhibited",
    "W": "WaveWindow",
    "RMZ": "RadioMandatoryZone",
    "TMZ": "TransponderMandatoryZone",
    "NOTAM": "Notam",
    "NOTAM ref": "NotamRef",
    "NOTAMREF": "NotamRef",
    "ZSM": "Zsm",
    "FFVL": "Ffvl",
    "FFVP": "Ffvp",
    "SIV": "Siv",
    "RAS": "Ras",
    "ADIZ": "Adiz",
    "AMA": "Ama",
    "PART": "Part",
    "FIR": "Fir",
    "UIR": "Uir",
    "OCA": "Oca",
    "POLITICAL": "Political",
    "NO-FIR": "NoFir",
    "NOFIR": "NoFir",
}

UNCLASSIFIED = "UNC"
NO_TYPE = "NONE"

# Normalization writes these ``AY`` tokens for a legacy class whose own token
# differs (``AC GP`` becomes ``AC UNC`` + ``AY OFR``). Mapping them back keeps
# an airspace looking the same whether or not it was normalized.
_TYPE_LEGACY_CLASS: dict[str, str] = {"OFR": "GP", "GSEC": "W"}


def display_class(ac: str, ay: str | None = None) -> str:
    """Return the display class of an airspace: the name it is shown under.

    A legacy class maps to its name (``"R"`` -> ``"Restricted"``). An
    unclassified airspace (``AC UNC``) is shown by its type instead, mapped the
    same way (``AC UNC`` + ``AY R`` -> ``"Restricted"``, ``AC UNC`` + ``AY TMA``
    -> ``"TMA"``); without a type it stays ``"UNC"``. Every other class is
    returned unchanged, whatever the type.

    Args:
        ac: The class, the raw ``AC`` token.
        ay: The type, the raw ``AY`` token, if the airspace has one.
    """
    token = ac
    if ac == UNCLASSIFIED and ay and ay != NO_TYPE:
        token = _TYPE_LEGACY_CLASS.get(ay, ay)
    return LEGACY_CLASS_NAMES.get(token, token)


class AltitudeType(Enum):
    """What an altitude is measured from; values are the dict ``"type"`` tags."""

    GND = "Gnd"
    FEET_AMSL = "FeetAmsl"
    FEET_AGL = "FeetAgl"
    FLIGHT_LEVEL = "FlightLevel"
    UNLIMITED = "Unlimited"
    OTHER = "Other"


@dataclass
class Altitude:
    """A lower or upper bound.

    ``val`` is feet for `FEET_AMSL` and `FEET_AGL`, the flight level for
    `FLIGHT_LEVEL`, the unread text for `OTHER`, and unused otherwise.
    """

    type: AltitudeType
    val: int | float | str | None = None

    def number(self) -> float | None:
        """Return ``val`` as a float, or None if it is missing or not numeric."""
        try:
            return float(self.val)  # type: ignore[arg-type]
        except (TypeError, ValueError):
            return None

    def to_text(self) -> str:
        """Return the altitude for display, heights in whole metres.

        Feet are converted and truncated (``1000`` ft AGL is ``"304 m AGL"``).
        An other altitude keeps its text: ``"?(4500.0.5FT)"``.
        """
        if self.type == AltitudeType.GND:
            return "GND"
        if self.type in (AltitudeType.FEET_AMSL, AltitudeType.FEET_AGL):
            feet = self.number()
            meters = 0 if feet is None else int(feet_to_meters(feet))
            reference = "AMSL" if self.type == AltitudeType.FEET_AMSL else "AGL"
            return f"{meters} m {reference}"
        if self.type == AltitudeType.FLIGHT_LEVEL:
            return f"FL {self.val}"
        if self.type == AltitudeType.UNLIMITED:
            return "Unlimited"
        return f"?({self.val})"


@dataclass
class Point:
    """A point segment (``DP`` record), also used for the coordinates of an arc."""

    lat: float = 0.0
    lng: float = 0.0
    type: Literal["Point"] = field(default="Point", init=False)


@dataclass
class Arc:
    """An arc between two coordinates (``DB`` record). ``direction`` is CW or CCW."""

    center: Point | None = None
    start: Point | None = None
    end: Point | None = None
    direction: str = "CW"
    type: Literal["Arc"] = field(default="Arc", init=False)


@dataclass
class ArcSegment:
    """An arc given by radius and angles (``DA`` record).

    ``radius`` is in nautical miles, the angles are bearings from the centre in
    degrees, ``direction`` is CW or CCW.
    """

    center: Point | None = None
    radius: float = 0.0
    start_angle: float = 0.0
    end_angle: float = 0.0
    direction: str = "CW"
    type: Literal["ArcSegment"] = field(default="ArcSegment", init=False)


PolygonSegment = Point | Arc | ArcSegment


@dataclass
class PolygonGeometry:
    """A polygon made of segments; it may be open or closed."""

    segments: list[PolygonSegment] = field(default_factory=list)
    type: Literal["Polygon"] = field(default="Polygon", init=False)


@dataclass
class CircleGeometry:
    """A circle; ``radius`` is in nautical miles.

    ``centerpoint`` is kept as given: ``{"lat": .., "lng": ..}`` from the
    parser, or a ``[lat, lng]`` pair.
    """

    centerpoint: Coord | Sequence[float] | None = None
    radius: float = 0.0
    type: Literal["Circle"] = field(default="Circle", init=False)


AirspaceGeometry = PolygonGeometry | CircleGeometry


def _ground() -> Altitude:
    return Altitude(AltitudeType.GND)


def _unlimited() -> Altitude:
    return Altitude(AltitudeType.UNLIMITED)


@dataclass
class Airspace:
    """An airspace.

    ``class_`` and ``type_`` are the raw ``AC`` and ``AY`` tokens; the name they
    are shown under is `airspace_class`. ``name`` is None without an ``AN``
    record.
    """

    name: str | None = None
    class_: str = ""
    lower_bound: Altitude = field(default_factory=_ground)
    upper_bound: Altitude = field(default_factory=_unlimited)
    geom: AirspaceGeometry | None = None
    type_: str | None = None

    @property
    def airspace_class(self) -> str:
        """The display class; see `display_class`."""
        return display_class(self.class_, self.type_)


def _altitude(raw: Any) -> Altitude:
    """Build an altitude from its dict; an unknown ``"type"`` tag becomes OTHER."""
    if not isinstance(raw, Mapping):
        return _ground()
    try:
        altitude_type = AltitudeType(raw.get("type", "Gnd"))
    except ValueError:
        altitude_type = AltitudeType.OTHER
    return Altitude(type=altitude_type, val=raw.get("val"))


def _point(raw: Any) -> Point | None:
    if not isinstance(raw, Mapping):
        return None
    return Point(lat=raw.get("lat", 0.0), lng=raw.get("lng", 0.0))


def _direction(raw: Mapping[str, Any]) -> str:
    return str(raw.get("direction", "cw")).upper()


def _segment(raw: Any) -> PolygonSegment | None:
    if not isinstance(raw, Mapping):
        return None
    tag = raw.get("type", "Point")
    if tag == "Point":
        return _point(raw)
    if tag == "Arc":
        return Arc(
            center=_point(raw.get("centerpoint")),
            start=_point(raw.get("start")),
            end=_point(raw.get("end")),
            direction=_direction(raw),
        )
    if tag == "ArcSegment":
        return ArcSegment(
            center=_point(raw.get("centerpoint")),
            radius=raw.get("radius", 0.0),
            start_angle=raw.get("angleStart", 0.0),
            end_angle=raw.get("angleEnd", 0.0),
            direction=_direction(raw),
        )
    return None


def _geometry(raw: Any) -> AirspaceGeometry:
    if not isinstance(raw, Mapping):
        return PolygonGeometry()
    if raw.get("type") == "Circle":
        return CircleGeometry(
            centerpoint=raw.get("centerpoint"), radius=raw.get("radius", 0.0)
        )
    segments = [_segment(segment) for segment in raw.get("segments", [])]
    return PolygonGeometry(segments=[s for s in segments if s is not None])


def convert_raw_airspace(raw: Mapping[str, Any]) -> Airspace:
    """Build an `Airspace` from an airspace dict.

    Missing keys get defaults (ground for either bound, an empty polygon)
    instead of raising, so dicts adapted from other sources convert too.

    Args:
        raw: An airspace dict as returned by `openair.parse_file`.
    """
    return Airspace(
        name=raw.get("name"),
        class_=raw.get("class", ""),
        lower_bound=_altitude(raw.get("lowerBound")),
        upper_bound=_altitude(raw.get("upperBound")),
        geom=_geometry(raw.get("geom")),
        type_=raw.get("type"),
    )


def _as_altitude(altitude: Any) -> Altitude | None:
    if isinstance(altitude, Altitude):
        return altitude
    if isinstance(altitude, Mapping):
        return _altitude(altitude)
    return None


def altitude_to_text(altitude: Any) -> str:
    """Return an `Altitude` or an altitude dict as text; see `Altitude.to_text`."""
    resolved = _as_altitude(altitude)
    return str(altitude) if resolved is None else resolved.to_text()


def altitude_to_numeric(altitude: Any) -> dict[str, Any]:
    """Return an `Altitude` or an altitude dict as metres plus a reference.

    Returns:
        ``{"meters": float | None, "ref": str}``. ``ref`` is ``"AMSL"``,
        ``"AGL"``, ``"FL"``, ``"UNLIMITED"`` or ``"UNKNOWN"``; ground is 0 m
        AGL. A flight level is converted on the standard atmosphere (FL 95 is
        9500 ft). ``meters`` is None when there is no number to give: an
        unlimited or other altitude, or a value that is not numeric.
    """
    resolved = _as_altitude(altitude)
    if resolved is None:
        return {"meters": None, "ref": "UNKNOWN"}
    if resolved.type == AltitudeType.GND:
        return {"meters": 0.0, "ref": "AGL"}
    if resolved.type == AltitudeType.UNLIMITED:
        return {"meters": None, "ref": "UNLIMITED"}
    references = {
        AltitudeType.FEET_AMSL: ("AMSL", 1),
        AltitudeType.FEET_AGL: ("AGL", 1),
        AltitudeType.FLIGHT_LEVEL: ("FL", 100),
    }
    if resolved.type not in references:
        return {"meters": None, "ref": "UNKNOWN"}
    reference, feet_per_unit = references[resolved.type]
    value = resolved.number()
    if value is None:
        return {"meters": None, "ref": reference}
    return {"meters": round(feet_to_meters(value * feet_per_unit), 1), "ref": reference}


# How the exports describe an airspace without a name.
UNNAMED = "Unnamed airspace"

_T = TypeVar("_T")


def convert_each(
    airspaces: Iterable[Airspace | Mapping[str, Any]],
    convert: Callable[[Airspace], _T | None],
    logger: logging.Logger,
) -> list[_T]:
    """Convert each airspace with ``convert``, skipping the ones it cannot.

    This is the loop `openair.geojson` and `openair.kml` share. Dicts are
    turned into `Airspace` objects first. An airspace that raises, or that
    ``convert`` returns None for, is skipped and logged on ``logger`` as a
    warning; the others are not affected.
    """
    results = []
    for item in airspaces:
        name = (
            item.get("name")
            if isinstance(item, Mapping)
            else getattr(item, "name", None)
        )
        try:
            airspace = convert_raw_airspace(item) if isinstance(item, Mapping) else item
            result = convert(airspace)
        except Exception:
            logger.warning("Skipping airspace %r: not convertible", name, exc_info=True)
            continue
        if result is None:
            logger.warning("Skipping airspace %r: no geometry to draw", name)
            continue
        results.append(result)
    return results


__all__ = [
    "LEGACY_CLASS_NAMES",
    "Airspace",
    "AirspaceGeometry",
    "Altitude",
    "AltitudeType",
    "Arc",
    "ArcSegment",
    "CircleGeometry",
    "Point",
    "PolygonGeometry",
    "PolygonSegment",
    "UNNAMED",
    "altitude_to_numeric",
    "altitude_to_text",
    "convert_each",
    "convert_raw_airspace",
    "display_class",
]
