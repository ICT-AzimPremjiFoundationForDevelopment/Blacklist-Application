"""Comparators, the weighted rubric, and bucketing.

`score_pair` is a pure function: no I/O, no state. That makes the labelled
fixture file in tests/ both the regression guard and the calibration set.
"""

from __future__ import annotations

import math
from collections import Counter
from dataclasses import dataclass, field

from .config import MatchConfig
from .normalise import DobPart, NamePart, Record
from .similarity import jaro_winkler

# --------------------------------------------------------------------------
# IDF token weighting
# --------------------------------------------------------------------------
# Kumar, Devi, Bai, Singh, Reddy and Sharma appear so often they carry almost
# no identifying information. Weighting each token by inverse document
# frequency does more for accuracy than any clever string metric.


@dataclass
class TokenWeights:
    idf: dict[str, float] = field(default_factory=dict)
    doc_count: dict[str, int] = field(default_factory=dict)
    n_docs: int = 0
    common_cut: float = 0.0
    """Tokens at or below this IDF count as ubiquitous."""
    default: float = 1.0

    def weight(self, token: str) -> float:
        return self.idf.get(token, self.default)

    def is_common(self, token: str) -> bool:
        return self.weight(token) <= self.common_cut


def build_token_weights(
    parts: list[NamePart],
    cfg: MatchConfig | None = None,
) -> TokenWeights:
    """Fit IDF over the union of both sides. A 'document' is one name field."""
    cfg = cfg or MatchConfig()
    counts: Counter[str] = Counter()
    n_docs = 0
    for part in parts:
        if part.is_empty():
            continue
        n_docs += 1
        counts.update(set(part.folded))

    if n_docs == 0:
        return TokenWeights(n_docs=0, common_cut=0.0)

    idf = {
        token: math.log((n_docs + 1) / (count + 1)) + 1.0
        for token, count in counts.items()
    }
    values = sorted(idf.values())
    if values:
        index = min(
            len(values) - 1,
            max(0, int(round((cfg.common_token_percentile / 100.0) * (len(values) - 1)))),
        )
        common_cut = values[index]
    else:
        common_cut = 0.0

    return TokenWeights(
        idf=idf,
        doc_count=dict(counts),
        n_docs=n_docs,
        common_cut=common_cut,
        default=math.log(n_docs + 1) + 1.0,
    )


# --------------------------------------------------------------------------
# Name comparator
# --------------------------------------------------------------------------


@dataclass
class NameResult:
    sim: float = 0.0
    matched: list[tuple[str, str, float]] = field(default_factory=list)
    unmatched_a: list[str] = field(default_factory=list)
    unmatched_b: list[str] = field(default_factory=list)
    initial_hits: list[tuple[str, str]] = field(default_factory=list)
    fold_assisted: bool = False
    max_matched_weight: float = 0.0
    all_matches_common: bool = True
    min_matched_sim: float = 0.0
    """Weakest similarity among matched token pairs. The weighted average can
    hide a poor match on the distinguishing token behind a perfect match on a
    ubiquitous one, so the promote rule checks this instead."""

    @property
    def agreement_rests_on_common_tokens(self) -> bool:
        """True only when every matched token is ubiquitous *and* both sides
        still have distinguishing tokens that failed to match.

        "Ramesh Kumar" vs "Mahesh Kumar" -> True  (agree on Kumar, differ on the
        token that identifies the person).
        "Ramesh Kumar" vs "K. Ramesh"    -> False (nothing is left unmatched on
        one side, so there is no contradicting evidence).
        """
        return (
            bool(self.matched)
            and self.all_matches_common
            and bool(self.unmatched_a)
            and bool(self.unmatched_b)
        )


def _token_similarity(
    raw_a: str, fold_a: str, raw_b: str, fold_b: str, cfg: MatchConfig
) -> tuple[float, bool]:
    """Best of raw and folded comparison. Folding can only help; the penalty
    keeps raw agreement ranked above folded agreement."""
    raw_sim = jaro_winkler(raw_a, raw_b)
    fold_sim = jaro_winkler(fold_a, fold_b) * cfg.fold_penalty
    if fold_sim > raw_sim:
        return fold_sim, (fold_sim - raw_sim) > cfg.fold_assist_gap
    return raw_sim, False


