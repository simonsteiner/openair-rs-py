"""Unit conversions the model and the export modules need.

OpenAir gives heights in feet and radii in nautical miles; GeoJSON and KML
want metres.
"""

FEET_TO_METERS = 0.3048
NAUTICAL_MILES_TO_METERS = 1852.0


def feet_to_meters(feet: float) -> float:
    """Convert feet to metres."""
    return float(feet) * FEET_TO_METERS


def nautical_miles_to_meters(nm: float) -> float:
    """Convert nautical miles to metres."""
    return float(nm) * NAUTICAL_MILES_TO_METERS


__all__ = ["feet_to_meters", "nautical_miles_to_meters"]
