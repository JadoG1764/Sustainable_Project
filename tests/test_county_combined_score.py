"""Tests for combining county metric scores."""
import contextlib
import io
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'scripts'))
import county_combined_score as combined


class CombinedScoreTests(unittest.TestCase):
    def test_weighted_average_and_arguments(self):
        weights = dict(zip(combined.METRICS, (1, 2, 3, 4)))
        scores = dict(zip(combined.METRICS, (0.1, 0.2, 0.3, 0.4)))
        output = io.StringIO()
        with patch.object(combined, 'load_weights', return_value=weights), \
             patch.object(combined, 'metric_score', side_effect=lambda name, *args: scores[name]) as metric, \
             contextlib.redirect_stdout(output):
            self.assertEqual(combined.main(['Salt Lake', '--state', 'UT', '--allow-unresolved', 'true']), 0)
        self.assertAlmostEqual(float(output.getvalue()), 0.3)
        for name in combined.METRICS:
            metric.assert_any_call(name, 'Salt Lake', 'UT', True)

    def test_invalid_weights(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'weights.json'
            for value in (-1, float('nan'), True):
                weights = dict.fromkeys(combined.METRICS, 1)
                weights['biodiversity'] = value
                path.write_text(json.dumps(weights))
                with self.subTest(value=value), self.assertRaises(ValueError):
                    combined.load_weights(path)
            path.write_text(json.dumps(dict.fromkeys(combined.METRICS, 0)))
            with self.assertRaises(ValueError):
                combined.load_weights(path)

    def test_metric_command_and_invalid_score(self):
        with patch.object(combined.subprocess, 'run') as run:
            run.return_value.returncode = 0
            run.return_value.stdout = '{"normalized_score": 0.123456789}'
            self.assertEqual(combined.metric_score('water_stress', '49035', None, True), 0.123456789)
            self.assertEqual(run.call_args.args[0][-2:], ['--allow-unresolved', 'true'])
            for name in ('carbon_intensity', 'biodiversity', 'infrastructure'):
                combined.metric_score(name, '49035', 'UT', True)
                self.assertNotIn('--allow-unresolved', run.call_args.args[0])
                self.assertEqual(run.call_args.args[0][-2:], ['--state', 'UT'])
            run.return_value.stdout = '{"normalized_score": 1.1}'
            with self.assertRaises(ValueError):
                combined.metric_score('water_stress', '49035', None, False)


if __name__ == '__main__':
    unittest.main()
