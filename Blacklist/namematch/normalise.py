"""Normalisation for Indian name and date-of-birth data.

Both sides of the comparison must go through *exactly* this code. The raw
values are never overwritten -- reviewers need to see what was actually
submitted, not what the folder made of it.
"""

from __future__ import annotations

import datetime as _dt
import hashlib
import re
import unicodedata
from dataclasses import dataclass, field

from .config import MatchConfig

# --------------------------------------------------------------------------
# Vocabulary
# --------------------------------------------------------------------------

HONORIFICS = {
    "shri", "sri", "shree", "sree", "smt", "smtt", "srimathi", "srimati",
    "kum", "kumari", "mr", "mrs", "ms", "miss", "master", "mstr",
    "dr", "doctor", "prof", "professor", "er", "adv", "advocate",
    "late", "shrimati", "sardar", "sardarji", "haji", "hajji", "syed",
    "capt", "col", "maj", "lt", "gen", "rev", "pt", "pandit", "thiru",
    "selvi", "selvan", "janab", "begum", "sahib", "saheb",
}

RELATIONSHIP_MARKERS = {
    "s", "d", "w", "c", "o", "so", "do", "wo", "co",
    "son", "daughter", "wife", "care", "of",
    "putra", "putri", "putn", "bin", "binte", "binti", "ibn",
    "father", "husband", "guardian", "fathers", "father's",
}

# 'Md' / 'Mohd' are *not* honorifics -- they abbreviate a given name. Deleting
# them destroys the only distinguishing token in many records.
MUHAMMAD_VARIANTS = {
    "md", "mohd", "muhd", "mohad", "mohd.", "mohamad", "mohamed", "mohammad",
    "mohammed", "muhamad", "muhammad", "muhammed", "mahammad", "mahmad",
}
MUHAMMAD_CANON = "muhammad"

_PUNCT_RE = re.compile(r"[^\w\s]", flags=re.UNICODE)
_WS_RE = re.compile(r"\s+")
_COMBINING_RE = re.compile(r"[\u0300-\u036f]")


# --------------------------------------------------------------------------
# Transliteration folding
# --------------------------------------------------------------------------
# Order matters: multi-character clusters before the single characters they
# contain, aspirates before vowels, doubles last.

_FOLD_STEPS: tuple[tuple[str, str], ...] = (
    # clusters
    ("ksh", "x"),
    ("chh", "ch"),
    ("shh", "sh"),
    ("gn", "n"),
    # aspirates
    ("th", "t"),
    ("dh", "d"),
    ("bh", "b"),
    ("ph", "f"),
    ("kh", "k"),
    ("gh", "g"),
    ("jh", "j"),
    ("zh", "j"),
    ("sh", "s"),
    ("z", "j"),
    # long vowels
    ("aa", "a"),
    ("ee", "i"),
    ("ii", "i"),
    ("oo", "u"),
    ("uu", "u"),
    ("ea", "i"),
    ("ie", "i"),
    ("ou", "u"),
    ("y", "i"),
)

_DOUBLE_RE = re.compile(r"([bcdfgklmnprstvx])\1+")


def fold_token(token: str, cfg: MatchConfig | None = None) -> str:
    """Collapse romanisation variance into a lossy match key.

    Krishna / Krishnaa / Krishn      -> krisn
    Vishwanath / Viswanath           -> visvanat
    Ramesh / Rameshwar               -> rames / ramesvar   (correctly distinct)

    The result is *never* shown to a human. It exists only to be compared.
    """
    cfg = cfg or MatchConfig()
    t = token
    if cfg.fold_w_to_v:
        t = t.replace("w", "v")
    if cfg.fold_b_to_v:
        t = t.replace("b", "v")
    for src, dst in _FOLD_STEPS:
        t = t.replace(src, dst)
    t = _DOUBLE_RE.sub(r"\1", t)
    # one trailing schwa or aspiration, not both, and never below 3 chars
    if len(t) > 3 and t.endswith(("a", "h")):
        t = t[:-1]
    return t or token


# --------------------------------------------------------------------------
# Name parsing
# --------------------------------------------------------------------------


