# GeoJSON and KML export: what moved in and why

Two apps that depend on this package,
[xctsk-viewer](https://github.com/simonsteiner/xctsk-viewer) and
[airspace-viewer](https://github.com/simonsteiner/airspace-viewer), each carried
a copy of the code that turns parsed airspaces into typed objects, GeoJSON and
KML. The copies started as one and drifted. That code now lives here, in pure
Python on top of the dicts the Rust crate returns, so both apps can delete
theirs.

This note records what moved under which name, which behaviour won where the
copies differed, and what each app has to change. Both apps were read at their
`origin/main` on 2026-12-12 (xctsk-viewer `9387dda`, airspace-viewer `a548fd7`).

## How the apps' model relates to `openair.types`

`openair.types` describes the dicts the parser returns, as `TypedDict`s. The
apps' `openair_types.py` did not wrap those: it was a second, parallel model of
dataclasses built from the dicts by `convert_raw_airspace`. It duplicated the
dict's fields under snake_case names (`lower_bound`, `class_`), dropped the
operational data (frequency, call sign, transponder code, activation times) and
added two things the dicts do not have: altitudes as text, and the display
class. xctsk-viewer annotated the input with `openair.types.Airspace`;
airspace-viewer took any mapping.

Both stay. The dicts remain what crosses the Rust boundary and what
`write_string` takes. `openair.model` is the typed view the exports work on.

## What moved, and where

| In the apps | Here | Public names |
| --- | --- | --- |
| `app/model/openair_types.py` | `openair.model` | `Airspace`, `Altitude`, `AltitudeType`, `Point`, `Arc`, `ArcSegment`, `PolygonGeometry`, `CircleGeometry`, `convert_raw_airspace`, `display_class`, `LEGACY_CLASS_NAMES`, `altitude_to_text`, `altitude_to_numeric` |
| `app/utils/geojson_converter.py` | `openair.geojson` | `convert_airspace_to_geojson` |
| `app/utils/kml_converter.py` (airspace-viewer) | `openair.kml` | `convert_airspace_to_kml` |
| `app/utils/arc_utils.py` (airspace-viewer) | `openair.geometry` | `interpolate_arc`, `interpolate_arc_segment`, `segment_to_points`, `polygon_to_points`, `circle_to_points` |
| `app/utils/airspace_colors.py`, palette only | `openair.colors` | `AIRSPACE_COLORS`, `DEFAULT_COLOR`, `get_airspace_color` |
| `app/utils/units.py`, two functions | `openair.units` | `feet_to_meters`, `nautical_miles_to_meters` |

Names the apps call are unchanged, so switching is mostly a change of import
path. `convert_airspace_to_geojson` and `convert_airspace_to_kml` take airspace
dicts, `openair.model.Airspace` objects, or a mix. Nothing is re-exported from
the top-level `openair` package: `openair.Airspace` is the dict type, and
`openair.model.Airspace` is the dataclass.

`polygon_to_points` and `circle_to_points` are new names for code that was
written out twice, once in each converter.

## Which behaviour won

| Where the copies differed | xctsk-viewer | airspace-viewer | Here |
| --- | --- | --- | --- |
| What `Airspace.class_` holds | raw `AC` token, with `type_` for `AY` | the display class | xctsk-viewer |
| Name of an airspace without `AN` | `None` | `""` | xctsk-viewer |
| `display_class` signature | `(ac, ay=None)` | `(raw_dict)` | xctsk-viewer |
| Display class of `AC UNC` | the type, for any type | the type, only for the eight types normalization writes | both, see below |
| `DA` and `DB` records | dropped from the polygon | interpolated | airspace-viewer |
| A point repeating the one before | kept | dropped | airspace-viewer |
| Description of an unnamed airspace | `Unnamed airspace (D)` | ` (D)` | xctsk-viewer |
| Diagnostics | `print`, behind `verbose=True` | the app's logging helper | neither, see below |
| `Airspace.set_airspace_class` | absent | present, never called | absent |

**Raw tokens on the model.** This package's rule is that `class` is the raw
`AC` token. Storing the display class in `class_` loses the token and the
type. The display class is derived instead, by the `airspace_class` property.

**`None` for a missing name.** It is what the parser returns, and it keeps "no
name" apart from an empty one. The description says `Unnamed airspace`.

**Display class of an unclassified airspace.** The rule is xctsk-viewer's: an
`AC UNC` airspace is shown by its type, mapped like a legacy class
(`UNC` + `R` is `Restricted`, `UNC` + `TMA` is `TMA`). One thing is taken from
airspace-viewer: the types `OFR` and `GSEC` map to `GliderProhibited` and
`WaveWindow`, because normalization turns `AC GP` into `UNC` + `OFR` and `AC W`
into `UNC` + `GSEC`, and an airspace must look the same normalized or not.
A test pins that for all eight legacy classes. Showing `UNC` for every other
type, as airspace-viewer did, hides the one thing an OpenAir v2 file says about
the airspace. In `example_data/France.txt` this moves 137 of 1,646 airspaces
from `UNC` to `FIS`, `ASRA` or `Fir` for airspace-viewer, and 84 from `OFR` or
`GSEC` to a coloured class for xctsk-viewer.

**Arcs are drawn.** xctsk-viewer's converter said "not implemented yet" and
skipped them, which cut corners off polygons: in `example_data/pao2025.txt`,
36 of 148 airspaces have arcs, and 2 of those collapsed into line obstacles.

**Rings follow RFC 7946.** Both apps wrote a ring in the order of the file and
drew circles clockwise, and a polygon written as A, B, A came out as a ring of
three positions. Here a GeoJSON ring runs counterclockwise, as RFC 7946 asks of
an outer ring, and a last point that repeats the first is dropped before
counting, so A, B, A is a line obstacle in GeoJSON and KML. No file in
`example_data/` has such a polygon; the orientation changes the order of the
positions, not the shape.

**Shapes are cut at the antimeridian.** Both apps folded longitudes into
-180 to 180 degrees, so an arc, a circle or a polygon across 180 degrees had
points on both sides, and its ring spanned the whole map. Repro:
`V X=17:00:00 S 179:59:00 E` and `DA 5,0,180` gave longitudes from -179.994 to
179.998. `openair.antimeridian` now cuts such a ring into parts, one on each side,
that meet the antimeridian at 180 and -180. In GeoJSON the parts form a
`MultiPolygon` (a `MultiLineString` for a line obstacle), as RFC 7946 section
3.1.9 asks; each ring is closed, counterclockwise and at least four positions
long. A ring that crosses the antimeridian is also cut where it touches it,
from either side, into parts that meet there, so no ring touches itself; one
that only touches it is not cut. A shape that does not cross
keeps its single `Polygon` or `LineString`, and every point whose longitude
needed no move keeps its value: the cut changes nothing in the output for any
file in `example_data/` (none crosses). A point that is moved is given on
the side of its neighbours (179, -180, 179 comes out as 179, 180, 179), since
as given it wraps the map too. Two cases are left as they were: a ring around a
pole, which has no inside on either side to cut it into, and a
self-intersecting ring whose crossings cannot be paired.

KML is cut the same way, into one `MultiGeometry` of a solid per part, with no
wall along the cut. The splitter says which edges of a part are cut edges:
a stretch of 180 is cut where parts on both sides run along it, so an edge of
the airspace that really lies on 180 keeps its wall. A part is a
top face, a bottom face unless the airspace starts at the ground, and a wall
per edge that is not cut, from the lower bound (0 m for the ground) up; one
polygon extruded to the ground would extrude its cut edge as well. Keeping one solid with continuous longitudes past 180
(`180.002`) was the alternative, but the KML reference limits longitudes to
-180 to 180 (`angle180`), and nothing Google publishes says how Google Earth
fills a polygon whose edge crosses 180 degrees; a KML support forum answer says
filled polygons are drawn on the latitude-longitude plane, where such a ring
goes the long way round. Parts that each stay on one side are within the
reference and draw the same in every viewer. This was not tried in Google
Earth.

**Coordinates have 7 decimals.** Both apps wrote GeoJSON positions at full
float precision, up to 17 significant digits. Since 0.3.1 they are rounded to
7 decimal places (about 1 cm), the same rounding the KML uses:
`round_coordinate` in `openair.geometry` does it for both exports, and a value
that rounds to zero is `0.0`, not `-0.0`. For `example_data/`, written with
`json.dumps`, every property and every geometry type stays the same, no
position moves by more than 5e-8 degrees, and the KML is byte-for-byte what
0.3.0 wrote:

| File | Airspaces | GeoJSON in 0.3.0 | GeoJSON in 0.3.1 |
| --- | ---: | ---: | ---: |
| `France.txt` | 1,646 | 3,551,701 bytes | 2,428,571 bytes |
| `Germany.txt` | 677 | 716,055 bytes | 537,346 bytes |
| `Germany_Border.txt` | 11 | 114,057 bytes | 73,841 bytes |
| `Switzerland.txt` | 334 | 455,335 bytes | 328,997 bytes |
| `pao2025.txt` | 148 | 379,918 bytes | 258,069 bytes |
| All five | 2,816 | 5,217,066 bytes | 3,626,824 bytes (70 %) |

**Logging.** A library does not print and cannot use an app's logging helper.
`openair.geojson` and `openair.kml` log on loggers of those names: a warning
for each airspace that is skipped. There is no `verbose` parameter.

One bad airspace still does not fail the rest, as in both apps: an airspace
that raises or leaves fewer than two points is skipped and logged.

## KML without simplekml

`openair.kml` writes the KML itself, with nothing but the standard library, so
this package still has no runtime dependencies and there is no extra to
install. The document is a flat list of placemarks with a handful of elements;
a KML library adds nothing a few f-strings do not.

The geometry is the same as airspace-viewer's, checked position by position
against its simplekml output for nine files, with positions equal within the
7 decimals below and altitudes within 0.1 m: an airspace from the ground is one
polygon extruded down from its upper bound, an airspace above the ground is a
`MultiGeometry` of top, bottom and walls, a two-point polygon is a line.

Six things differ, on purpose:

- **Airspaces above the ground are coloured.** simplekml dropped the styles of
  polygons inside a `MultiGeometry`, so those placemarks had no `styleUrl` and
  were drawn white: 125 of 334 airspaces in `example_data/Switzerland.txt`.
- **One style per colour** instead of one per polygon, and no element ids. The
  file is about half the size (France: 16.8 MB instead of 32.8 MB).
- **An unnamed airspace has no `<name>`** and is described as
  `Unnamed airspace`.
- **Coordinates are plain decimals of at most 7 places** (about 1 cm). Python's
  `repr` wrote a number below 1e-4 with an exponent, which KML does not allow.
  It also takes France down to 12.0 MB. The GeoJSON is rounded the same way
  since 0.3.1; see "Coordinates have 7 decimals" above.
- **Altitudes are rounded to 0.1 m,** as the GeoJSON's metres already were:
  both exports take them from `altitude_to_numeric`. airspace-viewer's KML
  wrote the conversion unrounded, so `8202ft` was 2499.9696 m and is 2500 m.
  The difference is at most 49.6 mm; it moves 995 of the 2,548 airspaces in
  airspace-viewer's 14 example files.
- **An airspace across the antimeridian is cut** into one solid per part, with
  no wall along the cut, even when it starts at the ground; see "Shapes are
  cut at the antimeridian" above.

## Colours and units

**The palette is here; the CSS, JavaScript and legend generators are not.**
Both exports write a colour into their output, and both apps used the same
eleven colours, so `AIRSPACE_COLORS`, `DEFAULT_COLOR` and `get_airspace_color`
moved to `openair.colors`. Every colour there is lower-case `#rrggbb`;
in 0.3.0 the line obstacle colour alone was `#FF0000`, so the GeoJSON `color`
property mixed cases, and it is `#ff0000` since 0.3.1 (the 19 line obstacles
in `example_data/Switzerland.txt`). Generating a stylesheet, a JavaScript object or
legend rows from the palette is a web page's business, and only airspace-viewer
calls those functions.

**Altitude text is here; general unit conversion is not.** `"1524 m AMSL"` and
the metres-plus-reference pair are GeoJSON properties and KML descriptions, so
`Altitude.to_text`, `altitude_to_text` and `altitude_to_numeric` moved with the
model. Of the eight functions in the apps' `units.py`, the exports need two;
the other six (statute miles, kilometres and the reverse conversions) had no
caller in either app outside their own tests and were left behind.

## What stays in the apps

- The Flask services and routes, the cache of the loaded file, statistics
- File upload handling and the bundled example files
- airspace-viewer's logging helper, and its CSS, JavaScript and legend
  generators (fed from `openair.colors`)
- xctsk-viewer's adapter that builds airspace dicts from an API. Such dicts
  convert like parsed ones; a test here pins that

## Carried over as it was

Both copies agreed on these, so they moved unchanged. Each is a candidate for
a later change of its own, not part of this move.

- Feet become whole metres by truncation: 1000 ft is `"304 m AGL"`
- A circle is 36 points on a flat projection around its centre: within 0.3 %
  of the radius for 10 NM up to 70 degrees north or south, but 0.9 % for 50 NM
  at 70 degrees; arcs are interpolated on a sphere, one point every 5 degrees
- `CircleGeometry.centerpoint` is the parser's `{"lat", "lng"}` dict (a
  `[lat, lng]` pair also works), while an arc's centre is a `Point`
- An airspace dict without an upper bound converts to ground, not unlimited
- KML walls take the altitude mode of the upper bound, so an airspace from a
  height above ground up to a height above sea level has walls that start too
  low
- KML colours are opaque
- The model does not carry frequency, call sign, transponder code or
  activation times; they stay on the dict

## What each app changes to switch over

Both need a release of this package that contains these modules, and then
`openair-rs-py>=` that version.

### xctsk-viewer

1. Delete `app/model/openair_types.py` (and the then empty `app/model/`),
   `app/utils/geojson_converter.py`, `app/utils/airspace_colors.py`,
   `app/utils/units.py`, and their tests `tests/test_openair_types.py`,
   `tests/test_geojson_converter.py`, `tests/test_units.py`.
2. In `app/services/airspace_service.py` and `tests/test_xcontest_airspace.py`,
   import `convert_raw_airspace` from `openair.model` and
   `convert_airspace_to_geojson` from `openair.geojson`.
3. Drop `verbose=self.verbose` from the three `convert_airspace_to_geojson`
   calls. To see what the conversion skips, configure the `openair.geojson`
   logger.
4. Read `MultiPolygon` and `MultiLineString` geometries as well as `Polygon`
   and `LineString` in the map's JavaScript: a shape cut at the antimeridian
   comes in parts (see "Shapes are cut at the antimeridian"). Code that reads
   only `Polygon` misses a click inside such an airspace, and code that fills
   by anything but the type `LineString` fills a cut line obstacle like an
   area. Repro: a circle centred at `V X=17:00:00 S 179:59:00 E` with `DC 5`
   is a `MultiPolygon` with parts of 24 and 18 positions.
5. Expect on the map: arcs drawn, `UNC` + `OFR` and `UNC` + `GSEC` in colour,
   and repeated points gone from outlines. The route and service tests pass
   unchanged: for its fixtures the GeoJSON has the same properties and shapes,
   with positions rounded to 7 decimals since 0.3.1, which no test compares.

### airspace-viewer

1. Delete `app/model/openair_types.py`, `app/utils/geojson_converter.py`,
   `app/utils/kml_converter.py`, `app/utils/arc_utils.py`, `app/utils/units.py`.
   Remove `simplekml` from `pyproject.toml`, with its mypy override.
2. In `app/services/airspace_service.py`, import `convert_raw_airspace` from
   `openair.model`, `convert_airspace_to_geojson` from `openair.geojson` and
   `convert_airspace_to_kml` from `openair.kml`.
3. Keep `app/utils/airspace_colors.py` for its generators, but import
   `AIRSPACE_COLORS` and `DEFAULT_COLOR` from `openair.colors` instead of
   defining them. Once the converters are gone nothing in the app calls
   `get_airspace_color`; import it only where something still does.
4. Names can be `null` in the GeoJSON now. The map prints the name in four
   places, as `props.name` twice in `app/static/js/airspace.js` and as
   `p.name` twice in `app/static/js/side_view.js`, and each needs a fallback; `tests/test_routes.py`
   looks the unnamed airspace up as `props[""]`, which becomes `props[None]`.
5. Read `MultiPolygon` as well as `Polygon` wherever the map's JavaScript
   tests the geometry type: a shape cut at the antimeridian comes in parts.
   In `app/static/js/airspace.js` that is the lookup of the airspace under a
   click, for the popup and the side views, which otherwise misses it, and
   `isCircleFeature` with the circle sort in `addAirspaces`, which otherwise
   draws a cut circle under larger airspaces instead of on top. Keep line
   obstacles unfilled for `MultiLineString` too. xctsk-viewer step 4 gives a
   repro.
6. In `tests/test_openair_types.py`, keep `test_every_example_parses` (it
   covers the app's own example files) with the import changed, and delete the
   rest, which is ported here. `display_class` now takes `(ac, ay)`.
7. To keep conversion diagnostics, route the `openair` logger through
   `app/utils/logging_utils.py`.
8. Expect: `AC UNC` airspaces with a type such as `FIS` or `TMA` are listed
   under that type in the statistics instead of under `UNC`; airspaces above
   the ground are coloured in the KML.
9. Its ADR 0001 (map legacy classes in the app, not with
   `normalize_legacy_classes`) still describes the approach, but the mapping
   now lives in `openair.model`; the ADR should say so.
