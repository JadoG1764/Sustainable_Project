"""County mapping, normalization, provenance, and command-line biodiversity tests."""
import contextlib
import csv
import hashlib
import io
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'scripts'))
import geopandas as gpd
from shapely.geometry import Polygon, box
import biodiversity as bio


class CountyBiodiversityTests(unittest.TestCase):
    def setUp(self):
        self.counties = gpd.GeoDataFrame(
            {'GEOID': ['49035'], 'STATEFP': ['49'], 'NAME': ['Salt Lake'],
             'NAMELSAD': ['Salt Lake County']}, geometry=[box(0, 0, 100, 100)], crs=5070)
        self.regions = gpd.GeoDataFrame({'Subregion': ['NWPP'], 'area_m2': [40000]},
                                       geometry=[box(-50, -50, 150, 150)], crs=5070).set_index('Subregion')
        self.multiple = gpd.GeoDataFrame(geometry=[box(500, 500, 600, 600)], crs=5070)
        self.values = {'NWPP': 2, 'CAMX': 1, 'ERCT': 3}

    def lookup(self, **kwargs):
        return bio.county_biodiversity(self.counties.iloc[0], self.counties.crs,
                                      self.regions, self.multiple, self.values, **kwargs)

    def test_inherits_subregion_obi_and_score(self):
        result = self.lookup()
        self.assertEqual(result['subregion'], 'NWPP')
        self.assertEqual(result['OBI'], 2)
        self.assertEqual(result['normalized_score'], .5)
        self.assertEqual(result['county_fips'], '49035')
        self.assertEqual(result['mapping_method'], 'point_in_subregion')

    def test_min_max_and_equal_values(self):
        for value, score in [(1, 1), (3, 0)]:
            self.values['NWPP'] = value
            self.assertEqual(self.lookup()['normalized_score'], score)
        self.values = dict.fromkeys(self.values, 2)
        self.assertEqual(self.lookup()['normalized_score'], 1)

    def test_hole_uses_interior_point(self):
        self.counties.loc[0, 'geometry'] = box(0, 0, 100, 100).difference(box(10, 10, 90, 90))
        self.assertEqual(self.lookup()['point_method'], 'interior_point')

    def test_nearest_limit_and_no_missing_value_substitution(self):
        self.regions.geometry = [box(1050, 0, 1100, 100)]
        result = self.lookup()
        self.assertEqual(result['mapping_method'], 'nearest_subregion')
        self.assertAlmostEqual(result['distance_to_subregion_km'], 1)
        for limit in (0, .5, -1, float('nan')):
            with self.subTest(limit=limit), self.assertRaises(ValueError):
                self.lookup(max_distance_km=limit)
        self.values.pop('NWPP')
        with self.assertRaisesRegex(ValueError, 'refusing to substitute'):
            self.lookup()

    def test_multiple_region_area_and_explicit_utility_override(self):
        self.multiple.geometry = [box(0, 0, 100, 100)]
        self.assertTrue(self.lookup()['possible_multiple_subregions'])
        result = self.lookup(subregion_override='CAMX')
        self.assertEqual(result['primary_subregion'], 'NWPP')
        self.assertEqual(result['subregion'], 'CAMX')
        self.assertEqual(result['OBI'], 1)
        self.assertEqual(result['mapping_method'], 'explicit_subregion_override')

    def test_bad_geometry_and_wrong_projection_fail(self):
        self.regions = self.regions.to_crs(4326)
        with self.assertRaises(ValueError):
            self.lookup()

    def test_county_cli_default_json_name_and_fips_agree(self):
        coverage = {c: {'unresolved_plants': ['123'], 'proxy_plants': 1} for c in bio.CONUS_SUBREGIONS}
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            audit = root / 'fabric_nh3_plant_audit.csv'
            audit.write_text('verified fixture audit')
            metadata = {'source_caveats': ['fixture'], 'preparation': {
                'nh3_coverage': coverage,
                'plant_audit_sha256': hashlib.sha256(audit.read_bytes()).hexdigest()}}
            with patch.object(bio, 'load_biodiversity', return_value=(self.values, metadata)), \
                    patch.object(bio, 'load_counties', return_value=self.counties), \
                    patch.object(bio, 'load_boundaries', side_effect=lambda path, multiple=False:
                                 self.multiple if multiple else self.regions):
                args = ['--input', str(root / 'results.csv')]
                stdout, stderr = io.StringIO(), io.StringIO()
                with contextlib.redirect_stdout(stdout), contextlib.redirect_stderr(stderr):
                    self.assertEqual(bio.main(['49035', *args]), 0)
                self.assertEqual(stdout.getvalue().strip(), '0.5')
                self.assertIn('2021', stderr.getvalue())
                self.assertIn('assumed zero', stderr.getvalue())
                stdout = io.StringIO()
                with contextlib.redirect_stdout(stdout), contextlib.redirect_stderr(io.StringIO()):
                    bio.main(['Salt Lake County', '--state', 'UT', '--json', *args])
                result = json.loads(stdout.getvalue())
                self.assertEqual(result['county_fips'], '49035')
                self.assertEqual(result['subregion'], 'NWPP')
                self.assertEqual(result['nh3_coverage']['proxy_plants'], 1)
                audit.write_text('changed audit')
                with contextlib.redirect_stderr(io.StringIO()), self.assertRaises(SystemExit) as error:
                    bio.main(['49035', *args])
                self.assertEqual(error.exception.code, 2)