@dataclass
class NamePart:
    """A normalised name field, split into full tokens and bare initials."""

    raw: str
    normalised: str = ""
    tokens: list[str] = field(default_factory=list)
    folded: list[str] = field(default_factory=list)
    initials: list[str] = field(default_factory=list)

    def is_empty(self) -> bool:
        return not self.tokens and not self.initials

    def as_dict(self) -> dict:
        return {
            "normalised": self.normalised,
            "tokens": self.tokens,
            "folded": self.folded,
            "initials": self.initials,
        }


def _strip_accents(text: str) -> str:
    decomposed = unicodedata.normalize("NFD", text)
    return unicodedata.normalize("NFC", _COMBINING_RE.sub("", decomposed))


def normalise_name(raw: str | None, cfg: MatchConfig | None = None) -> NamePart:
    cfg = cfg or MatchConfig()
    if raw is None:
        return NamePart(raw="")
    text = str(raw).strip()
    if not text or text.lower() in {"nan", "none", "na", "n/a", "-", "--"}:
        return NamePart(raw=text)

    work = _strip_accents(text).lower()
    work = _PUNCT_RE.sub(" ", work)
    work = _WS_RE.sub(" ", work).strip()

    tokens: list[str] = []
    initials: list[str] = []
    for tok in work.split(" "):
        if not tok:
            continue
        if tok in MUHAMMAD_VARIANTS:
            tokens.append(MUHAMMAD_CANON)
            continue
        if tok in HONORIFICS or tok in RELATIONSHIP_MARKERS:
            continue
        if tok.isdigit():
            continue
        if len(tok) == 1:
            initials.append(tok)
        else:
            tokens.append(tok)

    # A record that is *only* honorifics is not a name -- keep the raw tokens
    # rather than returning nothing.
    if not tokens and not initials:
        tokens = [t for t in work.split(" ") if t]

    return NamePart(
        raw=text,
        normalised=" ".join(tokens + initials),
        tokens=tokens,
        folded=[fold_token(t, cfg) for t in tokens],
        initials=initials,
    )


# --------------------------------------------------------------------------
# Date of birth
# --------------------------------------------------------------------------


@dataclass
class DobPart:
    raw: str
    date: _dt.date | None = None
    year: int | None = None
    is_placeholder: bool = False
    """01-January, or any date UIDAI-style enrolment used when only the year
    was known. Carries year-level information only."""
    year_only: bool = False
    """Source held a bare year (e.g. '1987')."""
    parse_failed: bool = False

    def iso(self) -> str | None:
        return self.date.isoformat() if self.date else None

    def flags(self) -> list[str]:
        out = []
        if self.is_placeholder:
            out.append("dob_placeholder")
        if self.year_only:
            out.append("dob_year_only")
        if self.parse_failed:
            out.append("dob_unparsed")
        if self.date is None and self.year is None:
            out.append("dob_missing")
        return out


# Both teams are told to enter dates as dd-mm-yyyy, so a numeric date is read
# day-first and nothing else. There is deliberately no month-first fallback:
# with one, "05/13/1990" was quietly read as 13 May while "05/03/1990" was
# read as 5 March, so one US-format file came out half right with no sign of
# it. Such a date is now unreadable and the upload's date check reports it.
# Two-digit years are out too: "%y" puts 05-03-60 in 2060.
# What stays besides dd-mm-yyyy cannot be misread: ISO year-first (also how
# a stringified Excel date arrives) and a named month.
_DATE_FORMATS = (
    "%d-%m-%Y", "%d/%m/%Y", "%d.%m.%Y",
    "%Y-%m-%d", "%Y/%m/%d",
    "%d-%b-%Y", "%d %b %Y", "%d-%B-%Y", "%d %B %Y",
)

_YEAR_RE = re.compile(r"^(19|20)\d{2}$")


