"""Shared Census county loading and exact name/FIPS resolution for all metrics.

Names require a state and match NAME or NAMELSAD case-insensitively. Boundary
vintage remains a caller choice: water stress uses 2020; other metrics use 2023.
"""

from pathlib import Path

import geopandas as gpd


DEFAULT_DATA_DIR = Path(__file__).resolve().parents[1] / "data"
ALBERS = 5070
# Includes DC and county equivalents; excludes Alaska, Hawaii and territories.
CONUS_STATES = dict(item.split(":") for item in (
    "AL:01 AZ:04 AR:05 CA:06 CO:08 CT:09 DE:10 DC:11 FL:12 GA:13 "
    "ID:16 IL:17 IN:18 IA:19 KS:20 KY:21 LA:22 ME:23 MD:24 MA:25 "
    "MI:26 MN:27 MS:28 MO:29 MT:30 NE:31 NV:32 NH:33 NJ:34 NM:35 "
    "NY:36 NC:37 ND:38 OH:39 OK:40 OR:41 PA:42 RI:44 SC:45 SD:46 "
    "TN:47 TX:48 UT:49 VT:50 VA:51 WA:53 WV:54 WI:55 WY:56"
).split())


def load_counties(path):
    """Load Census boundaries and retain the 48 contiguous states and DC."""
    path = Path(path).resolve()
    if not path.is_file():
        raise FileNotFoundError(f"County boundary file not found: {path}")
    source = f"zip://{path}" if path.suffix.lower() == ".zip" else str(path)
    counties = gpd.read_file(source)
    required = {"STATEFP", "GEOID", "NAME", "NAMELSAD", "geometry"}
    if not required.issubset(counties.columns) or counties.crs is None:
        raise ValueError("County boundaries need a CRS and Census STATEFP/GEOID/NAME/NAMELSAD fields")
    return counties[counties["STATEFP"].isin(CONUS_STATES.values())].copy()


def select_county(counties, county, state=None):
    """Accept a five-digit FIPS code or an exact Census name plus state code."""
    county = " ".join(county.split())
    if state is not None:
        state = state.strip().upper()
        if state not in CONUS_STATES:
            raise ValueError("State must be a CONUS two-letter abbreviation (including DC)")
    if county.isdecimal():
        if len(county) != 5 or county[:2] not in CONUS_STATES.values():
            raise ValueError("Use a five-digit CONUS county FIPS code, preserving leading zeros")
        matches = counties[counties["GEOID"] == county]
    else:
        if state is None:
            raise ValueError("County names require --state, for example 'Salt Lake' --state UT")
        name = county.casefold()
        matches = counties[
            (counties["STATEFP"] == CONUS_STATES[state])
            & ((counties["NAME"].str.casefold() == name)
               | (counties["NAMELSAD"].str.casefold() == name))
        ]
    if state is not None:
        matches = matches[matches["STATEFP"] == CONUS_STATES[state]]
    if matches.empty:
        raise ValueError(f"CONUS county {county!r} not found; check its FIPS, state and boundary vintage")
    if len(matches) != 1:
        raise ValueError(f"County {county!r} is ambiguous; use its five-digit FIPS or full Census label")
    return matches.iloc[0]


def county_point(county, crs, allow_interior=True):
    """Return an EPSG:5070 centroid and method, optionally using an interior point.

    Water stress requires the centroid itself to lie inside the county; other
    metrics allow a representative interior point for concave or island counties.
    """
    geometry = county.geometry
    if (crs is None or geometry is None or geometry.is_empty or not geometry.is_valid
            or geometry.geom_type not in ('Polygon', 'MultiPolygon')):
        raise ValueError('County must have a CRS and a nonempty valid polygon')
    geometry = gpd.GeoSeries([geometry], crs=crs).to_crs(ALBERS).iloc[0]
    point = geometry.centroid
    if geometry.covers(point):
        return point, 'centroid'
    if not allow_interior:
        raise ValueError('County centroid lies outside county; no alternate point is substituted')
    return geometry.representative_point(), 'interior_point'
