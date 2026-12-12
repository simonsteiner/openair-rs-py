"""The colour each display class is drawn in.

`openair.geojson` writes the colour into every feature's ``color`` property and
`openair.kml` into the placemark style. Keys are display classes (see
`openair.model.display_class`), values are ``#rrggbb``.
"""

AIRSPACE_COLORS: dict[str, str] = {
    "A": "#2196f3",  # blue
    "B": "#00bcd4",  # cyan
    "C": "#3f51b5",  # indigo
    "D": "#9c27b0",  # purple
    "E": "#e91e63",  # pink
    "CTR": "#f44336",  # red
    "Restricted": "#ffc107",  # amber
    "Danger": "#4caf50",  # green
    "Prohibited": "#ff5722",  # deep orange
    "GliderProhibited": "#ff5722",  # deep orange
    "WaveWindow": "#607d8b",  # blue grey
}

# Any display class without an entry above.
DEFAULT_COLOR = "#999999"

# A two-point polygon is drawn as a line obstacle (a cable, a power line).
LINE_OBSTACLE_COLOR = "#FF0000"


def get_airspace_color(airspace_class: str) -> str:
    """Return the colour of a display class, or `DEFAULT_COLOR` if it has none."""
    return AIRSPACE_COLORS.get(airspace_class, DEFAULT_COLOR)


__all__ = [
    "AIRSPACE_COLORS",
    "DEFAULT_COLOR",
    "LINE_OBSTACLE_COLOR",
    "get_airspace_color",
]