def compare_names(
    a: NamePart, b: NamePart, weights: TokenWeights, cfg: MatchConfig
) -> NameResult:
    """Weighted token-set comparison with greedy assignment.

    Indian names have no reliable given/surname order -- "K. Ramesh" and
    "Ramesh Kumar K" are the same person -- so tokens are compared as a bag,
    never position by position.
    """
    result = NameResult()
    if a.is_empty() or b.is_empty():
        return result

    candidates: list[tuple[float, bool, int, int]] = []
    for i, (raw_a, fold_a) in enumerate(zip(a.tokens, a.folded)):
        for j, (raw_b, fold_b) in enumerate(zip(b.tokens, b.folded)):
            sim, assisted = _token_similarity(raw_a, fold_a, raw_b, fold_b, cfg)
            if sim >= cfg.token_sim_floor:
                candidates.append((sim, assisted, i, j))

    candidates.sort(key=lambda c: -c[0])
    used_a: set[int] = set()
    used_b: set[int] = set()
    numerator = 0.0
    weakest = 1.0

    for sim, assisted, i, j in candidates:
        if i in used_a or j in used_b:
            continue
        used_a.add(i)
        used_b.add(j)
        w_a = weights.weight(a.folded[i])
        w_b = weights.weight(b.folded[j])
        numerator += sim * (w_a + w_b)
        result.matched.append((a.tokens[i], b.tokens[j], round(sim, 4)))
        result.fold_assisted = result.fold_assisted or assisted
        weakest = min(weakest, sim)
        matched_weight = min(w_a, w_b)
        result.max_matched_weight = max(result.max_matched_weight, matched_weight)
        if not (weights.is_common(a.folded[i]) and weights.is_common(b.folded[j])):
            result.all_matches_common = False

    denominator = sum(weights.weight(t) for t in a.folded) + sum(
        weights.weight(t) for t in b.folded
    )

    free_b = [j for j in range(len(b.tokens)) if j not in used_b]
    free_a = [i for i in range(len(a.tokens)) if i not in used_a]

    # Two initials that agree are genuine agreement ("K. Ramesh" vs "Ramesh K"),
    # so they earn full credit. Only initial-against-full-token is partial.
    remaining_a = list(a.initials)
    remaining_b = list(b.initials)
    for initial in list(remaining_a):
        if initial in remaining_b:
            remaining_a.remove(initial)
            remaining_b.remove(initial)
            numerator += cfg.initial_weight * 2
            denominator += cfg.initial_weight * 2
            result.initial_hits.append((initial, initial))

    for initial in remaining_a:
        denominator += cfg.initial_weight
        for j in list(free_b):
            if b.folded[j][:1] == initial or b.tokens[j][:1] == initial:
                numerator += cfg.initial_credit * (
                    cfg.initial_weight + weights.weight(b.folded[j])
                )
                result.initial_hits.append((initial, b.tokens[j]))
                free_b.remove(j)
                break

    for initial in remaining_b:
        denominator += cfg.initial_weight
        for i in list(free_a):
            if a.folded[i][:1] == initial or a.tokens[i][:1] == initial:
                numerator += cfg.initial_credit * (
                    cfg.initial_weight + weights.weight(a.folded[i])
                )
                result.initial_hits.append((initial, a.tokens[i]))
                free_a.remove(i)
                break

    result.unmatched_a = [a.tokens[i] for i in range(len(a.tokens)) if i not in used_a]
    result.unmatched_b = [b.tokens[j] for j in range(len(b.tokens)) if j not in used_b]
    result.sim = 0.0 if denominator <= 0 else min(1.0, numerator / denominator)
    result.min_matched_sim = weakest if result.matched else 0.0
    if not result.matched:
        result.all_matches_common = False
    return result


# --------------------------------------------------------------------------
# DOB comparator
# --------------------------------------------------------------------------
# Tiered, not a similarity. The placeholder tier matters more than it looks: a
# large share of Indian records carry 01-01-YYYY from enrolment flows that
# captured only a year. Scoring those as exact matches merges strangers;
# scoring them as mismatches loses real duplicates.

