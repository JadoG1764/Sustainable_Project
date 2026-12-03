"""Tests for the county score table and the Monte Carlo weight simulation."""
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

import geopandas as gpd
import numpy as np
from shapely.geometry import box

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "simulations"))
import build_scores  # noqa: E402
import run_simulation as sim  # noqa: E402

METRICS = ["biodiversity", "carbon_intensity", "water_stress", "infrastructure"]


def score_table(rows):
    """Minimal county_scores.json payload; rows map FIPS to four scores or None."""
    counties = {}
    for fips, values in rows.items():
        counties[fips] = {"name": f"County {fips}", "state": "UT", "complete": values is not None,
                          "scores": dict(zip(METRICS, values or [None] * 4))}
    return {"metadata": {"metrics": METRICS, "baseline_weights": dict.fromkeys(METRICS, 0.25),
                         "generated_utc": "2026-12-02T00:00:00+00:00", "water_allow_unresolved": True},
            "counties": counties}


class RankingTests(unittest.TestCase):
    def test_competition_ranks_share_best_rank_on_ties(self):
        totals = np.array([[0.5], [0.9], [0.5], [0.1]])
        self.assertEqual(sim.competition_ranks(totals)[:, 0].tolist(), [2, 1, 2, 4])

    def test_weights_are_on_simplex_and_reproducible(self):
        first = sim.sample_weights(500, 1.0, 4, seed=7)
        self.assertEqual(first.shape, (500, 4))
        self.assertTrue((first >= 0).all())
        np.testing.assert_allclose(first.sum(axis=1), 1)
        np.testing.assert_array_equal(first, sim.sample_weights(500, 1.0, 4, seed=7))
        for samples, alpha in [(0, 1.0), (10, 0), (10, float("nan"))]:
            with self.subTest(samples=samples, alpha=alpha), self.assertRaises(ValueError):
                sim.sample_weights(samples, alpha, 4, seed=1)

    def test_dominant_county_always_ranks_first(self):
        scores = np.array([[1, 1, 1, 1], [0.5, 0.2, 0.9, 0.1], [0, 0, 0, 0]], dtype=float)
        stats = sim.simulate(scores, sim.sample_weights(2000, 1.0, 4, seed=3), top_k=[1, 2])
        self.assertEqual(stats["best_rank"].tolist(), [1, 2, 3])
        self.assertEqual(stats["worst_rank"].tolist(), [1, 2, 3])
        self.assertEqual(stats["top1_share"].tolist(), [1, 0, 0])
        self.assertEqual(stats["top2_share"].tolist(), [1, 1, 0])
        np.testing.assert_allclose(stats["mean_rank"], [1, 2, 3])

    def test_crossing_counties_split_ranks(self):
        # Each county is best on exactly one metric, so both orders occur.
        scores = np.array([[1, 0, 0, 0], [0, 1, 0, 0]], dtype=float)
        stats = sim.simulate(scores, sim.sample_weights(4000, 1.0, 4, seed=5), top_k=[1])
        self.assertEqual(stats["best_rank"].tolist(), [1, 1])
        self.assertEqual(stats["worst_rank"].tolist(), [2, 2])
        self.assertAlmostEqual(stats["top1_share"].sum(), 1, delta=0.02)  # ties are rare

    def test_chunked_and_single_batch_results_agree(self):
        rng = np.random.default_rng(0)
        scores = rng.random((25, 4))
        weights = sim.sample_weights(2500, 1.0, 4, seed=9)
        chunked = sim.simulate(scores, weights, top_k=[5])
        with patch.object(sim, "CHUNK", 10_000):
            whole = sim.simulate(scores, weights, top_k=[5])
        for key in chunked:
            np.testing.assert_allclose(chunked[key], whole[key])