def normalise_dob(raw, cfg: MatchConfig | None = None) -> DobPart:
    """Parse a DOB from an Excel date, a datetime, or a day-first string
    (dd-mm-yyyy and its / and . variants), an ISO date or a named month.
    Anything else is `parse_failed`; it is never guessed month-first.
    """
    if raw is None:
        return DobPart(raw="")

    if isinstance(raw, _dt.datetime):
        raw_date = raw.date()
    elif isinstance(raw, _dt.date):
        raw_date = raw
    else:
        raw_date = None

    if raw_date is not None:
        return DobPart(
            raw=raw_date.isoformat(),
            date=raw_date,
            year=raw_date.year,
            is_placeholder=(raw_date.month == 1 and raw_date.day == 1),
        )

    text = str(raw).strip()
    if not text or text.lower() in {"nan", "none", "na", "n/a", "-", "--", "nat"}:
        return DobPart(raw=text)

    if _YEAR_RE.match(text):
        return DobPart(raw=text, year=int(text), year_only=True)

    cleaned = text.split(" 00:00")[0].strip()
    for fmt in _DATE_FORMATS:
        try:
            parsed = _dt.datetime.strptime(cleaned, fmt).date()
        except ValueError:
            continue
        return DobPart(
            raw=text,
            date=parsed,
            year=parsed.year,
            is_placeholder=(parsed.month == 1 and parsed.day == 1),
        )

    # last resort: a four-digit year embedded somewhere
    match = re.search(r"(19|20)\d{2}", cleaned)
    if match:
        return DobPart(raw=text, year=int(match.group(0)), year_only=True, parse_failed=True)

    return DobPart(raw=text, parse_failed=True)


# --------------------------------------------------------------------------
# Mobile number
# --------------------------------------------------------------------------

_DIGITS_RE = re.compile(r"\d+")
_MOBILE_SPLIT_RE = re.compile(r"[,;/|&]| or | and ", flags=re.IGNORECASE)

# Datasets are full of these. Treating one as a real number would match every
# other record carrying the same filler, so they are discarded as missing.
PLACEHOLDER_MOBILES = {
    "0000000000", "1111111111", "1234567890", "0123456789", "9999999999",
    "8888888888", "7777777777", "6666666666", "9876543210", "9999999998",
    "1231231234", "9000000000", "9111111111",
}


# Metro STD codes, without the leading zero. An 11-digit string beginning
# "0" followed by one of these is a landline, not a mobile: "080-2555 1234"
# would otherwise strip to 8025551234, pass the 6-9 first-digit test, and
# become a fake mobile number that could match another record.
METRO_STD_CODES = {"11", "20", "22", "33", "40", "44", "79", "80"}


def _is_placeholder_mobile(digits: str) -> bool:
    if digits in PLACEHOLDER_MOBILES:
        return True
    if len(set(digits)) <= 2:  # 9898989898, 9999988888
        return True
    ascending = "".join(str((int(digits[0]) + i) % 10) for i in range(len(digits)))
    return digits == ascending


@dataclass
class MobilePart:
    raw: str
    numbers: list[str] = field(default_factory=list)
    """Zero or more valid 10-digit Indian mobile numbers, de-duplicated."""
    rejected: list[str] = field(default_factory=list)
    had_placeholder: bool = False
    had_invalid: bool = False

    def is_empty(self) -> bool:
        return not self.numbers

    def flags(self) -> list[str]:
        out = []
        if self.had_placeholder:
            out.append("mobile_placeholder")
        if self.had_invalid:
            out.append("mobile_invalid")
        if len(self.numbers) > 1:
            out.append("mobile_multiple")
        return out

    def as_dict(self) -> dict:
        return {"numbers": self.numbers, "rejected": self.rejected}


