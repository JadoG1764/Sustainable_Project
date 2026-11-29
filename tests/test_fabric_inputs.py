"""Source matching and unit conversions for the FABRIC subregion pipeline."""
import csv
import io
import math
from pathlib import Path
import sys
import tempfile
import unittest
import zipfile

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'scripts'))
import prepare_fabric_inputs as prep
import run_fabric_obi as obi


def plant(**changes):
    return {'PNAME': 'Test generator', 'SUBRGN': 'NWPP', 'PLNGENAN': 1000,
            'PLHTIAN': 100, 'PLPRMFL': 'NG', 'PLFUELCT': 'GAS',
            'CHPFLAG': None, 'ELCALLOC': None, **changes}


def nei(**changes):
    return {'FACILITY_ID': '10', 'UNIT_ID': '20', 'REL_POINT_ID': '30',
            'PROCESS_ID': '40', 'SCC': '20100201', 'ANN_VALUE': '2',
            'ORIS_FACILITY_CODE': '1', 'ORIS_BOILER_ID': 'A', 'CALC_YEAR': '2023', **changes}


class Nh3Tests(unittest.TestCase):
    def match(self, rows, units=None, crosswalk=None):
        return prep.match_nei_nh3(rows, {'1': plant()}, units or set(), crosswalk or {})

    def test_nei_zero_is_observed_but_absence_is_not(self):
        values, methods, _ = self.match([nei(ANN_VALUE='0')])
        rows = prep.build_nh3({'1': plant(), '2': plant()}, values, methods, {})
        self.assertEqual([r['nh3_source'] for r in rows], ['nei_2023', 'unresolved'])

    def test_industrial_nh3_requires_unit_match(self):
        row = nei(SCC='30600001')
        self.assertEqual(dict(self.match([row])[0]), {})
        self.assertEqual(self.match([row], {('1', 'A')})[0]['1'], 2)

    def test_unique_historical_unit_match_and_conflicting_id(self):
        crosswalk = {('10', '20'): {('1', 'A')}}
        row = nei(ORIS_FACILITY_CODE='', ORIS_BOILER_ID='', SCC='10200601')
        self.assertEqual(self.match([row], {('1', 'A')}, crosswalk)[0]['1'], 2)
        self.assertEqual(dict(self.match([{**row, 'ORIS_FACILITY_CODE': '99'}],
                                        {('1', 'A')}, crosswalk)[0]), {})

    def test_ambiguous_facility_crosswalk_not_duplicated(self):
        crosswalk = {('10', '90'): {('1', 'A')}, ('10', '91'): {('2', 'B')}}
        self.assertEqual(dict(self.match([nei(ORIS_FACILITY_CODE='')], crosswalk=crosswalk)[0]), {})

    def test_duplicate_process_and_bad_mass_fail(self):
        for rows in ([nei(), nei()], [nei(ANN_VALUE='nan')], [nei(ANN_VALUE='-1')]):
            with self.subTest(rows=rows), self.assertRaises(ValueError):
                self.match(rows)

    def test_chp_allocation_and_2021_rate_scaled_by_2023_generation(self):
        rows = prep.build_nh3({'1': plant(CHPFLAG='Yes', ELCALLOC=.4), '2': plant()},
                              {'1': 10}, {}, {'2': .2})
        self.assertEqual(rows[0]['electricity_nh3_short_tons'], 4)
        self.assertAlmostEqual(rows[1]['electricity_nh3_short_tons'], .1)
        self.assertEqual(rows[1]['nh3_source'], 'egrid_2021_plant_rate_proxy')

    def test_missing_chp_allocation_uses_proxy_or_stays_unresolved(self):
        for fallback, expected in [({}, 'unresolved'), ({'1': .1}, 'egrid_2021_plant_rate_proxy')]:
            row = prep.build_nh3({'1': plant(CHPFLAG='Yes')}, {'1': 1}, {}, fallback)[0]
            self.assertEqual(row['nh3_source'], expected)

    def test_noncombustion_zero_and_missing_thermal_heat_are_distinct(self):
        rows = prep.build_nh3({'1': plant(PLFUELCT='SOLAR', PLPRMFL='SUN', PLHTIAN=None),
                               '2': plant(PLHTIAN=None),
                               '3': plant(PLHTIAN=None, PLPRMFL='GEO', PLFUELCT='GEOTHERMAL')}, {}, {}, {})
        self.assertEqual([r['nh3_source'] for r in rows],
                         ['no_reported_combustion', 'unresolved', 'unresolved'])

    def test_unresolved_plant_is_zero_but_remains_flagged(self):
        audit = prep.build_nh3({'1': plant()}, {}, {}, {})
        self.assertEqual(audit[0]['nh3_source'], 'unresolved')
        self.assertEqual(audit[0]['electricity_nh3_short_tons'], 0)
        regions = {'NWPP': {'SRNAME': 'Northwest', 'SRNGENAN': 1000,
                            'SRNOXRTA': 2, 'SRSO2RTA': 1}}
        row = next(r for r in prep.prepare_inputs(regions, audit) if r['pollutant'] == 'NH3')
        self.assertEqual(row['rate_g_per_kwh'], 0)
        self.assertEqual(row['nh3_unresolved_zero_plants'], 1)

    def test_region_denominator_chp_proxy_and_mass_conversion(self):
        regions = {'NWPP': {'SRNAME': 'Northwest', 'SRNGENAN': 2000,
                            'SRNOXRTA': 2, 'SRSO2RTA': 1}}
        audit = prep.build_nh3({'1': plant(), '2': plant()}, {'1': 1}, {}, {'2': 2})
        rows = prep.prepare_inputs(regions, audit)
        row = next(r for r in rows if r['fabric_pollutant'] == 'NH3')
        self.assertEqual(row['rate_lb_per_mwh'], 2)
        self.assertEqual(row['source_year'], '2023;2021')
        self.assertEqual(row['nh3_proxy_generation_fraction'], .5)
        self.assertAlmostEqual(row['annual_emissions_kg'], 2 * .45359237 * 613200)
        self.assertEqual(next(r for r in rows if r['pollutant'] == 'SO2')['fabric_pollutant'], 'SOx')

    def test_stream_requires_2023_short_ton_metadata_and_filters_pollutants(self):
        for year in (2023, 2021):
            with tempfile.TemporaryDirectory() as folder:
                path = Path(folder) / 'nei.zip'
                output = io.StringIO()
                output.write(f'#FORMAT=FF10_POINT\n#YEAR={year}\n#VALUE_UNITS=TON\n')
                writer = csv.DictWriter(output, fieldnames=['POLL', *prep.NEI_FIELDS])
                writer.writeheader()
                writer.writerow({'POLL': 'NH3', **nei()})
                writer.writerow({'POLL': 'SO2', **nei()})
                with zipfile.ZipFile(path, 'w') as archive:
                    archive.writestr('point.csv', output.getvalue())
                if year == 2023:
                    self.assertEqual(len(list(prep.read_nei_nh3(path))), 1)
                else:
                    with self.assertRaises(ValueError):
                        list(prep.read_nei_nh3(path))


