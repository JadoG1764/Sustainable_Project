"""Synthetic tests; no ignored raw data or network access required."""

import importlib.util
import json
from pathlib import Path
import tempfile
import sys
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import unittest

import county_resolution as counties

import geopandas as gpd
from shapely.geometry import box

SPEC = importlib.util.spec_from_file_location(
    "carbon_intensity", Path(__file__).resolve().parents[1] / "scripts/carbon_intensity.py"
)
ci = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(ci)


def record(value=200):
    return {"zone": "US-TEST", "datetime": "2023-01-01T00:00:00.000Z",
            "carbonIntensity": value, "flowTraced": True,
            "emissionFactorType": "lifecycle", "isEstimated": False}


class CarbonLoadingTests(unittest.TestCase):
    def load(self, row, **overrides):
        payload = {"zone": "US-TEST", "data": [row],
                   "temporalGranularity": "yearly", "aggregationPeriod": "yearly"}
        payload.update(overrides)
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "carbon.json"
            path.write_text(json.dumps({"US-TEST": payload}))
            return ci.load_carbon(path)

    def test_annual_value_including_zero(self):
        self.assertEqual(self.load(record(0))["US-TEST"]["carbonIntensity"], 0)

    def test_invalid_values_fail_instead_of_becoming_zero(self):
        for value in [None, True, -1, float("nan"), float("inf"), "200"]:
            with self.subTest(value=value), self.assertRaises(ValueError):
                self.load(record(value))

    def test_wrong_basis_year_zone_and_granularity_fail(self):
        for key, value in [("flowTraced", False), ("emissionFactorType", "direct"),
                           ("datetime", "2022-01-01T00:00:00Z"), ("zone", "US-OTHER")]:
            row = record()
            row[key] = value
            with self.subTest(key=key), self.assertRaises(ValueError):
                self.load(row)
        with self.assertRaises(ValueError):
            self.load(record(), temporalGranularity="monthly")

    def test_missing_or_duplicate_year_fails(self):
        for rows in [[], [record(), record()]]:
            with self.subTest(rows=rows), self.assertRaises(ValueError):
                self.load(record(), data=rows)


class CountyMappingTests(unittest.TestCase):
    def setUp(self):
        self.counties = gpd.GeoDataFrame({
            "STATEFP": ["49", "24", "24"], "GEOID": ["49035", "24005", "24510"],
            "NAME": ["Salt Lake", "Baltimore", "Baltimore"],
            "NAMELSAD": ["Salt Lake County", "Baltimore County", "Baltimore city"],
        }, geometry=[box(0, 0, 100, 100)] * 3, crs=5070)
        self.zones = gpd.GeoDataFrame({"zone": ["US-TEST"], "area_m2": [40000]},
                                      geometry=[box(-50, -50, 150, 150)], crs=5070).set_index("zone")
        self.carbon = {"US-TEST": record()}

    def lookup(self, **kwargs):
        return ci.county_carbon_intensity(self.counties.iloc[0], self.counties.crs,
                                         self.zones, self.carbon, **kwargs)

    def test_fips_and_names_resolve_same_county(self):
        for county, state in [("49035", None), ("salt lake", "ut"), ("Salt Lake County", "UT")]:
            with self.subTest(county=county):
                self.assertEqual(counties.select_county(self.counties, county, state)["GEOID"], "49035")

    def test_invalid_nonconus_and_ambiguous_inputs_fail(self):
        for county, state in [("2035", None), ("02013", None), ("15001", None),
                              ("72001", None), ("99999", None), ("Salt Lake", None),
                              ("49035", "CA"), ("49035", "HI"), ("Baltimore", "MD")]:
            with self.subTest(county=county, state=state), self.assertRaises(ValueError):
                counties.select_county(self.counties, county, state)
        self.assertEqual(counties.select_county(self.counties, "Baltimore city", "MD")["GEOID"], "24510")

    def test_contained_point_inherits_value_and_metadata(self):
        result = self.lookup()
        self.assertEqual(result["carbon_intensity"], 200)
        self.assertEqual(result["unit"], "gCO2eq/kWh")
        self.assertEqual(result["point_method"], "centroid")
        self.assertEqual(result["mapping_method"], "point_in_zone")
        self.assertEqual(result["distance_to_zone_km"], 0)

    def test_centroid_outside_county_uses_interior_point(self):
        # A donut has a centroid in its hole.
        self.counties.loc[0, "geometry"] = box(0, 0, 100, 100).difference(box(10, 10, 90, 90))
        self.assertEqual(self.lookup()["point_method"], "interior_point")

    def test_nearest_zone_distance_and_cutoff(self):
        self.zones.geometry = [box(1050, 0, 1100, 100)]
        result = self.lookup()
        self.assertEqual(result["mapping_method"], "nearest_zone")
        self.assertAlmostEqual(result["distance_to_zone_km"], 1)
        for distance in [0, 0.5, -1, float("nan")]:
            with self.subTest(distance=distance), self.assertRaises(ValueError):
                self.lookup(max_distance_km=distance)

    def test_overlapping_zone_selection_is_deterministic(self):
        self.zones.loc["US-SMALL"] = [10000, box(0, 0, 100, 100)]
        self.carbon["US-SMALL"] = {**record(100), "zone": "US-SMALL"}
        result = self.lookup()
        self.assertEqual(result["zone"], "US-SMALL")
        self.assertEqual(result["candidate_zones"], ["US-SMALL", "US-TEST"])

    def test_missing_selected_zone_does_not_use_nearby_value(self):
        self.carbon.clear()
        with self.assertRaisesRegex(ValueError, "refusing to substitute"):
            self.lookup()

    def test_geography_loader_uses_features_not_convex_hulls(self):
        payload = {"zoneToGeometryFeatures": {
            "US-TEST": [{"type": "Feature", "properties": {},
                         "geometry": box(-112, 40, -111, 41).__geo_interface__}],
            "US-HI": [{"type": "Feature", "properties": {},
                       "geometry": box(-156, 19, -155, 20).__geo_interface__}],
        }, "convexhulls": {"US-FAKE": {}}}
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "zones.json"
            path.write_text(json.dumps(payload))
            zones = ci.load_zones(path)
        self.assertEqual(list(zones.index), ["US-TEST"])
        self.assertEqual(zones.crs.to_epsg(), 5070)


if __name__ == "__main__":
    unittest.main()
