"""Jaro-Winkler string similarity.

Uses `rapidfuzz` when installed (C++ backed, ~50x faster) and falls back to a
pure-Python implementation otherwise, so the package has no hard dependency.
Both paths return the same values.

Jaro-Winkler suits Indian name variants because it rewards shared prefixes,
and variants usually diverge at the end: Ramesh/Rameshwar, Sunil/Sunila,
Lakshmi/Lakshmamma.
"""

from __future__ import annotations

try:  # pragma: no cover - depends on install
    from rapidfuzz.distance import JaroWinkler as _RF_JW

    def _jaro_winkler(s1: str, s2: str) -> float:
        return _RF_JW.similarity(s1, s2, prefix_weight=0.1)

    BACKEND = "rapidfuzz"
except ImportError:  # pragma: no cover

    def _jaro(s1: str, s2: str) -> float:
        if s1 == s2:
            return 1.0
        len1, len2 = len(s1), len(s2)
        if not len1 or not len2:
            return 0.0

        window = max(len1, len2) // 2 - 1
        if window < 0:
            window = 0

        s1_hits = [False] * len1
        s2_hits = [False] * len2
        matches = 0

        for i, ch in enumerate(s1):
            lo = max(0, i - window)
            hi = min(i + window + 1, len2)
            for j in range(lo, hi):
                if s2_hits[j] or s2[j] != ch:
                    continue
                s1_hits[i] = True
                s2_hits[j] = True
                matches += 1
                break

        if matches == 0:
            return 0.0

        transpositions = 0
        k = 0
        for i in range(len1):
            if not s1_hits[i]:
                continue
            while not s2_hits[k]:
                k += 1
            if s1[i] != s2[k]:
                transpositions += 1
            k += 1
        transpositions //= 2

        m = float(matches)
        return (m / len1 + m / len2 + (m - transpositions) / m) / 3.0

    def _jaro_winkler(s1: str, s2: str, prefix_weight: float = 0.1) -> float:
        jaro = _jaro(s1, s2)
        if jaro < 0.7:  # standard Winkler cutoff
            return jaro
        prefix = 0
        for a, b in zip(s1[:4], s2[:4]):
            if a != b:
                break
            prefix += 1
        return jaro + prefix * prefix_weight * (1.0 - jaro)

    BACKEND = "python"


def jaro_winkler(s1: str, s2: str) -> float:
    """Similarity in [0, 1]. 1.0 means identical."""
    if not s1 or not s2:
        return 0.0
    if s1 == s2:
        return 1.0
    return _jaro_winkler(s1, s2)