class BiodiversitySourceTests(unittest.TestCase):
    def write_results(self, path, **changes):
        codes = sorted(bio.CONUS_SUBREGIONS)
        with path.open('w', newline='') as handle:
            writer = csv.DictWriter(handle, fieldnames=['subregion', 'OBI', 'normalized_score'])
            writer.writeheader()
            writer.writerows({'subregion': code, 'OBI': i, 'normalized_score': (21-i)/21}
                             for i, code in enumerate(codes))
        metadata = {'year': 2023, 'geography': '22 CONUS eGRID subregions',
                    'output_sha256': hashlib.sha256(path.read_bytes()).hexdigest(),
                    'normalization': {'minimum': 0, 'maximum': 21}, 'source_caveats': [],
                    'preparation': {'nh3_coverage': {c: {'unresolved_plants': [], 'proxy_plants': 0}
                                                    for c in codes}}, **changes}
        path.with_suffix('.metadata.json').write_text(json.dumps(metadata))

    def test_results_validate_geography_hash_coverage_and_year(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / 'results.csv'
            self.write_results(path)
            values, metadata = bio.load_biodiversity(path)
            self.assertEqual(len(values), 22)
            for change in ({'year': 2021}, {'output_sha256': 'stale'}, {'preparation': {}},
                           {'normalization': {'minimum': 1, 'maximum': 21}}):
                self.write_results(path, **change)
                with self.subTest(change=change), self.assertRaises(ValueError):
                    bio.load_biodiversity(path)

    def test_boundary_loader_validates_epa_fields_and_projects(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / 'regions.geojson'
            codes = sorted(bio.CONUS_SUBREGIONS)
            frame = gpd.GeoDataFrame({'Subregion': codes},
                                     geometry=[box(i, 0, i+.5, .5) for i in range(22)], crs=4326)
            frame.to_file(path, driver='GeoJSON')
            regions = bio.load_boundaries(path)
            self.assertEqual(set(regions.index), bio.CONUS_SUBREGIONS)
            self.assertEqual(regions.crs.to_epsg(), 5070)
            frame.loc[0, 'geometry'] = Polygon([(0, 0), (1, 1), (0, 1), (1, 0), (0, 0)])
            frame.to_file(path, driver='GeoJSON')
            repaired = bio.load_boundaries(path)
            self.assertEqual(repaired.attrs['geometry_repairs'], 1)
            self.assertTrue(repaired.geometry.is_valid.all())
            frame.drop(index=0).to_file(path, driver='GeoJSON')
            with self.assertRaises(ValueError):
                bio.load_boundaries(path)

    def test_actual_salt_lake_boundary_assignment_when_local_files_available(self):
        root = Path(__file__).resolve().parents[1] / 'data/raw'
        paths = [root / 'counties/cb_2023_us_county_500k.zip',
                 root / 'egrid/egrid2023_subregions.zip', root / 'egrid/egrid2023_multiple_subregions.zip']
        if not all(path.exists() for path in paths):
            self.skipTest('Ignored local boundary files unavailable')
        counties = bio.load_counties(paths[0])
        county = bio.select_county(counties, '49035')
        # Only the geography is checked; these fixture scores are not published data.
        result = bio.county_biodiversity(county, counties.crs, bio.load_boundaries(paths[1]),
                                         bio.load_boundaries(paths[2], multiple=True),
                                         dict.fromkeys(bio.CONUS_SUBREGIONS, 1))
        self.assertEqual(result['subregion'], 'NWPP')
        self.assertEqual(result['mapping_method'], 'point_in_subregion')


if __name__ == '__main__':
    unittest.main()
