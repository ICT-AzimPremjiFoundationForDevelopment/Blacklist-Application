"""Tunable configuration for the matcher.

Every number in here is a starting point, not a truth. Calibrate against your
own labelled pairs (see README, "Calibration") before trusting the buckets.
"""

from __future__ import annotations

import json
from dataclasses import asdict, dataclass, field
from pathlib import Path

FIELDS = ("name", "dob", "mobile", "father", "mother")


@dataclass
class Weights:
    """Base points per field, assuming every field is present on both sides.

    Set by discriminating power, not by how much we like the field:

    - `mobile` exact is close to a unique identifier (~1 in 10^9), but it is
      also the field most often wrong -- numbers churn, families share a
      handset, and datasets are full of 9999999999. So it carries real weight
      *and* a promote path, rather than dominating the linear score.
    - `dob` exact is ~1 in 15,000 across an adult range: the strongest
      structured signal that does not change over time.
    - `name` is the anchor. Without it there is nothing to compare.
    - `father` and `mother` corroborate rather than identify. They do not
      separate siblings, and they are usually the sparse columns. Together
      they are worth about as much as the person's own name.
    """

    name: float = 28.0
    dob: float = 24.0
    mobile: float = 20.0
    father: float = 14.0
    mother: float = 14.0

    def total(self) -> float:
        return self.name + self.dob + self.mobile + self.father + self.mother

    def as_map(self) -> dict[str, float]:
        return {f: getattr(self, f) for f in FIELDS}


@dataclass
class Buckets:
    """Lower bound of each bucket. Anything under `low` is persisted but not
    exported for review."""

    strong: float = 85.0
    medium: float = 60.0
    low: float = 45.0


@dataclass
class ContradictionWeights:
    """How much each disagreement counts against a pair.

    Not all disagreements are equal. Gender is rarely recorded wrongly, so it
    is close to decisive. A differing mobile number means very little, because
    people change numbers -- which is why it is the lowest.
    """

    gender: float = 2.0
    dob_year_gap: float = 1.5
    father: float = 1.0
    mother: float = 1.0
    mobile: float = 0.5

    def as_map(self) -> dict[str, float]:
        return {
            "gender": self.gender,
            "dob_year_gap": self.dob_year_gap,
            "father": self.father,
            "mother": self.mother,
            "mobile": self.mobile,
        }


@dataclass
class MatchConfig:
    weights: Weights = field(default_factory=Weights)
    buckets: Buckets = field(default_factory=Buckets)
    contradictions: ContradictionWeights = field(default_factory=ContradictionWeights)

    # --- token comparison -------------------------------------------------
    token_sim_floor: float = 0.85
    """Jaro-Winkler below this counts as no match at all, rather than letting
    weak partials accumulate into a spurious total."""

    fold_penalty: float = 0.97
    """Similarity found only via transliteration folding is discounted by this
    factor, so raw agreement always outranks folded agreement."""

    fold_assist_gap: float = 0.10
    """If folding improved a token pair's similarity by more than this, the pair
    is flagged `fold_assisted` so reviewers know the match leaned on it."""

    initial_credit: float = 0.5
    """Credit when a lone initial matches the first letter of a full token."""

    initial_weight: float = 1.0

    # --- folding rules ----------------------------------------------------
    fold_w_to_v: bool = True
    """Viswanath / Vishwanath. Safe in practice."""

    fold_b_to_v: bool = False
    """Bishnu / Vishnu. Off by default: it also collapses genuinely distinct
    names (Bala / Vala)."""

    # --- sparse data ------------------------------------------------------
    # The master list will not have every field for every person. Pro-rata
    # redistribution alone would let a two-field comparison score a flat 100,
    # so the score is multiplied by a confidence factor derived from how much
    # of the available evidence we actually got to use.
    target_coverage: float = 0.60
    """Fraction of total field weight at which confidence reaches 1.0.

    0.60 is set just under `name` + `dob` (0.52) plus a little, so a master
    record carrying only a name and a date of birth can still reach `strong`
    when both match exactly. Raise it if your master list is mostly complete
    and you want sparse records held back; lower it if the list is very sparse
    and everything is otherwise piling up in `medium`."""

    coverage_gamma: float = 0.5
    """Exponent on (coverage / target). 0.5 is a square root: gentle. Raise it
    toward 1.0 to punish sparse records harder."""

    min_coverage_for_strong: float = 0.40
    """Below this, cap at medium however well the present fields agree."""

    # --- parent-field cross-check -----------------------------------------
    parent_swap_check: bool = True
    """Datasets get the father and mother columns transposed. If the crossed
    pairing scores materially better than the direct one, use it and flag."""

    parent_swap_margin: float = 0.25
    """How much better the crossed pairing must be before we believe it."""

    # --- mobile -----------------------------------------------------------
    mobile_typo_credit: float = 0.6
    """One substituted digit, or one adjacent transposition."""

    mobile_exact_contradiction_credit: float = 1.5
    """An exact mobile match offsets this much contradiction weight. Same
    handset with a differing recorded DOB is more likely a data error than two
    different people."""

    # --- decision rules ---------------------------------------------------
    promote_name_sim: float = 0.95
    promote_parent_sim: float = 0.95
    promote_mobile_name_sim: float = 0.90
    """An exact mobile plus a name this similar is auto-strong."""

    veto_year_gap: int = 1
    """Birth years may differ by this much without counting as a
    contradiction -- age-derived DOBs are routinely off by one."""

    veto_contradiction_threshold: float = 2.0
    """Total contradiction weight at or above which the pair is dropped."""

    name_contradiction_floor: float = 0.55
    """A parent name field below this similarity, with both sides present,
    counts as a contradiction rather than merely weak agreement."""

    veto_name_sim: float = 0.90
    """A single sub-threshold contradiction still vetoes if the person's own
    name is below this. Above it, the pair goes to review instead -- identical
    names with contradicting details need a human, not a silent drop."""

    common_token_percentile: float = 40.0
    """Token IDF at or below this percentile of the corpus counts as
    'ubiquitous' (Kumar, Devi, Singh)."""

    cap_without_structured_evidence: bool = True
    """Names alone never auto-accept. `strong` requires positive evidence from
    DOB or mobile -- the two fields that are not names."""

    # --- output -----------------------------------------------------------
    max_candidates: int = 3
    """Matches kept per applicant, best first. Each one is reviewed, and any
    Fail makes the applicant a Fail."""
    runner_up_margin: float = 100.0
    """How far below the best match another may score and still be kept.
    100 -- the whole scale -- keeps every match that reaches a bucket: under
    "any Fail is a Fail" a hidden match is one nobody reviews. It was 10 when
    runners-up were alternatives to choose between."""

    # ---------------------------------------------------------------------
    def to_json(self) -> str:
        return json.dumps(asdict(self), indent=2, sort_keys=True)

    @classmethod
    def from_file(cls, path: str | Path) -> "MatchConfig":
        return cls.from_dict(json.loads(Path(path).read_text(encoding="utf-8")))

    @classmethod
    def from_dict(cls, raw: dict) -> "MatchConfig":
        raw = dict(raw)
        weights = Weights(**raw.pop("weights", {}))
        buckets = Buckets(**raw.pop("buckets", {}))
        contradictions = ContradictionWeights(**raw.pop("contradictions", {}))
        known = {
            f
            for f in cls.__dataclass_fields__
            if f not in ("weights", "buckets", "contradictions")
        }
        unknown = set(raw) - known
        if unknown:
            raise ValueError(f"unknown config keys: {sorted(unknown)}")
        return cls(
            weights=weights, buckets=buckets, contradictions=contradictions, **raw
        )
