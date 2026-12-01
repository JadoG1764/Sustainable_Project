"""Calculate a weighted suitability score for a CONUS county."""

import argparse
import json
import math
from pathlib import Path
import subprocess
import sys


METRICS = ("biodiversity", "carbon_intensity", "water_stress", "infrastructure")
DEFAULT_WEIGHTS = Path(__file__).resolve().parent.parent / "metric_weights.json"


def load_weights(path):
    """Require exactly four finite, nonnegative metric weights with a positive sum."""
    with path.open(encoding="utf-8") as source:
        weights = json.load(source)
    if not isinstance(weights, dict) or set(weights) != set(METRICS):
        raise ValueError(f"weights must contain exactly these metrics: {', '.join(METRICS)}")
    for name, value in weights.items():
        if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value) or value < 0:
            raise ValueError(f"weight for {name} must be a finite, nonnegative number")
    total = sum(weights.values())
    if not math.isfinite(total) or total <= 0:
        raise ValueError("weights must have a finite, positive sum")
    return weights


def metric_score(name, county, state, allow_unresolved):
    """Run one metric, preserving stderr, and validate its normalized JSON score."""
    command = [sys.executable, str(Path(__file__).resolve().parent / f"{name}.py"), county, "--json"]
    if state:
        command.extend(["--state", state])
    if name == "water_stress" and allow_unresolved:
        command.extend(["--allow-unresolved", "true"])
    result = subprocess.run(command, stdout=subprocess.PIPE, text=True, check=False)
    if result.returncode:
        raise ValueError(f"{name} failed (exit code {result.returncode})")
    try:
        score = json.loads(result.stdout)["normalized_score"]
    except (json.JSONDecodeError, KeyError, TypeError) as exc:
        raise ValueError(f"{name} did not return a normalized score") from exc
    if isinstance(score, bool) or not isinstance(score, (int, float)) or not math.isfinite(score) or not 0 <= score <= 1:
        raise ValueError(f"{name} returned an invalid normalized score")
    return score


def main(argv=None):
    """Combine four county suitability scores using the configured metric weights."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("county", help="Five-digit county FIPS, or county name with --state")
    parser.add_argument("--state", help="Two-letter CONUS state abbreviation")
    parser.add_argument("--allow-unresolved", type=str.lower, choices=["true", "false"], default="false",
                        help="Allow unresolved inputs where supported (default: false)")
    args = parser.parse_args(argv)
    try:
        weights = load_weights(DEFAULT_WEIGHTS)
        scores = {name: metric_score(name, args.county, args.state, args.allow_unresolved == "true")
                  for name in METRICS}
        total = sum(weights.values())
        combined = sum(scores[name] * (weights[name] / total) for name in METRICS)
    except (OSError, ValueError) as error:
        parser.exit(2, f"error: {error}\n")
    print(combined)
    return 0


if __name__ == "__main__":
    sys.exit(main())
