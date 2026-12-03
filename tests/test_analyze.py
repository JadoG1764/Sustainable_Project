"""Tests for the robustness analyses in simulations/analyze.py."""
import io
import json
from pathlib import Path
import sys
import tempfile
import unittest
from contextlib import redirect_stdout, redirect_stderr

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "simulations"))
sys.path.insert(0, str(ROOT / "tests"))
import analyze  # noqa: E402
from run_simulation import sample_weights  # noqa: E402
from test_simulations import score_table  # noqa: E402


class HelperTests(unittest.TestCase):
    def test_average_ranks_share_ties(self):
        self.assertEqual(analyze.average_ranks(np.array([3, 1, 3, 2])).tolist(), [3.5, 1, 3.5, 2])

    def test_rank_correlations(self):
        x = np.array([0.1, 0.4, 0.2, 0.9, 0.5])
        self.assertAlmostEqual(analyze.kendall_tau_b(x, 2 * x + 1), 1)
        self.assertAlmostEqual(analyze.kendall_tau_b(x, -x), -1)
        self.assertAlmostEqual(analyze.spearman(x, x ** 3), 1)
        self.assertAlmostEqual(analyze.jaccard(np.array([1, 1, 0], bool), np.array([0, 1, 1], bool)), 1 / 3)


class ParetoTests(unittest.TestCase):
    def test_layers_peel_successive_fronts(self):
        scores = np.array([[1, 0, 0, 0],      # front: best on metric 0
                           [0, 1, 0, 0],      # front: best on metric 1
                           [0.5, 0.5, 0, 0],  # front: trade-off, not dominated
                           [0.4, 0.4, 0, 0],  # dominated only by the trade-off county
                           [0.4, 0.4, 0, 0],  # identical twin: same layer
                           [0, 0, 0, 0]])     # dominated by everything
        self.assertEqual(analyze.pareto_layers(scores).tolist(), [1, 1, 1, 2, 2, 3])


class SmaaTests(unittest.TestCase):
    def test_dominant_county_always_wins_with_average_weights(self):
        scores = np.array([[1, 1, 1, 1], [0.5, 0.5, 0.5, 0.5]], dtype=float)
        weights = sample_weights(4000, 1.0, 4, seed=1)
        result = analyze.smaa(scores, weights, [1])
        self.assertEqual(result["share"][1].tolist(), [1, 0])
        np.testing.assert_allclose(result["central"][1][0], weights.mean(0))
        self.assertTrue(np.isnan(result["central"][1][1]).all())
        self.assertEqual(result["rank_at_central"][1][0], 1)

    def test_central_weights_favor_the_winning_metric(self):
        scores = np.array([[1, 0, 0, 0], [0, 1, 0, 0]], dtype=float)
        result = analyze.smaa(scores, sample_weights(4000, 1.0, 4, seed=2), [1])
        central = result["central"][1]
        self.assertGreater(central[0, 0], central[0, 1])
        self.assertGreater(central[1, 1], central[1, 0])
        np.testing.assert_allclose(result["share"][1].sum(), 1, atol=1e-3)


class StabilityTests(unittest.TestCase):
    def test_top1_interval_matches_hand_calculation(self):
        # Baseline totals 0.25 vs 0.2. On metric 0: A = w, B = 0.8 (1 - w) / 3 -> cross at 0.2105.
        # On metric 1: A = (1 - w) / 3, B = 0.8 w -> cross at 0.2941.
        scores = np.array([[1, 0, 0, 0], [0, 0.8, 0, 0]], dtype=float)
        rows = analyze.stability_intervals(scores, [0.25] * 4, k=1)
        self.assertAlmostEqual(rows[0]["lower"], (0.8 / 3) / (1 + 0.8 / 3))
        self.assertEqual(rows[0]["upper"], 1.0)
        self.assertEqual(rows[1]["lower"], 0.0)
        self.assertAlmostEqual(rows[1]["upper"], (1 / 3) / (0.8 + 1 / 3))
        self.assertEqual(rows[1]["upper_pair"], (0, 1))
        # Metrics 2 and 3 move both totals proportionally; A stays ahead until their weight is 1.
        self.assertEqual((rows[2]["lower"], rows[2]["upper"]), (0.0, 1.0))

    def test_whole_table_inside_is_always_stable(self):
        rows = analyze.stability_intervals(np.eye(4), [0.25] * 4, k=4)
        self.assertTrue(all((r["lower"], r["upper"]) == (0.0, 1.0) for r in rows))


class WeightingTests(unittest.TestCase):
    def test_constant_metric_gets_no_weight(self):
        rng = np.random.default_rng(0)
        scores = np.column_stack([rng.random(50), rng.random(50), np.full(50, 0.7), rng.random(50)])
        for weights in (analyze.entropy_weights(scores), analyze.critic_weights(scores)):
            self.assertAlmostEqual(weights.sum(), 1)
            self.assertAlmostEqual(weights[2], 0)

    def test_critic_discounts_redundant_metrics(self):
        rng = np.random.default_rng(1)
        a, b = rng.random(200), rng.random(200)
        scores = np.column_stack([a, a, a, b])   # three copies of one metric
        weights = analyze.critic_weights(scores)
        self.assertGreater(weights[3], weights[0])