DOB_TIERS: dict[str, float] = {
    "exact": 1.000,
    "transposed": 0.900,   # dd/mm swapped, same year
    "near": 0.700,         # same year+month, day within 3
    "year_only": 0.333,
    "placeholder_year": 0.200,
    "year_off_by_one": 0.167,
    "none": 0.0,
    "missing": 0.0,
}


STRUCTURED_DOB_TIERS = frozenset({"exact", "transposed", "near", "year_only"})
"""Tiers that count as real, discriminating evidence for the purpose of the
`strong` gate. Deliberately excludes `placeholder_year` (two 01-January dates
agreeing on year only) and `year_off_by_one`, which are weak enough that a
name match should not be auto-accepted on their strength."""


def compare_dob(a: DobPart, b: DobPart) -> tuple[str, float]:
    if (a.date is None and a.year is None) or (b.date is None and b.year is None):
        return "missing", 0.0

    if a.date and b.date:
        # Checked before equality on purpose. Two records both reading
        # 01-01-1986 are *equal dates*, but in Indian data they are usually
        # two enrolment placeholders that happen to share a birth year, not
        # two people born on New Year's Day. Scoring that as `exact` let an
        # identical name auto-accept over a plainly differing father's name.
        # Genuine 1 January births are penalised by this; that is the safer
        # direction to be wrong in.
        if a.is_placeholder and b.is_placeholder:
            if a.year == b.year:
                return "placeholder_year", DOB_TIERS["placeholder_year"]
            if abs((a.year or 0) - (b.year or 0)) == 1:
                return "year_off_by_one", DOB_TIERS["year_off_by_one"]
            return "none", 0.0
        if a.date == b.date:
            return "exact", DOB_TIERS["exact"]
        if a.is_placeholder or b.is_placeholder:
            if a.year == b.year:
                return "placeholder_year", DOB_TIERS["placeholder_year"]
            if abs((a.year or 0) - (b.year or 0)) == 1:
                return "year_off_by_one", DOB_TIERS["year_off_by_one"]
            return "none", 0.0
        if (
            a.year == b.year
            and a.date.day == b.date.month
            and a.date.month == b.date.day
        ):
            return "transposed", DOB_TIERS["transposed"]
        if (
            a.year == b.year
            and a.date.month == b.date.month
            and abs(a.date.day - b.date.day) <= 3
        ):
            return "near", DOB_TIERS["near"]
        if a.year == b.year:
            return "year_only", DOB_TIERS["year_only"]
        if abs((a.year or 0) - (b.year or 0)) == 1:
            return "year_off_by_one", DOB_TIERS["year_off_by_one"]
        return "none", 0.0

    # at least one side is year-only
    if a.year is not None and a.year == b.year:
        if a.is_placeholder or b.is_placeholder:
            return "placeholder_year", DOB_TIERS["placeholder_year"]
        return "year_only", DOB_TIERS["year_only"]
    if a.year and b.year and abs(a.year - b.year) == 1:
        return "year_off_by_one", DOB_TIERS["year_off_by_one"]
    return "none", 0.0


# --------------------------------------------------------------------------
# Mobile comparator
# --------------------------------------------------------------------------
# A mobile number is the nearest thing here to a unique identifier, but it is
# asymmetric evidence: agreement is very strong, disagreement is weak. People
# change numbers, families share a handset, and one person often has two.
# So an exact match can promote a pair, while a mismatch only contributes a
# small amount of contradiction weight -- never a veto on its own.

MOBILE_TIERS = {"exact": 1.0, "typo": 0.0, "differs": 0.0, "missing": 0.0}


def _digit_typo(left: str, right: str) -> bool:
    """One substituted digit, or one adjacent transposition."""
    if len(left) != len(right):
        return False
    diffs = [i for i, (x, y) in enumerate(zip(left, right)) if x != y]
    if len(diffs) == 1:
        return True
    if len(diffs) == 2 and diffs[1] == diffs[0] + 1:
        i = diffs[0]
        return left[i] == right[i + 1] and left[i + 1] == right[i]
    return False


def compare_mobile(a, b, cfg: MatchConfig) -> tuple[str, float]:
    """Best tier across the cross product, since a cell may hold two numbers."""
    if a.is_empty() or b.is_empty():
        return "missing", 0.0
    for left in a.numbers:
        if left in b.numbers:
            return "exact", 1.0
    for left in a.numbers:
        for right in b.numbers:
            if _digit_typo(left, right):
                return "typo", cfg.mobile_typo_credit
    return "differs", 0.0