def normalise_mobile(raw, cfg: MatchConfig | None = None) -> MobilePart:
    """Extract valid Indian mobile numbers from whatever the cell contains.

    Handles +91 / 0 prefixes, spaces and hyphens, Excel numeric cells that lost
    a leading zero, and cells holding two numbers separated by / or comma.
    Rejects landlines, short numbers and obvious fillers.
    """
    if raw is None:
        return MobilePart(raw="")

    if isinstance(raw, float) and raw.is_integer():
        text = str(int(raw))
    else:
        text = str(raw).strip()

    if not text or text.lower() in {"nan", "none", "na", "n/a", "-", "--", "nil"}:
        return MobilePart(raw=text)

    part = MobilePart(raw=text)
    seen: set[str] = set()

    for chunk in _MOBILE_SPLIT_RE.split(text):
        digits = "".join(_DIGITS_RE.findall(chunk))
        if not digits:
            continue
        if len(digits) == 12 and digits.startswith("91"):
            digits = digits[2:]
        elif len(digits) == 13 and digits.startswith("091"):
            digits = digits[3:]
        elif len(digits) == 11 and digits.startswith("0"):
            if digits[1:3] in METRO_STD_CODES:
                part.had_invalid = True
                part.rejected.append(digits)
                continue
            digits = digits[1:]
        elif len(digits) > 10:
            digits = digits[-10:]

        # Filler numbers are checked before validity, so the flag says *why*
        # the value was discarded rather than lumping 1234567890 in with typos.
        if len(digits) == 10 and _is_placeholder_mobile(digits):
            part.had_placeholder = True
            part.rejected.append(digits)
            continue
        if len(digits) != 10 or digits[0] not in "6789":
            part.had_invalid = True
            part.rejected.append(digits)
            continue
        if digits not in seen:
            seen.add(digits)
            part.numbers.append(digits)

    return part


# --------------------------------------------------------------------------
# Record
# --------------------------------------------------------------------------


@dataclass
class Record:
    side: str
    source_row: int
    source_key: str | None
    name: NamePart
    father: NamePart
    dob: DobPart
    mother: NamePart = field(default_factory=lambda: NamePart(raw=""))
    mobile: MobilePart = field(default_factory=lambda: MobilePart(raw=""))
    gender: str | None = None
    # Classified-list side only: "black" or "grey". None on the applicant side.
    list_type: str | None = None
    # Classified-list side only: who listed the student, when and why (see
    # LISTING_FIELDS). Shown to the reviewer; never part of the score.
    listing: dict = field(default_factory=dict)
    # Classified-list side only: PROFILE_FIELDS. Stored, nothing more.
    profile: dict = field(default_factory=dict)
    extra: dict = field(default_factory=dict)
    record_id: int | None = None

    @property
    def identity_hash(self) -> str:
        """Stable across runs, so reviewer decisions survive re-ingestion of
        the same spreadsheets."""
        basis = "|".join(
            [
                self.name.normalised,
                self.father.normalised,
                self.mother.normalised,
                self.dob.iso() or (str(self.dob.year) if self.dob.year else ""),
                ",".join(sorted(self.mobile.numbers)),
            ]
        )
        return hashlib.sha1(basis.encode("utf-8")).hexdigest()

    def dob_flags(self) -> list[str]:
        return self.dob.flags()

    def present_fields(self) -> set[str]:
        out = set()
        if not self.name.is_empty():
            out.add("name")
        if not self.father.is_empty():
            out.add("father")
        if not self.mother.is_empty():
            out.add("mother")
        if not self.mobile.is_empty():
            out.add("mobile")
        if self.dob.date is not None or self.dob.year is not None:
            out.add("dob")
        return out


def normalise_gender(raw) -> str | None:
    if raw is None:
        return None
    text = str(raw).strip().lower()
    if not text or text in {"nan", "none", "na", "n/a", "-"}:
        return None
    if text[0] == "m":
        return "m"
    if text[0] == "f":
        return "f"
    if text[0] in {"t", "o"}:
        return "o"
    return None


LIST_TYPES = ("black", "grey")

# What the classified file says about each listing, beyond the person: field
# key and the heading it is shown under. Read from the classified file only.
LISTING_FIELDS: tuple[tuple[str, str], ...] = (
    ("spoc_reference", "SPOC reference"),
    ("created_by", "Created By"),
    ("created_date", "Created Date"),
    ("last_modified_by", "Last Modified By"),
    ("last_modified_date", "Last Modified Date"),
    ("reason", "Reason"),
    ("comments", "Comments"),
    ("campus", "Campus"),
)
LISTING_KEYS = tuple(key for key, _ in LISTING_FIELDS)

