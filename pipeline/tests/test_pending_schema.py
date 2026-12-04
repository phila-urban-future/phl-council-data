"""Tests for pending_schema.polygon_sqft (run: python3 -m unittest discover tests)."""
import math
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import pending_schema as R  # noqa: E402

# One block-ish square in Philadelphia: 0.001 deg on a side at 39.95 N.
LON, LAT, D = -75.16, 39.95, 0.001
SQ = [[LON, LAT], [LON + D, LAT], [LON + D, LAT + D], [LON, LAT + D], [LON, LAT]]


def flat_sqft(d, lat):
    m_per_deg = math.pi / 180 * R.EARTH_R
    return (d * m_per_deg) * (d * m_per_deg * math.cos(math.radians(lat))) * R.SQFT_PER_M2


class PolygonSqft(unittest.TestCase):
    def test_square_matches_flat_approximation(self):
        got = R.polygon_sqft({"type": "Polygon", "coordinates": [SQ]})
        self.assertAlmostEqual(got / flat_sqft(D, LAT + D / 2), 1, places=3)

    def test_is_not_web_mercator_square_metres(self):
        # Shape__Area for this square would be ~true m2 / cos^2(lat); the bug
        # stored that as square feet, about 6.3x too small.
        got = R.polygon_sqft({"type": "Polygon", "coordinates": [SQ]})
        mercator_m2 = got / R.SQFT_PER_M2 / math.cos(math.radians(LAT)) ** 2
        self.assertAlmostEqual(got / mercator_m2, 6.3, delta=0.05)

    def test_hole_is_subtracted_and_multipolygon_summed(self):
        h = D / 4
        hole = [[LON + h, LAT + h], [LON + h, LAT + 2 * h], [LON + 2 * h, LAT + 2 * h],
                [LON + 2 * h, LAT + h], [LON + h, LAT + h]]
        whole = R.polygon_sqft({"type": "Polygon", "coordinates": [SQ]})
        holed = R.polygon_sqft({"type": "Polygon", "coordinates": [SQ, hole]})
        self.assertAlmostEqual(holed / whole, 15 / 16, places=3)
        multi = R.polygon_sqft({"type": "MultiPolygon", "coordinates": [[SQ], [SQ, hole]]})
        self.assertAlmostEqual(multi, whole + holed, delta=1)

    def test_geojson_string_and_bad_input(self):
        self.assertEqual(R.polygon_sqft('{"type":"Polygon","coordinates":[%s]}' % SQ),
                         R.polygon_sqft({"type": "Polygon", "coordinates": [SQ]}))
        self.assertIsNone(R.polygon_sqft(None))
        self.assertIsNone(R.polygon_sqft({"type": "Point", "coordinates": [0, 0]}))


if __name__ == "__main__":
    unittest.main()