# --------------------------------------------------------------------------
# Rubric
# --------------------------------------------------------------------------


@dataclass
class PairScore:
    total: float = 0.0
    bucket: str = "drop"
    raw_total: float = 0.0
    """Weighted agreement before the coverage confidence factor."""
    coverage: float = 0.0
    confidence: float = 1.0
    sims: dict[str, float] = field(default_factory=dict)
    points: dict[str, float] = field(default_factory=dict)
    dob_tier: str = "missing"
    mobile_tier: str = "missing"
    contradictions: list[str] = field(default_factory=list)
    contradiction_weight: float = 0.0
    flags: list[str] = field(default_factory=list)
    detail: dict = field(default_factory=dict)

    # Convenience accessors kept for the DB layer and the review workbook.
    @property
    def name_sim(self) -> float:
        return self.sims.get("name", 0.0)

    @property
    def father_sim(self) -> float:
        return self.sims.get("father", 0.0)

    @property
    def mother_sim(self) -> float:
        return self.sims.get("mother", 0.0)

    @property
    def name_points(self) -> float:
        return self.points.get("name", 0.0)

    @property
    def father_points(self) -> float:
        return self.points.get("father", 0.0)

    @property
    def mother_points(self) -> float:
        return self.points.get("mother", 0.0)

    @property
    def dob_points(self) -> float:
        return self.points.get("dob", 0.0)

    @property
    def mobile_points(self) -> float:
        return self.points.get("mobile", 0.0)


def _bucket_for(total: float, cfg: MatchConfig) -> str:
    # High and Medium start strictly above their cut-off: 75 itself is Medium,
    # 50 itself is Low. Low includes its floor.
    if total > cfg.buckets.strong:
        return "strong"
    if total > cfg.buckets.medium:
        return "medium"
    if total >= cfg.buckets.low:
        return "low"
    return "drop"


_ORDER = {"drop": 0, "low": 1, "medium": 2, "strong": 3}
_ORDER_INV = {v: k for k, v in _ORDER.items()}


def _cap(bucket: str, ceiling: str) -> str:
    return _ORDER_INV[min(_ORDER[bucket], _ORDER[ceiling])]


def _compare_parents(
    new_rec: Record,
    list_rec: Record,
    father_weights: TokenWeights,
    mother_weights: TokenWeights,
    cfg: MatchConfig,
) -> tuple[NameResult, NameResult, bool]:
    """Compare father-to-father and mother-to-mother, but check the crossed
    pairing too: spreadsheets get these two columns transposed often enough
    that silently scoring zero on both is the wrong answer.
    """
    direct_f = compare_names(new_rec.father, list_rec.father, father_weights, cfg)
    direct_m = compare_names(new_rec.mother, list_rec.mother, mother_weights, cfg)

    if not cfg.parent_swap_check:
        return direct_f, direct_m, False

    both_sides_have_both = (
        not new_rec.father.is_empty()
        and not new_rec.mother.is_empty()
        and not list_rec.father.is_empty()
        and not list_rec.mother.is_empty()
    )
    if not both_sides_have_both:
        return direct_f, direct_m, False

    crossed_f = compare_names(new_rec.father, list_rec.mother, mother_weights, cfg)
    crossed_m = compare_names(new_rec.mother, list_rec.father, father_weights, cfg)

    direct_score = direct_f.sim + direct_m.sim
    crossed_score = crossed_f.sim + crossed_m.sim
    if crossed_score - direct_score > cfg.parent_swap_margin:
        return crossed_f, crossed_m, True
    return direct_f, direct_m, False


