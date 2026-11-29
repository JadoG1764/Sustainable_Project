"""All metric entry points use the same Census county resolver."""

from pathlib import Path
import sys
import tempfile
import unittest

import geopandas as gpd
from shapely.geometry import Point, Polygon, box

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'scripts'))
import biodiversity
import carbon_intensity
import county_resolution as cr
import infrastructure
import water_stress


class CountyResolutionTests(unittest.TestCase):
    def test_metrics_share_loader_and_resolver(self):
        for metric in (biodiversity, carbon_intensity, infrastructure, water_stress):
            with self.subTest(metric=metric.__name__):
                self.assertIs(metric.load_counties, cr.load_counties)
                self.assertIs(metric.select_county, cr.select_county)

    def test_county_point_preserves_strict_water_policy(self):
        geometry = box(0, 0, 100, 100).difference(box(10, 10, 90, 90))
        county = gpd.GeoDataFrame(geometry=[geometry], crs=5070).iloc[0]
        point, method = cr.county_point(county, 5070)
        self.assertTrue(geometry.covers(point))
        self.assertEqual(method, 'interior_point')
        with self.assertRaisesRegex(ValueError, 'no alternate point'):
            cr.county_point(county, 5070, allow_interior=False)
        for invalid in (None, Polygon(), Point(0, 0)):
            county.geometry = invalid
            with self.subTest(geometry=invalid), self.assertRaises(ValueError):
                cr.county_point(county, 5070)
        county.geometry = geometry
        with self.assertRaises(ValueError):
            cr.county_point(county, None)

    def test_loader_preserves_identifiers_and_filters_nonconus(self):
        counties = gpd.GeoDataFrame({
            'STATEFP': ['01', '02', '11'], 'GEOID': ['01001', '02013', '11001'],
            'NAME': ['Autauga', 'Aleutians East', 'District of Columbia'],
            'NAMELSAD': ['Autauga County', 'Aleutians East Borough', 'District of Columbia'],
        }, geometry=[box(0, 0, 1, 1)] * 3, crs=4326)
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'counties.geojson'
            counties.to_file(path)
            loaded = cr.load_counties(path)
            self.assertEqual(list(loaded.GEOID), ['01001', '11001'])
            for name, state in [('01001', None), (' autauga   county ', ' al ')]:
                self.assertEqual(cr.select_county(loaded, name, state).GEOID, '01001')
            counties.drop(columns='NAMELSAD').to_file(path)
            with self.assertRaisesRegex(ValueError, 'Census'):
                cr.load_counties(path)
        with self.assertRaises(FileNotFoundError):
            cr.load_counties(path)


if __name__ == '__main__':
    unittest.main()
