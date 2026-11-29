"""Min-max suitability scores: lower impacts produce higher scores."""

import math


def suitability(value, minimum, maximum):
    """Map a lower-is-better value to [0, 1], returning 1 for an equal range."""
    if not all(math.isfinite(float(x)) for x in (value, minimum, maximum)):
        raise ValueError('Normalization values must be finite')
    if maximum < minimum or not minimum <= value <= maximum:
        raise ValueError('Value must fall within the normalization range')
    # Equal values have equal suitability; there is no basis for ranking them.
    if minimum == maximum:
        return 1.0
    return (maximum - value) / (maximum - minimum)