class AllocationRecoveryTests(unittest.TestCase):
    def test_heat_proxy_scales_matched_unit_heat_and_applies_chp_once(self):
        from unittest.mock import patch
        current = [{'ORISPL': '1', 'UNITID': 'A', 'HTIAN': 200,
                    'FUELU1': 'NG', 'PRMVR': 'CT'}]
        prior = [{'YEAR': 2021, 'ORISPL': '1', 'UNITID': 'A', 'HTIAN': 100,
                  'FUELU1': 'NG', 'PRMVR': 'CT', 'NH3AN': 2}]
        def source(path, sheet):
            return iter(prior if sheet == '2021 NH3 Unit-level Data' else current)
        plants = {'1': plant(CHPFLAG='Yes', ELCALLOC=.25)}
        with patch.object(prep, 'workbook_rows', side_effect=source):
            self.assertEqual(prep.load_heat_proxies(None, None, plants)['1'], 1)
            current.append({'ORISPL': '1', 'UNITID': 'B', 'HTIAN': 1,
                            'FUELU1': 'NG', 'PRMVR': 'CT'})
            self.assertEqual(prep.load_heat_proxies(None, None, plants), {})
            current.pop()
            current[0]['FUELU1'] = 'DFO'
            self.assertEqual(prep.load_heat_proxies(None, None, plants), {})

    def test_reviewed_frs_waste_process_chp_and_ambiguous_sites(self):
        row = {'plant_code': '1', 'POLL': 'NH3', 'CALC_YEAR': '2023',
               'oris_count_sharing_eis': '1', 'FACILITY_ID': '10', 'UNIT_ID': '20',
               'REL_POINT_ID': '30', 'PROCESS_ID': '40', 'SCC': '50100105', 'ANN_VALUE': '5.22'}
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / 'process.csv'
            prep.write_csv(path, [row])
            plants = {'1': plant(PLPRMFL='MSW', CHPFLAG='Yes', ELCALLOC=.241191)}
            observed = prep.load_reviewed_frs_processes(path, plants)
            self.assertAlmostEqual(prep.build_nh3(plants, observed, {}, {})[0]['electricity_nh3_short_tons'], 1.25901702)
            prep.write_csv(path, [{**row, 'oris_count_sharing_eis': '2'}])
            self.assertEqual(prep.load_reviewed_frs_processes(path, plants), {})
            prep.write_csv(path, [{**row, 'SCC': '30600801'}])
            self.assertEqual(prep.load_reviewed_frs_processes(path, plants), {})
            prep.write_csv(path, [row, row])
            with self.assertRaisesRegex(ValueError, 'duplicate'):
                prep.load_reviewed_frs_processes(path, plants)