def score_pair(
    new_rec: Record,
    list_rec: Record,
    name_weights: TokenWeights,
    father_weights: TokenWeights,
    cfg: MatchConfig,
    mother_weights: TokenWeights | None = None,
) -> PairScore:
    """Score one candidate pair. Pure; safe to call in any order.

    `mother_weights` defaults to `father_weights`, since parent-name token
    frequencies are drawn from the same population.
    """
    mother_weights = mother_weights or father_weights
    score = PairScore()

    name_res = compare_names(new_rec.name, list_rec.name, name_weights, cfg)
    father_res, mother_res, swapped = _compare_parents(
        new_rec, list_rec, father_weights, mother_weights, cfg
    )
    dob_tier, dob_fraction = compare_dob(new_rec.dob, list_rec.dob)
    mobile_tier, mobile_fraction = compare_mobile(new_rec.mobile, list_rec.mobile, cfg)

    score.dob_tier = dob_tier
    score.mobile_tier = mobile_tier

    # --- which fields can actually be compared ---------------------------
    shared = new_rec.present_fields() & list_rec.present_fields()
    if swapped:
        score.flags.append("parent_fields_swapped")

    fractions = {
        "name": name_res.sim,
        "father": father_res.sim,
        "mother": mother_res.sim,
        "dob": dob_fraction,
        "mobile": mobile_fraction,
    }
    score.sims = {k: round(v, 4) for k, v in fractions.items()}

    base = cfg.weights.as_map()
    live = {f: w for f, w in base.items() if f in shared}
    for f in base:
        if f not in shared:
            score.flags.append(f"{f}_missing")

    if not live:
        score.flags.append("no_comparable_fields")
        return score

    # --- coverage confidence ---------------------------------------------
    # Pro-rata redistribution alone would let a two-field comparison reach a
    # flat 100. The coverage factor says: we agree strongly on what we could
    # see, but we could not see much.
    score.coverage = sum(live.values()) / cfg.weights.total()
    score.confidence = min(
        1.0, (score.coverage / cfg.target_coverage) ** cfg.coverage_gamma
    )

    scale = cfg.weights.total() / sum(live.values())
    effective = {f: w * scale for f, w in live.items()}
    score.points = {
        f: round(effective[f] * fractions[f] * score.confidence, 4) for f in effective
    }
    score.raw_total = sum(effective[f] * fractions[f] for f in effective)
    score.total = sum(score.points.values())

    # --- contradictions ---------------------------------------------------
    # Counted and weighted rather than handled by one-off rules, so that two
    # weak disagreements can together outweigh a good name match while one
    # alone cannot.
    cw = cfg.contradictions.as_map()

    if new_rec.gender and list_rec.gender and new_rec.gender != list_rec.gender:
        score.contradictions.append("gender")

    both_real_dob = (
        new_rec.dob.date is not None
        and list_rec.dob.date is not None
        and not new_rec.dob.is_placeholder
        and not list_rec.dob.is_placeholder
    )
    if both_real_dob:
        gap = abs((new_rec.dob.year or 0) - (list_rec.dob.year or 0))
        if gap > cfg.veto_year_gap:
            score.contradictions.append("dob_year_gap")

    if "father" in shared and father_res.sim < cfg.name_contradiction_floor:
        score.contradictions.append("father")
    if "mother" in shared and mother_res.sim < cfg.name_contradiction_floor:
        score.contradictions.append("mother")
    if mobile_tier == "differs":
        score.contradictions.append("mobile")

    weight = sum(cw.get(c, 1.0) for c in score.contradictions)
    had_contradiction = bool(score.contradictions)

    # An exact mobile match can excuse a mistyped DOB or a differently
    # recorded parent -- but not a gender difference. Two people sharing a
    # handset is exactly the case that must still be dropped.
    offsettable = sum(
        cw.get(c, 1.0) for c in score.contradictions if c != "gender"
    )
    if mobile_tier == "exact" and offsettable > 0:
        credit = min(offsettable, cfg.mobile_exact_contradiction_credit)
        weight = max(0.0, weight - credit)
        score.flags.append("mobile_offsets_contradiction")
    score.contradiction_weight = round(weight, 3)

    # --- flags ------------------------------------------------------------
    if name_res.fold_assisted or father_res.fold_assisted or mother_res.fold_assisted:
        score.flags.append("fold_assisted")
    if "dob_placeholder" in new_rec.dob_flags() or "dob_placeholder" in list_rec.dob_flags():
        score.flags.append("dob_placeholder")
    for part in (new_rec.mobile, list_rec.mobile):
        for flag in part.flags():
            if flag not in score.flags:
                score.flags.append(flag)
    if name_res.agreement_rests_on_common_tokens:
        score.flags.append("common_tokens_only")
    if name_res.initial_hits or father_res.initial_hits or mother_res.initial_hits:
        score.flags.append("initial_match")

    bucket = _bucket_for(score.total, cfg)

    # --- veto -------------------------------------------------------------
    if weight >= cfg.veto_contradiction_threshold:
        score.flags.append("veto_contradictions")
        bucket = "drop"
    elif weight > 0 and name_res.sim < cfg.veto_name_sim:
        # One sub-threshold contradiction plus a shaky name is not worth a
        # reviewer's time. Above the name threshold the pair goes to review,
        # because identical names with contradicting details need a human.
        score.flags.append("veto_weak_name_with_contradiction")
        bucket = "drop"

    # --- caps -------------------------------------------------------------
    # "Structured evidence" means a DOB or mobile agreement that genuinely
    # discriminates. Two matching 01-January placeholders do not: they agree
    # only on birth year, and half the placeholder cohort shares any given
    # year. Letting them count was allowing a pair with *differing fathers* to
    # reach `strong` on an identical name alone.
    structured_support = (
        dob_tier in STRUCTURED_DOB_TIERS or mobile_tier in ("exact", "typo")
    )
    if cfg.cap_without_structured_evidence and not structured_support:
        bucket = _cap(bucket, "medium")
        score.flags.append("capped_no_structured_evidence")
    if "common_tokens_only" in score.flags:
        bucket = _cap(bucket, "medium")
        score.flags.append("capped_common_tokens")
    if score.coverage < cfg.min_coverage_for_strong:
        bucket = _cap(bucket, "medium")
        score.flags.append("capped_low_coverage")

    # --- promote ----------------------------------------------------------
    def clean(result: NameResult, threshold: float) -> bool:
        return (
            bool(result.matched)
            and result.sim >= threshold
            and result.min_matched_sim >= threshold
            and not result.unmatched_a
            and not result.unmatched_b
        )

    # Promotion is an auto-accept, so it requires the *absence* of
    # disagreement -- not merely that the disagreement was offset. The check
    # uses the pre-offset contradiction list deliberately: an exact mobile
    # may pull a pair back from a veto into review, but it must not push a
    # pair with active disagreement straight into `strong`.
    vetoed = bucket == "drop" and any(f.startswith("veto_") for f in score.flags)
    if not vetoed and not had_contradiction:
        clean_name = clean(name_res, cfg.promote_name_sim)
        parents_clean = [
            clean(result, cfg.promote_parent_sim)
            for field_name, result in (("father", father_res), ("mother", mother_res))
            if field_name in shared
        ]
        if mobile_tier == "exact" and name_res.sim >= cfg.promote_mobile_name_sim:
            bucket = "strong"
            score.flags.append("promoted_mobile_exact")
        elif mobile_tier == "exact" and dob_tier == "exact":
            bucket = "strong"
            score.flags.append("promoted_mobile_and_dob")
        elif dob_tier == "exact" and clean_name and parents_clean and all(parents_clean):
            bucket = "strong"
            score.flags.append("promoted_exact_dob")

    score.bucket = bucket
    score.detail = {
        "coverage": round(score.coverage, 4),
        "confidence": round(score.confidence, 4),
        "raw_total": round(score.raw_total, 2),
        "shared_fields": sorted(shared),
        "effective_weights": {f: round(w, 2) for f, w in effective.items()},
        "contradictions": score.contradictions,
        "contradiction_weight": score.contradiction_weight,
        "name": {
            "matched": name_res.matched,
            "unmatched_new": name_res.unmatched_a,
            "unmatched_list": name_res.unmatched_b,
            "initials": name_res.initial_hits,
        },
        "father": {
            "matched": father_res.matched,
            "unmatched_new": father_res.unmatched_a,
            "unmatched_list": father_res.unmatched_b,
        },
        "mother": {
            "matched": mother_res.matched,
            "unmatched_new": mother_res.unmatched_a,
            "unmatched_list": mother_res.unmatched_b,
        },
        "mobile": {
            "tier": mobile_tier,
            "new": new_rec.mobile.numbers,
            "list": list_rec.mobile.numbers,
        },
        "parent_fields_swapped": swapped,
    }
    return score