class NormalizationTests(unittest.TestCase):
    def test_rank_and_zscore_ignore_affine_rescaling(self):
        rng = np.random.default_rng(3)
        scores = rng.random((30, 4))
        rescaled = scores * [0.5, 2, 1, 0.1] + [0.2, 0, 0.3, 0]
        for method in ("rank", "zscore", "minmax_complete"):
            np.testing.assert_allclose(analyze.normalize(scores, method), analyze.normalize(rescaled, method))

    def test_constant_columns_and_unknown_method(self):
        scores = np.array([[0.2, 0.5], [0.4, 0.5]])
        self.assertEqual(analyze.normalize(scores, "minmax_complete")[:, 1].tolist(), [1, 1])
        self.assertEqual(analyze.normalize(scores, "zscore")[:, 1].tolist(), [0, 0])
        with self.assertRaises(ValueError):
            analyze.normalize(scores, "nope")


class AggregationTests(unittest.TestCase):
    def test_geometric_mean_does_not_compensate_a_zero(self):
        scores = np.array([[1, 1, 1, 0], [0.5, 0.5, 0.5, 0.5]])
        self.assertEqual(analyze.aggregate(scores, [0.25] * 4, "arithmetic").tolist(), [0.75, 0.5])
        np.testing.assert_allclose(analyze.aggregate(scores, [0.25] * 4, "geometric"), [0, 0.5])
        # A zero on an unweighted metric is ignored.
        np.testing.assert_allclose(analyze.aggregate(scores, [1, 1, 1, 0], "geometric"), [1, 0.5])

    def test_topsis_and_worst_metric(self):
        scores = np.array([[1, 1, 1, 1], [0.5, 0.5, 0.5, 0.5], [0, 0, 0, 0]], dtype=float)
        np.testing.assert_allclose(analyze.aggregate(scores, [0.25] * 4, "topsis"), [1, 0.5, 0])
        self.assertEqual(analyze.aggregate(np.array([[0.9, 0.2, 0.8, 0.7]]), [1] * 4, "worst_metric").tolist(), [0.2])


class CliTests(unittest.TestCase):
    def test_writes_analysis_for_complete_counties_only(self):
        rows = {"01001": [1, 0.9, 0.8, 0.95], "01003": [0.2, 0.3, 0.9, 0.1],
                "01005": [0.6, 0.6, 0.6, 0.6], "01007": [0.9, 0.1, 0.2, 0.3], "01009": None}
        with tempfile.TemporaryDirectory() as tmp:
            scores_path = Path(tmp) / "county_scores.json"
            scores_path.write_text(json.dumps(score_table(rows)), encoding="utf-8")
            out_dir = Path(tmp) / "analyses"
            with redirect_stdout(io.StringIO()) as stdout, redirect_stderr(io.StringIO()):
                analyze.main(["--scores", str(scores_path), "--output-dir", str(out_dir),
                              "--samples", "500", "--top-k", "1", "2", "--name", "t"])
            [path] = out_dir.glob("*_t.json")
            result = json.loads(path.read_text(encoding="utf-8"))
        self.assertIn("Pareto front", stdout.getvalue())
        self.assertEqual(set(result["counties"]), {"01001", "01003", "01005", "01007"})
        self.assertEqual(result["metadata"]["counties_excluded_incomplete"], 1)
        self.assertEqual(next(iter(result["counties"])), "01001")   # dominates everyone
        self.assertEqual([c["fips"] for c in result["pareto"]["front"]], ["01001", "01003"])  # 01003: best water
        self.assertEqual(result["smaa"]["rank1_winners"][0]["rank1_share"], 1)
        self.assertEqual(set(result["scenarios"]), {
            "baseline", "weights_entropy", "weights_critic", "norm_minmax_complete", "norm_rank",
            "norm_zscore", "agg_geometric", "agg_topsis", "agg_worst_metric"})
        self.assertEqual(result["shortlist"]["counties"][0]["fips"], "01001")
        self.assertEqual(result["stability"]["top1"]["biodiversity"]["upper"], 1.0)

    def test_invalid_top_k_exits_without_output(self):
        with tempfile.TemporaryDirectory() as tmp, redirect_stderr(io.StringIO()):
            with self.assertRaises(SystemExit) as raised:
                analyze.main(["--scores", str(Path(tmp) / "missing.json"), "--output-dir", tmp, "--top-k", "0"])
            self.assertEqual(raised.exception.code, 2)
            self.assertEqual(list(Path(tmp).iterdir()), [])


if __name__ == "__main__":
    unittest.main()