# More about the listed student, from the classified file only. Stored with the
# record and nothing else: not scored, not shown to reviewers, and not part of
# the scoring fingerprint (pipeline.scoring_basis), so adding or changing them
# sends nobody back to be scored. Kept so a future scoring change can use them.
PROFILE_FIELDS: tuple[tuple[str, str], ...] = (
    ("first_name", "First Name"),
    ("middle_name", "Middle Name"),
    ("last_name", "Last Name"),
    ("personal_email", "Personal Mail ID"),
    ("enrolled_program", "Enrolled Program"),
    ("mentor", "Mentor"),
    ("father_mobile", "Father's Number"),
    ("father_email", "Father's Mail ID"),
    ("mother_mobile", "Mother's Number"),
    ("mother_email", "Mother's Mail ID"),
)
PROFILE_KEYS = tuple(key for key, _ in PROFILE_FIELDS)


def normalise_listing_value(raw) -> str | None:
    """A listing cell as display text. Dates lose a midnight time, and a whole
    number reads the same however Excel stored it."""
    if raw is None or (isinstance(raw, float) and raw != raw):
        return None
    if isinstance(raw, _dt.datetime):
        if (raw.hour, raw.minute, raw.second) == (0, 0, 0):
            return raw.date().isoformat()
        return raw.strftime("%Y-%m-%d %H:%M")
    if isinstance(raw, _dt.date):
        return raw.isoformat()
    if isinstance(raw, float) and raw.is_integer():
        raw = int(raw)
    text = str(raw).strip()
    return text or None


def normalise_list_type(raw) -> str:
    """Black or Grey. Anything that is not plainly Grey -- a blank cell, a
    typo -- is treated as Black, the stricter of the two, so an unlabelled
    record is never quietly given the lighter treatment.

    "Gray" is the same list, and so is "Blue": the Greylist's earlier name,
    still accepted so classified files written before the rename read the
    same as they always did."""
    text = str(raw or "").strip().lower()
    return "grey" if text.startswith(("grey", "gray", "blue")) else "black"


def normalise_key(raw) -> str | None:
    """An ID cell as text. A whole number reads the same however Excel stored
    it -- 1001, 1001.0 -- since a blank elsewhere in the column turns pandas'
    integers into floats, and the admission ID must not change with it."""
    if raw is None or (isinstance(raw, float) and raw != raw):
        return None
    if isinstance(raw, float) and raw.is_integer():
        raw = int(raw)
    text = str(raw).strip()
    return text or None


def build_record(
    side: str,
    source_row: int,
    row: dict,
    cfg: MatchConfig | None = None,
) -> Record:
    """`row` uses canonical keys: name, father, mother, dob, mobile, gender, id,
    and on the list side list_type."""
    cfg = cfg or MatchConfig()
    known = {"name", "father", "mother", "dob", "mobile", "gender", "id", "list_type"}
    profile: dict = {}
    if side == "list":
        known |= set(LISTING_KEYS) | set(PROFILE_KEYS)
        profile = {key: normalise_listing_value(row.get(key)) for key in PROFILE_KEYS}
    name = row.get("name")
    if side == "list" and not normalise_listing_value(name):
        # Matching is on the full name. A file with no full name for this
        # student falls back to the parts, in order.
        parts = [profile.get(k) for k in ("first_name", "middle_name", "last_name")]
        name = " ".join(p for p in parts if p) or name
    return Record(
        side=side,
        source_row=source_row,
        source_key=normalise_key(row.get("id")),
        name=normalise_name(name, cfg),
        father=normalise_name(row.get("father"), cfg),
        mother=normalise_name(row.get("mother"), cfg),
        dob=normalise_dob(row.get("dob"), cfg),
        mobile=normalise_mobile(row.get("mobile"), cfg),
        gender=normalise_gender(row.get("gender")),
        list_type=normalise_list_type(row.get("list_type")) if side == "list" else None,
        listing={key: normalise_listing_value(row.get(key)) for key in LISTING_KEYS}
        if side == "list"
        else {},
        profile=profile,
        extra={k: v for k, v in row.items() if k not in known},
    )
