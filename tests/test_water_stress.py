"""Water-stress calculations and strict source validation, using synthetic data."""

from contextlib import redirect_stderr, redirect_stdout
import csv
from io import StringIO
import json
from pathlib import Path
import sys
import tempfile
import unittest
import warnings
from unittest.mock import patch

import geopandas as gpd
from openpyxl import Workbook, load_workbook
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

    def test_cooling_read_filters_only_print_footer_warning(self):
        def read(*args, **kwargs):
            warnings.warn_explicit(
                "Cannot parse header or footer so it will be ignored", UserWarning,
                "header_footer.py", 48, module="openpyxl.worksheet.header_footer")
            warnings.warn("other workbook warning", UserWarning)
            return "cells"

        with warnings.catch_warnings(record=True) as caught:
            warnings.simplefilter("always")
            with patch.object(ws.pd, "read_excel", side_effect=read):
                self.assertEqual(ws.read_cooling_excel(self.cooling, usecols=["Plant Code"]), "cells")
        self.assertEqual([str(w.message) for w in caught], ["other workbook warning"])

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

    def test_aware_preserves_fill_method_and_rejects_invalid_counties(self):
        aware = ws.load_aware(self.aware)
        self.assertEqual(aware.loc["49049", "fill_method"], "neighbor_mean")
        for values, fips in [(("", 10), ("49035", "49049")),
                             ((-1, 10), ("49035", "49049")),
                             (("nan", 10), ("49035", "49049")),
                             ((2, 10), ("49035", "49035"))]:
            self.write_aware(values, fips)
            with self.assertRaises(ValueError):
                ws.load_aware(self.aware)

    def test_cooling_cache_keeps_unfiltered_records_for_later_zones(self):
        self.cooling_rows += [[2, "B", 2023, month, 3] for month in range(1, 13)]
        self.write_cooling()
        cache = {}
        with patch.object(ws, 'read_cooling_excel', wraps=ws.read_cooling_excel) as read:
            self.assertEqual(ws.load_cooling(self.cooling, {1}, cache=cache), {1: 12})
            self.assertEqual(ws.load_cooling(self.cooling, {2}, cache=cache), {2: 36})
            read.assert_called_once()
        self.assertEqual(len(cache['cooling']), 24)

    def test_cooling_sums_system_months_not_withdrawals_or_generators(self):
        self.cooling_rows += [[1, "B", 2023, month, 3] for month in range(1, 13)]
        self.write_cooling()
        self.assertEqual(ws.load_cooling(self.cooling, {1})[1], 48)

    def test_missing_negative_duplicate_and_incomplete_cooling_fail(self):
        original = self.cooling_rows.copy()
        for bad in [" ", -20, "nan", "inf"]:  # -20 makes the annual total negative
            self.cooling_rows = [[1, "A", 2023, 1, bad]] + original[1:]
            self.write_cooling()
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                ws.load_cooling(self.cooling, {1})
        # A negative month is a reported correction: the year is netted as reported.
        self.cooling_rows = [[1, "A", 2023, 1, -5]] + original[1:]
        self.write_cooling()
        self.assertEqual(ws.load_cooling(self.cooling, {1}), {1: 6})
        # Netting is per plant: a negative system is offset by the plant's other systems.
        self.cooling_rows = ([[1, "A", 2023, 1, -20]] + original[1:]
                             + [[1, "B", 2023, month, 2] for month in range(1, 13)])
        self.write_cooling()
        self.assertEqual(ws.load_cooling(self.cooling, {1}), {1: 15})
        # A shared system repeated per boiler with identical values counts once.
        self.cooling_rows = original + original
        self.write_cooling()
        self.assertEqual(ws.load_cooling(self.cooling, {1}), {1: 12})
        for rows in [original + [[1, "A", 2023, 1, 99]], original[:-1],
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

    def test_unresolved_plants_only_block_local_or_import_zone_counties(self):
        counties = gpd.GeoDataFrame({"GEOID": ["49035", "49049", "06037"]},
            geometry=[box(1, 1, 9, 9), box(21, 1, 29, 9), box(41, 1, 49, 9)], crs=5070)
        zones = gpd.GeoDataFrame(index=["local", "import", "remote"],
            geometry=[box(0, 0, 10, 10), box(20, 0, 30, 10), box(40, 0, 50, 10)], crs=5070)
        needed = {"local", "import"}
        ws.check_unresolved_plants({3: "06037"}, needed, counties, zones)
        for code, fips in [(4, "49035"), (5, "49049")]:
            with self.subTest(code=code), self.assertRaisesRegex(ValueError, str(code)):
                ws.check_unresolved_plants({3: "06037", code: fips}, needed, counties, zones)
        # A county crossing zones must not be assigned only by its centroid.
        counties.loc[2, "geometry"] = box(29, 1, 49, 9)
        with self.assertRaisesRegex(ValueError, "import"):
            ws.check_unresolved_plants({3: "06037"}, needed, counties, zones)
        for fips in ["99999", None]:
            with self.subTest(fips=fips), self.assertRaisesRegex(ValueError, "relevance unknown"):
                ws.check_unresolved_plants({3: fips}, needed, counties, zones)
        counties.loc[2, "geometry"] = box(100, 0, 110, 10)
        with self.assertRaisesRegex(ValueError, "no zone coverage"):
            ws.check_unresolved_plants({3: "06037"}, needed, counties, zones)

    def test_packaged_ferc_mapping_has_all_requested_codes_and_leading_zeros(self):
        mapping = ws.load_plant_counties(ws.DEFAULT_PLANT_COUNTIES)
        self.assertEqual(set(mapping.index), {1393, 7512, 10789, 55098, 55545, 56565,
            57664, 57901, 58215, 58557, 58697, 59338, 59784, 62115, 62116})
        self.assertEqual(mapping.loc[57901, "county_fips"], "06037")
        self.assertEqual(mapping.loc[1393, "county"], "Calcasieu")
        self.assertEqual(mapping.loc[59784, "balancing_authority"], "TEPC")
        self.assertIn("eia8602023.zip", mapping.loc[59784, "ba_source_url"])
        for code in [57901, 62115]:
            self.assertEqual(mapping.loc[code, "balancing_authority"], "CISO")
        for code in [58557, 59338]:
            self.assertEqual(mapping.loc[code, "balancing_authority"], "SRP")
            self.assertIn("eia8602023.zip", mapping.loc[code, "ba_source_url"])
        path = self.data / "mapping.csv"
        for text in ["plant_code,state,county,county_fips\n1,UT,Utah,49049\n1,UT,Utah,49049\n",
                     "plant_code,state,county,county_fips\n1,CA,Utah,49049\n"]:
            path.write_text(text)
            with self.assertRaises(ValueError):
                ws.load_plant_counties(path)

    def test_cli_numeric_json_and_errors_with_complete_synthetic_sources(self):
        counties = self.data / "raw/counties/cb_2020_us_county_500k.zip"
        counties.parent.mkdir(parents=True)
        # GeoJSON can be supplied explicitly; no generated ZIP is necessary.
        counties = counties.with_suffix(".geojson")
        gpd.GeoDataFrame({"GEOID": ["49035", "49051"], "STATEFP": ["49", "49"],
                          "NAME": ["Salt Lake", "Remote"],
                          "NAMELSAD": ["Salt Lake County", "Remote County"]},
                         geometry=[box(-112, 40, -111, 41), box(-109, 40, -108, 41)], crs=4326).to_file(counties)
        zones = self.data / "raw/zones/geo.generated.json"
        zones.parent.mkdir(parents=True)
        zones.write_text(json.dumps({"zoneToGeometryFeatures": {"US-TEST-A": [
            {"type": "Feature", "properties": {}, "geometry": box(-113, 39, -110, 42).__geo_interface__}
        ], "US-TEST-B": [
            {"type": "Feature", "properties": {}, "geometry": box(-109.5, 39, -107, 42).__geo_interface__}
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
                self.assertEqual(float(output.getvalue()), 1.0)
        with redirect_stdout(StringIO()), redirect_stderr(StringIO()), self.assertRaises(SystemExit) as error:
            ws.main(["99999"] + args[1:])
        self.assertEqual(error.exception.code, 2)
        self.cooling_rows += [[3, "C", 2023, month, 1] for month in range(1, 13)]
        self.write_cooling()
        errors = StringIO()
        with redirect_stdout(StringIO()), redirect_stderr(errors), self.assertRaises(SystemExit):
            ws.main(args)
        self.assertIn("Unmapped EIA plant counties: [3]", errors.getvalue())
        for extra in [["--allow-unresolved", "false"], ["--allow-unresolved", "maybe"],
                      ["--allow-unresolved"]]:
            with self.subTest(extra=extra), redirect_stderr(StringIO()), self.assertRaises(SystemExit):
                ws.main(args + extra)
        output, errors = StringIO(), StringIO()
        with redirect_stdout(output), redirect_stderr(errors):
            self.assertEqual(ws.main(args + ["--allow-unresolved", "true", "--json"]), 0)
        result = json.loads(output.getvalue())
        self.assertEqual(result["water_stress"], 5)
        self.assertTrue(result["allow_unresolved"])
        self.assertEqual(result["ignored_unresolved_plant_codes"], [3])
        self.assertIn("ignoring unresolved plants [3]", errors.getvalue())
        mapping = self.data / "plant_counties.csv"
        mapping.write_text("plant_code,state,county,county_fips\n3,UT,Remote,49051\n")
        with redirect_stdout(StringIO()), redirect_stderr(StringIO()):
            self.assertEqual(ws.main(args + ["--plant-counties", str(mapping)]), 0)
        mapping.write_text("plant_code,state,county,county_fips\n3,UT,Salt Lake,49035\n")
        errors = StringIO()
        with redirect_stdout(StringIO()), redirect_stderr(errors), self.assertRaises(SystemExit):
            ws.main(args + ["--plant-counties", str(mapping)])
        self.assertIn("3 (county 49035; zones US-TEST-A)", errors.getvalue())
        with redirect_stdout(StringIO()), redirect_stderr(StringIO()):
            self.assertEqual(ws.main(args + ["--plant-counties", str(mapping),
                                             "--allow-unresolved", "true"]), 0)
        mapping.write_text("plant_code,state,county,county_fips,balancing_authority\n3,UT,Salt Lake,49035,A\n")
        output = StringIO()
        with redirect_stdout(output), redirect_stderr(StringIO()):
            self.assertEqual(ws.main(args + ["--plant-counties", str(mapping), "--json"]), 0)
        # Include the assigned plant's 12 MG at CF 2, alongside 12 MG at CF 2
        # and 36 MG at CF 10: grid CF = 6.8 and combined CF = 4.4.
        self.assertAlmostEqual(json.loads(output.getvalue())["water_stress"], 4.4)
        mapping.write_text("plant_code,state,county,county_fips,balancing_authority\n3,UT,Salt Lake,49035,INVALID\n")
        with redirect_stdout(StringIO()), redirect_stderr(StringIO()), self.assertRaises(SystemExit):
            ws.main(args + ["--plant-counties", str(mapping)])
        payload = json.loads(power.read_text())
        payload["US-TEST-B"] = {**payload["US-TEST-A"], "zone": "US-TEST-B", "data": [
            {**payload["US-TEST-A"]["data"][0], "zone": "US-TEST-B"}]}
        power.write_text(json.dumps(payload))
        mapping.write_text("plant_code,state,county,county_fips,balancing_authority\n3,UT,Salt Lake,49035,B\n")
        output = StringIO()
        with redirect_stdout(output), redirect_stderr(StringIO()):
            self.assertEqual(ws.main(args + ["--plant-counties", str(mapping)]), 0)
        self.assertEqual(float(output.getvalue()), 1.0)
        # Existing eGRID plants with unknown BA codes must also be scoped.
        workbook = load_workbook(plants)
        workbook["PLNT23"].append([2023, "49", "051", 3, "UNKNOWN"])
        workbook.save(plants)
        with redirect_stdout(StringIO()), redirect_stderr(StringIO()):
            self.assertEqual(ws.main(args), 0)
        workbook["PLNT23"]["C5"] = "035"
        workbook.save(plants)
        workbook.close()
        with redirect_stdout(StringIO()), redirect_stderr(StringIO()), self.assertRaises(SystemExit):
            ws.main(args)
        output = StringIO()
        with redirect_stdout(output), redirect_stderr(StringIO()):
            self.assertEqual(ws.main(args + ["--allow-unresolved", "True", "--json"]), 0)
        self.assertEqual(json.loads(output.getvalue())["ignored_unresolved_plant_codes"], [3])
        # Missing consumption excludes the whole resolved plant, not just a month.
        self.cooling_rows[0][-1] = " "
        self.write_cooling()
        output, errors = StringIO(), StringIO()
        with redirect_stdout(output), redirect_stderr(errors):
            self.assertEqual(ws.main(args + ["--allow-unresolved", "true", "--json"]), 0)
        result = json.loads(output.getvalue())
        self.assertEqual(result["ignored_unresolved_plant_codes"], [1, 3])
        self.assertEqual(result["grid_water_stress"], 10)
        self.assertEqual(result["water_stress"], 6)
        self.assertIn("[1, 3]", errors.getvalue())

    def write_egrid(self, rows):
        path = self.data / "raw/egrid/egrid2023_data_rev2.xlsx"
        path.parent.mkdir(parents=True, exist_ok=True)
        workbook = Workbook()
        sheet = workbook.active
        sheet.title = "PLNT23"
        sheet.append(["Year", "State", "County", "Plant", "BA"])
        sheet.append(["YEAR", "FIPSST", "FIPSCNTY", "ORISPL", "BACODE"])
        for row in rows:
            sheet.append(row)
        workbook.save(path)
        workbook.close()
        return path

    def test_county_corrections_validate_and_fill_only_blank_codes(self):
        packaged = ws.load_county_corrections(ws.DEFAULT_COUNTY_CORRECTIONS)
        self.assertEqual(packaged, {7897: "01001", 55271: "01001", 55440: "01001",
                                    55269: "28033", 54081: "51760"})
        path = self.data / "corrections.csv"
        header = "plant_code,state,county_fips,source\n"
        for body in ["1,UT,49035,EIA\n1,UT,49035,EIA\n", "1,UT,6037,EIA\n",
                     "1,CA,49035,EIA\n", "1,UT,49035, \n"]:
            path.write_text(header + body)
            with self.subTest(body=body), self.assertRaises(ValueError):
                ws.load_county_corrections(path)
        plants = ws.pd.DataFrame({"ORISPL": [1, 2, 3], "FIPSST": ["49", "49", "49"],
                                  "FIPSCNTY": [None, "049", "000"]})
        fixed = ws.apply_county_corrections(plants, {1: "49035", 2: "49049", 3: "49035", 99: "49035"})
        self.assertEqual(fixed.FIPSCNTY.tolist(), ["035", "049", "035"])
        self.assertTrue(ws.pd.isna(plants.FIPSCNTY.iloc[0]))  # input is not modified
        for corrections in [{2: "49035"}, {1: "06037"}]:
            with self.subTest(corrections=corrections), self.assertRaisesRegex(ValueError, "conflicts"):
                ws.apply_county_corrections(plants, corrections)

    def test_international_imports_are_excluded_and_reported(self):
        flows = {"US-A": {"production": 100, "imports": {"US-B": 50, "CA-QC": 50, "MX-BC": 0},
                          "exports": 0},
                 "US-B": {"production": 100, "imports": {}, "exports": 0}}
        self.assertEqual(ws.required_zones("US-A", flows), {"US-A", "US-B"})
        self.assertEqual(ws.required_zones("local", {"local": {"imports": {"source": 1}}}),
                         {"local", "source"})
        self.assertTrue(ws.is_international("CA-QC") and ws.is_international("MX"))
        self.assertFalse(ws.is_international("US-NW-BPAT") or ws.is_international("source"))
        local = {"US-A": {"water": 10, "weighted_water": 20}, "US-B": {"water": 10, "weighted_water": 100}}
        result = ws.grid_stress("US-A", flows, local)
        # US sources only: 10 MG at CF 2 locally, 5 MG at CF 10 imported.
        self.assertAlmostEqual(result["grid_water_stress"], (20 + 50) / 15)
        self.assertEqual(result["excluded_international_imports"], ["CA-QC"])
        self.assertAlmostEqual(result["excluded_international_import_share"], 0.25)
        self.assertEqual(result["source_zones"], ["US-A", "US-B"])

    def test_zero_cooling_zone_contributes_no_water_but_omitted_plants_still_fail(self):
        flows = {"US-TEST-A": {"production": 100, "imports": {"US-TEST-B": 100}, "exports": 0,
                               "possibly_thermal": 100},
                 "US-TEST-B": {"production": 100, "imports": {}, "exports": 0, "possibly_thermal": 0}}
        aware = ws.load_aware(self.aware)
        corrections = self.data / "corrections.csv"
        corrections.write_text("plant_code,state,county_fips,source\n1,UT,49035,EIA-860\n")
        # Plant 1 has a blank eGRID county code that the correction fills.
        plants = self.write_egrid([[2023, "49", None, 1, "A"]])
        args = (flows, aware, plants, self.cooling, ws.DEFAULT_PLANT_COUNTIES, None, None)
        local, _, ignored = ws.local_water({"US-TEST-A", "US-TEST-B"}, *args,
                                           county_corrections_path=corrections)
        self.assertEqual(local["US-TEST-A"], {"water": 12, "weighted_water": 24, "cooling_plants": 1})
        self.assertEqual(local["US-TEST-B"], {"water": 0.0, "weighted_water": 0.0, "cooling_plants": 0})
        self.assertEqual(ignored, [])
        result = ws.grid_stress("US-TEST-A", flows, local)
        self.assertEqual(result["grid_water_stress"], 2)
        self.assertEqual(result["zero_cooling_source_zones"], ["US-TEST-B"])
        with self.assertRaisesRegex(ValueError, "AWARE-US"):  # blank county without a correction
            ws.local_water({"US-TEST-A"}, *args, county_corrections_path=None)
        # Without plants, a zone with thermal/unknown generation (or an unreported mix) is missing.
        for thermal in (5, None):
            flows["US-TEST-B"]["possibly_thermal"] = thermal
            local, _, _ = ws.local_water({"US-TEST-A", "US-TEST-B"}, *args, county_corrections_path=corrections)
            with self.subTest(thermal=thermal):
                self.assertNotIn("US-TEST-B", local)
        flows["US-TEST-B"]["possibly_thermal"] = 0
        # A zone whose only plant is omitted as unresolved is missing, not zero.
        self.write_egrid([[2023, "49", "035", 1, "A"], [2023, "49", "049", 2, "B"]])
        self.cooling_rows += [[2, "B", 2023, month, " "] for month in range(1, 13)]
        self.write_cooling()
        local, _, ignored = ws.local_water({"US-TEST-A", "US-TEST-B"}, *args, allow_unresolved=True)
        self.assertNotIn("US-TEST-B", local)
        self.assertEqual(ignored, [2])
        with self.assertRaisesRegex(ValueError, "US-TEST-B"):
            ws.grid_stress("US-TEST-A", flows, local)
        # An explicit estimate replaces the incomplete plant's records, even in strict mode.
        estimates = self.data / "estimates.csv"
        estimates.write_text("plant_code,annual_mgal,method,source\n2,30,peer median,EIA\n")
        local, _, ignored = ws.local_water({"US-TEST-A", "US-TEST-B"}, *args,
                                           cooling_estimates_path=estimates)
        self.assertEqual(ignored, [])
        self.assertEqual(local["US-TEST-B"]["water"], 30)
        self.assertEqual(local["US-TEST-A"]["water"], 12)
        for body in ["2,30,peer median,EIA\n2,30,peer median,EIA\n", "2,30, ,EIA\n", "2,-1,peer median,EIA\n"]:
            estimates.write_text("plant_code,annual_mgal,method,source\n" + body)
            with self.subTest(body=body), self.assertRaises(ValueError):
                ws.load_cooling_estimates(estimates)

    def test_power_loading_records_possibly_thermal_generation(self):
        path = self.data / "power.json"
        row = {"zone": "US-TEST-A", "datetime": "2023-01-01T00:00:00Z", "powerProductionTotal": 100,
               "powerImportBreakdown": {}, "powerExportTotal": 0,
               "powerProductionBreakdown": {"hydro": 60, "gas": 30, "unknown": 10, "coal": None}}
        payload = {"zone": "US-TEST-A", "temporalGranularity": "yearly", "aggregationPeriod": "yearly",
                   "data": [row]}
        path.write_text(json.dumps({"US-TEST-A": payload}))
        self.assertEqual(ws.load_flows(path)["US-TEST-A"]["possibly_thermal"], 40)
        row["powerProductionBreakdown"] = {"hydro": 100, "solar": 5}
        path.write_text(json.dumps({"US-TEST-A": payload}))
        self.assertEqual(ws.load_flows(path)["US-TEST-A"]["possibly_thermal"], 0)

    def test_plant_zone_overrides_validate_and_reassign_matching_ba(self):
        self.assertEqual(ws.load_zone_overrides(ws.DEFAULT_ZONE_OVERRIDES), {2706: ("CPLE", "CPLW")})
        path = self.data / "overrides.csv"
        header = "plant_code,egrid_ba,ba,source\n"
        for body in ["1,A,B,EIA\n1,A,B,EIA\n", "1,A, ,EIA\n", "1,A,B,\n"]:
            path.write_text(header + body)
            with self.subTest(body=body), self.assertRaises(ValueError):
                ws.load_zone_overrides(path)
        plants = ws.pd.DataFrame({"ORISPL": [1, 2], "BACODE": ["A", "A"]})
        self.assertEqual(ws.apply_zone_overrides(plants, {1: ("A", "B"), 99: ("A", "B")}).BACODE.tolist(),
                         ["B", "A"])
        self.assertEqual(plants.BACODE.tolist(), ["A", "A"])  # input is not modified
        with self.assertRaisesRegex(ValueError, "review"):
            ws.apply_zone_overrides(plants, {1: ("C", "B")})
        # The override moves the plant's water into the assigned zone.
        flows = {"US-TEST-A": {"production": 100, "imports": {}, "exports": 0, "possibly_thermal": 100},
                 "US-TEST-B": {"production": 100, "imports": {}, "exports": 0, "possibly_thermal": 100}}
        egrid = self.write_egrid([[2023, "49", "035", 1, "A"]])
        path.write_text(header + "1,A,B,Electricity Maps\n")
        local, _, _ = ws.local_water({"US-TEST-A", "US-TEST-B"}, flows, ws.load_aware(self.aware), egrid,
                                     self.cooling, ws.DEFAULT_PLANT_COUNTIES, None, None,
                                     zone_overrides_path=path)
        self.assertEqual(set(local), {"US-TEST-B"})
        self.assertEqual(local["US-TEST-B"]["water"], 12)

    def test_allow_missing_consumption_excludes_whole_plants(self):
        original = self.cooling_rows.copy()
        good = [[2, "B", 2023, month, 3] for month in range(1, 13)]
        for missing in [None, " ", float("nan")]:
            self.cooling_rows = [[1, "A", 2023, 1, missing]] + original[1:] + good
            self.write_cooling()
            with self.subTest(missing=missing):
                self.assertEqual(ws.load_cooling(self.cooling, {1, 2}, True), {2: 36})
                with self.assertRaises(ValueError):
                    ws.load_cooling(self.cooling, {1, 2})
        self.cooling_rows = original[:-1] + good
        self.write_cooling()
        self.assertEqual(ws.load_cooling(self.cooling, {1, 2, 3}, True), {2: 36})
        for bad in [-20, "invalid", "inf"]:
            self.cooling_rows = [[1, "A", 2023, 1, bad]] + original[1:] + good
            self.write_cooling()
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                ws.load_cooling(self.cooling, {1, 2}, True)
        self.cooling_rows = original + [[1, "A", 2023, 1, 99]] + good
        self.write_cooling()
        with self.assertRaises(ValueError):
            ws.load_cooling(self.cooling, {1, 2}, True)


if __name__ == "__main__":
    unittest.main()