class SimulationCliTests(unittest.TestCase):
    def test_outputs_exclude_incomplete_counties_and_record_inputs(self):
        with tempfile.TemporaryDirectory() as directory:
            directory = Path(directory)
            scores_path = directory / "county_scores.json"
            scores_path.write_text(json.dumps(score_table({
                "49001": [0.9, 0.9, 0.9, 0.9], "49003": [0.1, 0.2, 0.3, 0.4], "49005": None})))
            runs = directory / "sim_runs"
            args = ["--scores", str(scores_path), "--output-dir", str(runs),
                    "--samples", "50", "--seed", "1", "--top-k", "1"]
            self.assertEqual(sim.main([*args, "--name", "first run!"]), 0)
            files = list(runs.glob("*.json"))
            self.assertEqual(len(files), 1)
            self.assertRegex(files[0].name, r"^\d{8}T\d{6}Z_n50_a1_s1_first-run\.json$")
            summary = json.loads(files[0].read_text())
            self.assertEqual(list(summary["counties"]), ["49001", "49003"])
            best = summary["counties"]["49001"]
            self.assertEqual((best["baseline_rank"], best["best_rank"], best["top1_share"]), (1, 1, 1.0))
            self.assertAlmostEqual(best["baseline_total"], 0.9)
            meta = summary["metadata"]
            self.assertEqual(meta["run_id"], files[0].stem)
            self.assertEqual((meta["samples"], meta["counties_ranked"], meta["counties_excluded_incomplete"]),
                             (50, 2, 1))
            # A second run gets its own file; an identical run id is refused, not overwritten.
            self.assertEqual(sim.main([*args, "--name", "second"]), 0)
            self.assertEqual(len(list(runs.glob("*.json"))), 2)
            fixed = sim.datetime(2026, 1, 1, tzinfo=sim.timezone.utc)
            with patch.object(sim, "datetime") as clock:
                clock.now.return_value = fixed
                self.assertEqual(sim.main([*args, "--name", "dup"]), 0)
                with self.assertRaises(SystemExit) as caught:
                    sim.main([*args, "--name", "dup"])
            self.assertEqual(caught.exception.code, 2)
            self.assertEqual(len(list(runs.glob("*.json"))), 3)

    def test_invalid_arguments_exit_without_output(self):
        with tempfile.TemporaryDirectory() as directory:
            directory = Path(directory)
            scores_path = directory / "county_scores.json"
            empty_path = directory / "empty_scores.json"
            scores_path.write_text(json.dumps(score_table({"49001": [0.5] * 4})))
            empty_path.write_text(json.dumps(score_table({"49001": None})))
            cases = [(scores_path, ["--top-k", "0"]), (scores_path, ["--samples", "0"]),
                     (scores_path, ["--alpha", "0"]), (empty_path, [])]
            runs = directory / "sim_runs"
            for path, extra in cases:
                with self.subTest(path=path.name, extra=extra), self.assertRaises(SystemExit) as caught:
                    sim.main(["--scores", str(path), "--output-dir", str(runs), *extra])
                self.assertEqual(caught.exception.code, 2)
            self.assertFalse(runs.exists() and any(runs.iterdir()))


class BuildScoresTests(unittest.TestCase):
    def test_table_merges_vintages_and_flags_missing_metrics(self):
        def frame(geoids):
            return gpd.GeoDataFrame({"GEOID": geoids, "NAMELSAD": [f"Name {g}" for g in geoids]},
                                    geometry=[box(0, 0, 1, 1)] * len(geoids), crs=5070)

        def result(*geoids, score=0.5):
            return {g: {"score": score, "raw": 1.0, "assignment": "X"} for g in geoids}

        counties = {"cb_2023_us_county_500k.zip": frame(["49001", "49003", "09110"]),
                    "cb_2020_us_county_500k.zip": frame(["49001", "49003", "09001"])}
        with tempfile.TemporaryDirectory() as directory:
            weights = Path(directory) / "weights.json"
            weights.write_text(json.dumps({"biodiversity": 1, "carbon_intensity": 1,
                                           "water_stress": 2, "infrastructure": 0}))
            with patch.object(build_scores, "load_counties", side_effect=lambda p: counties[Path(p).name]), \
                 patch.object(build_scores, "carbon_scores", return_value=(result("49001", "49003", "09110"), {})), \
                 patch.object(build_scores, "biodiversity_scores", return_value=(result("49001", "49003", "09110"), {})), \
                 patch.object(build_scores, "infrastructure_scores", return_value=(result("49001", "49003", "09110"), {})), \
                 patch.object(build_scores, "water_scores",
                              return_value=(result("49001", score=1.0), {"49003": "grid not calculable"}, [7])):
                table = build_scores.build(Path(directory), weights_path=weights)
        counties_out = table["counties"]
        self.assertTrue(counties_out["49001"]["complete"])
        self.assertAlmostEqual(counties_out["49001"]["baseline_total"], (0.5 + 0.5 + 2 * 1.0) / 4)
        self.assertNotIn("missing", counties_out["49001"])
        self.assertEqual(counties_out["49003"]["missing"], {"water_stress": "grid not calculable"})
        self.assertIsNone(counties_out["49003"]["baseline_total"])
        self.assertEqual(counties_out["09110"]["missing"]["water_stress"], "not in 2020 county boundaries")
        self.assertEqual(counties_out["09001"]["missing"]["carbon_intensity"], "not in 2023 county boundaries")
        self.assertEqual(table["metadata"]["counties_complete"], 1)
        self.assertEqual(table["metadata"]["water_ignored_unresolved_plant_codes"], [7])


if __name__ == "__main__":
    unittest.main()