class FabricRunnerTests(unittest.TestCase):
    def rows(self):
        regions = {code: {'SRNAME': code, 'SRNGENAN': 1000,
                         'SRNOXRTA': .2, 'SRSO2RTA': .1} for code in prep.CONUS_SUBREGIONS}
        audit = [{'subregion': code, 'electricity_nh3_short_tons': .1,
                  'nh3_source': 'nei_2023', 'generation_mwh': 1000} for code in regions]
        return prep.prepare_inputs(regions, audit)

    def load(self, rows):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / 'inputs.csv'
            prep.write_csv(path, rows)
            return obi.read_inputs(path)

    def test_complete_subregion_inputs_and_missing_duplicate_inconsistent_rows(self):
        rows = self.rows()
        self.assertEqual(len(self.load(rows)), 22)
        for bad in [rows[:-1], rows + [rows[0]],
                    [{**rows[0], 'annual_emissions_kg': 0}, *rows[1:]],
                    [{**rows[0], 'rate_g_per_kwh': math.nan}, *rows[1:]]]:
            with self.subTest(bad=bad[:1]), self.assertRaises(ValueError):
                self.load(bad)

    def test_bundled_fabric_impact_scales_with_energy_and_pollutants(self):
        # Exercise the real model when its ignored local archive is available.
        path = Path(__file__).resolve().parents[1] / 'data/raw/fabric/FABRIC-master.zip'
        if not path.exists():
            self.skipTest('Bundled local FABRIC archive unavailable')
        fabric, _ = obi.load_fabric(path)
        inputs = self.load(self.rows())['NWPP']
        value = obi.calculate_obi(fabric, inputs)
        self.assertGreater(value, 0)
        doubled = {k: {**v, 'rate_g_per_kwh': v['rate_g_per_kwh'] * 2} for k, v in inputs.items()}
        self.assertAlmostEqual(obi.calculate_obi(fabric, doubled), value * 2)


