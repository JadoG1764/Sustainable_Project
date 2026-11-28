"""Water-stress calculations and strict source validation, using synthetic data."""

from contextlib import redirect_stderr, redirect_stdout
import csv
from io import StringIO
import json
from pathlib import Path
import sys
import tempfile
import unittest

import geopandas as gpd
from openpyxl import Workbook
from shapely.geometry import box

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import water_stress as ws


class WaterStressTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.data = Path(self.temp.name)
        self.aware = self.data / "processed/aware_us_county_filled.csv"
        self.write_aware()
        self.cooling = self.data / "raw/eia_cooling_water/Cooling_Boiler_Generator_Data_Summary_2023.xlsx"
        self.cooling_rows = [[1, "A", 2023, month, 1] for month in range(1, 13)]
        self.write_cooling()

    def write_aware(self, values=(2, 10), fips=("49035", "49049")):
        self.aware.parent.mkdir(parents=True, exist_ok=True)
        with self.aware.open("w", newline="") as handle:
            writer = csv.writer(handle)
            writer.writerow(["fips", "NAME", "STUSPS", "annual_cf", "fill_method"])
            writer.writerows([
                [fips[0], "Salt Lake", "UT", values[0], "aware_us"],
                [fips[1], "Utah", "UT", values[1], "neighbor_mean"],
            ])

    def write_cooling(self):
        self.cooling.parent.mkdir(parents=True, exist_ok=True)
        workbook = Workbook()
        sheet = workbook.active
        sheet.title = "Summary"
        sheet.append(["EIA summary"])
        sheet.append([])
        sheet.append(["Plant Code", "Cooling ID", "Year", "Month",
                      "Water Consumption Volume (Million Gallons)"])
        for row in self.cooling_rows:
            sheet.append(row)
        workbook.save(self.cooling)
        workbook.close()

    def test_power_loading_rejects_invalid_year_basis_and_values(self):
        path = self.data / "power.json"
        row = {"zone": "US-TEST-A", "datetime": "2023-01-01T00:00:00Z",
               "powerProductionTotal": 100, "powerImportBreakdown": {}, "powerExportTotal": 0}
        payload = {"zone": "US-TEST-A", "temporalGranularity": "yearly",
                   "aggregationPeriod": "yearly", "data": [row]}
        path.write_text(json.dumps({"US-TEST-A": payload}))
        self.assertEqual(ws.load_flows(path)["US-TEST-A"]["production"], 100)
        for key, value in [("datetime", "2022-01-01"), ("datetime", "2023-bad"),
                           ("powerProductionTotal", -1), ("powerExportTotal", None),
                           ("powerImportBreakdown", {"other": -1})]:
            payload["data"] = [{**row, key: value}]
            path.write_text(json.dumps({"US-TEST-A": payload}))
            with self.subTest(key=key, value=value), self.assertRaises(ValueError):
                ws.load_flows(path)
        payload["data"] = [row, row]
        path.write_text(json.dumps({"US-TEST-A": payload}))
        with self.assertRaises(ValueError):
            ws.load_flows(path)
        payload.update(data=[row], temporalGranularity="monthly")
        path.write_text(json.dumps({"US-TEST-A": payload}))
        with self.assertRaises(ValueError):
            ws.load_flows(path)

    def test_county_lookup_accepts_fips_and_name_and_preserves_fill_method(self):
        aware = ws.load_aware(self.aware)
        for name, state in [("49035", None), ("salt lake", "ut"), ("Salt Lake County", "UT")]:
            self.assertEqual(ws.select_site(aware, name, state).name, "49035")
        self.assertEqual(ws.select_site(aware, "49049")["fill_method"], "neighbor_mean")

    def test_invalid_missing_nonconus_and_mismatched_counties_fail(self):
        aware = ws.load_aware(self.aware)
        for name, state in [("4903", None), ("02013", None), ("99999", None),
                            ("Salt Lake", None), ("49035", "CA")]:
            with self.subTest(name=name), self.assertRaises(ValueError):
                ws.select_site(aware, name, state)
        for values, fips in [(("", 10), ("49035", "49049")),
                             ((-1, 10), ("49035", "49049")),
                             (("nan", 10), ("49035", "49049")),
                             ((2, 10), ("49035", "49035"))]:
            self.write_aware(values, fips)
            with self.assertRaises(ValueError):
                ws.load_aware(self.aware)

    def test_cooling_sums_system_months_not_withdrawals_or_generators(self):
        self.cooling_rows += [[1, "B", 2023, month, 3] for month in range(1, 13)]
        self.write_cooling()
        self.assertEqual(ws.load_cooling(self.cooling, {1})[1], 48)

    def test_missing_negative_duplicate_and_incomplete_cooling_fail(self):
        original = self.cooling_rows.copy()
        for bad in [" ", -1, "nan"]:
            self.cooling_rows = [[1, "A", 2023, 1, bad]] + original[1:]
            self.write_cooling()
            with self.assertRaises(ValueError):
                ws.load_cooling(self.cooling, {1})
        for rows in [original + original[:1], original[:-1],
                     [[1, "A", 2022, 1, 1]] + original[1:]]:
            self.cooling_rows = rows
            self.write_cooling()
            with self.assertRaises(ValueError):
                ws.load_cooling(self.cooling, {1})
        self.cooling_rows = original
        self.write_cooling()
        with self.assertRaises(ValueError):
            ws.load_cooling(self.cooling, {2})

    def test_consumption_weighted_grid_includes_imports_and_removes_exports(self):
        flows = {
            "local": {"production": 100, "imports": {"source": 50}, "exports": 30},
            "source": {"production": 200, "imports": {"untraced": 100}, "exports": 0},
        }
        # Local water intensity 0.1 MG/MWh; imported intensity 0.4 MG/MWh.
        local = {"local": {"water": 10, "weighted_water": 20},
                 "source": {"water": 80, "weighted_water": 800}}
        result = ws.grid_stress("local", flows, local)
        self.assertAlmostEqual(result["grid_water_stress"], (10 * 2 + 20 * 10) / 30)
        self.assertAlmostEqual(result["retained_water_mgal"], 24)
        self.assertEqual(result["source_zones"], ["local", "source"])

    def test_unavailable_import_zero_water_and_invalid_flows_fail(self):
        flows = {"a": {"production": 100, "imports": {"missing": 10}, "exports": 0}}
        with self.assertRaises(ValueError):
            ws.grid_stress("a", flows, {"a": {"water": 10, "weighted_water": 20}})
        flows["a"]["imports"] = {}
        with self.assertRaises(ValueError):
            ws.grid_stress("a", flows, {"a": {"water": 0, "weighted_water": 0}})
        for exports in [-1, 100, float("nan")]:
            flows["a"]["exports"] = exports
            with self.assertRaises(ValueError):
                ws.grid_stress("a", flows, {"a": {"water": 10, "weighted_water": 20}})

    def test_zone_mapping_requires_direct_unique_match(self):
        county = gpd.GeoDataFrame({"GEOID": ["49035"]}, geometry=[box(0, 0, 10, 10)], crs=5070)
        zones = gpd.GeoDataFrame(index=["US-TEST-A"], geometry=[box(-1, -1, 11, 11)], crs=5070)
        self.assertEqual(ws.site_zone(county.iloc[0], county.crs, zones), "US-TEST-A")
        zones.geometry = [box(11, 0, 20, 10)]
        with self.assertRaises(ValueError):
            ws.site_zone(county.iloc[0], county.crs, zones)
        zones.geometry = [box(-1, -1, 11, 11)]
        zones.loc["US-TEST-B"] = [box(-2, -2, 12, 12)]
        with self.assertRaises(ValueError):
            ws.site_zone(county.iloc[0], county.crs, zones)

    def test_cli_numeric_json_and_errors_with_complete_synthetic_sources(self):
        counties = self.data / "raw/counties/cb_2020_us_county_500k.zip"
        counties.parent.mkdir(parents=True)
        # GeoJSON can be supplied explicitly; no generated ZIP is necessary.
        counties = counties.with_suffix(".geojson")
        gpd.GeoDataFrame({"GEOID": ["49035"], "STATEFP": ["49"],
                          "NAME": ["Salt Lake"], "NAMELSAD": ["Salt Lake County"]},
                         geometry=[box(-112, 40, -111, 41)], crs=4326).to_file(counties)
        zones = self.data / "raw/zones/geo.generated.json"
        zones.parent.mkdir(parents=True)
        zones.write_text(json.dumps({"zoneToGeometryFeatures": {"US-TEST-A": [
            {"type": "Feature", "properties": {}, "geometry": box(-113, 39, -110, 42).__geo_interface__}
        ]}}))
        power = self.data / "raw/electricitymaps/power_breakdown_2023_yearly.json"
        power.parent.mkdir(parents=True)
        power.write_text(json.dumps({"US-TEST-A": {"zone": "US-TEST-A",
            "temporalGranularity": "yearly", "aggregationPeriod": "yearly", "data": [{
                "zone": "US-TEST-A", "datetime": "2023-01-01T00:00:00Z",
                "powerProductionTotal": 100, "powerImportBreakdown": {}, "powerExportTotal": 0,
            }]}}))
        plants = self.data / "raw/egrid/egrid2023_data_rev2.xlsx"
        plants.parent.mkdir(parents=True)
        workbook = Workbook()
        sheet = workbook.active
        sheet.title = "PLNT23"
        sheet.append(["Year", "State", "County", "Plant", "BA"])
        sheet.append(["YEAR", "FIPSST", "FIPSCNTY", "ORISPL", "BACODE"])
        sheet.append([2023, "49", "035", 1, "A"])
        sheet.append([2023, "49", "049", 2, "A"])
        workbook.save(plants)
        workbook.close()
        self.cooling_rows += [[2, "B", 2023, month, 3] for month in range(1, 13)]
        self.write_cooling()
        args = ["49035", "--data-dir", str(self.data), "--counties", str(counties)]
        for extra in [[], ["--json"]]:
            output = StringIO()
            with redirect_stdout(output), redirect_stderr(StringIO()):
                self.assertEqual(ws.main(args + extra), 0)
            if extra:
                result = json.loads(output.getvalue())
                self.assertEqual(result["site_water_stress"], 2)
                self.assertEqual(result["grid_water_stress"], 8)
                self.assertEqual(result["water_stress"], 5)
                self.assertEqual(result["grid_fill_methods"], ["aware_us", "neighbor_mean"])
                self.assertEqual(result["site_fill_method"], "aware_us")
            else:
                self.assertEqual(float(output.getvalue()), 5)
        with redirect_stdout(StringIO()), redirect_stderr(StringIO()), self.assertRaises(SystemExit) as error:
            ws.main(["99999"] + args[1:])
        self.assertEqual(error.exception.code, 2)
        self.cooling_rows += [[3, "C", 2023, month, 1] for month in range(1, 13)]
        self.write_cooling()
        errors = StringIO()
        with redirect_stdout(StringIO()), redirect_stderr(errors), self.assertRaises(SystemExit):
            ws.main(args)
        self.assertIn("EIA plants missing from eGRID: [3]", errors.getvalue())


if __name__ == "__main__":
    unittest.main()