class FabricPreparationIntegrationTests(unittest.TestCase):
    def make_sources(self, root):
        from openpyxl import Workbook
        egrid = root / 'raw/egrid'
        egrid.mkdir(parents=True)
        regions = sorted(prep.CONUS_SUBREGIONS)
        workbook = Workbook()
        workbook.remove(workbook.active)

        def sheet(name, fields, rows):
            tab = workbook.create_sheet(name)
            tab.append(fields)
            tab.append(fields)
            for row in rows:
                tab.append([row.get(k) for k in fields])

        sheet('SRL23', ['YEAR', 'SUBRGN', 'SRNAME', 'SRNGENAN', 'SRNOXRTA', 'SRSO2RTA'],
              [dict(YEAR=2023, SUBRGN=c, SRNAME=c, SRNGENAN=1000, SRNOXRTA=(i+1)/10,
                    SRSO2RTA=.1) for i, c in enumerate(regions)])
        fields = ['YEAR', 'ORISPL', *plant().keys()]
        sheet('PLNT23', fields, [dict(YEAR=2023, ORISPL=str(i+1), **plant(SUBRGN=c))
                                 for i, c in enumerate(regions)])
        sheet('UNT23', ['YEAR', 'ORISPL', 'UNITID', 'HTIAN'],
              [dict(YEAR=2023, ORISPL=str(i+1), UNITID='A') for i, c in enumerate(regions)])
        workbook.save(egrid / prep.EGRID_FILE)
        workbook = Workbook()
        workbook.remove(workbook.active)
        sheet('2021 NH3 Plant-level Data', ['YEAR', 'ORISPL', 'PLNH3RTA'],
              [dict(YEAR=2021, ORISPL=str(i+1), PLNH3RTA=.2) for i in range(1, len(regions))])
        sheet('2021 NH3 Unit-level Data', ['YEAR', 'ORISPL', 'UNITID', 'FUELU1', 'PRMVR', 'NH3AN', 'HTIAN'], [])
        sheet('eGRID-NEI Crosswalk', ['PSTATABB', 'ORISPL', 'UNITID', 'EISFID', 'EISUID'], [])
        workbook.save(egrid / prep.NH3_FALLBACK_FILE)
        output = io.StringIO()
        output.write('#FORMAT=FF10_POINT\n#YEAR=2023\n#VALUE_UNITS=TON\n')
        writer = csv.DictWriter(output, fieldnames=['POLL', *prep.NEI_FIELDS])
        writer.writeheader()
        writer.writerow({'POLL': 'NH3', **nei()})
        (root / 'raw/nei').mkdir()
        with zipfile.ZipFile(root / 'raw/nei' / prep.NEI_FILE, 'w') as archive:
            archive.writestr('point.csv', output.getvalue())

    def test_preparation_to_real_model_and_stale_audit_rejection(self):
        import contextlib
        import json
        with tempfile.TemporaryDirectory() as folder, contextlib.redirect_stdout(io.StringIO()):
            root = Path(folder)
            self.make_sources(root)
            prep.main(['--data-dir', str(root)])
            path = root / 'processed/fabric_subregion_inputs.csv'
            self.assertEqual(len(obi.read_inputs(path)), 22)
            metadata = json.loads(path.with_suffix('.metadata.json').read_text())
            self.assertEqual(len(metadata['nh3_coverage']), 22)
            archive = Path(__file__).resolve().parents[1] / 'data/raw/fabric/FABRIC-master.zip'
            if not archive.exists():
                return
            output = root / 'processed/fabric_subregion_biodiversity.csv'
            args = ['--input', str(path), '--fabric-archive', str(archive), '--output', str(output)]
            obi.main(args)
            with output.open() as handle:
                results = list(csv.DictReader(handle))
            self.assertEqual(len(results), 22)
            self.assertEqual({float(r['normalized_score']) for r in results} & {0, 1}, {0, 1})
            (root / 'processed/fabric_nh3_plant_audit.csv').write_text('stale')
            with contextlib.redirect_stderr(io.StringIO()), self.assertRaises(SystemExit) as error:
                obi.main(args)
            self.assertEqual(error.exception.code, 2)


if __name__ == '__main__':
    unittest.main()
