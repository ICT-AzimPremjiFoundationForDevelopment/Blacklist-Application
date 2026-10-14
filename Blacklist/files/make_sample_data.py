"""Generate two sample spreadsheets so you can run the pipeline immediately.

    python make_sample_data.py
    python -m namematch run --db demo.db

The two files are written into Blacklist/ and New Admissions/, which is where
`run` looks when given no file arguments.

The reference list has 200 people and is deliberately SPARSE, mirroring a real
master list: everyone has a name, most have a DOB, only about half have a
father's name, a third a mother's name, and a third a mobile number. The new
file has 2,000 records with near-complete data, of which 60 are deliberate
duplicates of list entries, each corrupted the way real data is corrupted:
transliteration drift, initials, honorifics, transposed dates, 01-January
placeholders, +91 prefixes, filler phone numbers, swapped parent columns.
"""

from __future__ import annotations

import random
import os
import sys
from pathlib import Path

import pandas as pd

# See the same block in evaluate_sample.py: this script lives in a
# subdirectory, so the project root has to go on sys.path before the package
# can be imported, whatever the working directory is.
_HERE = Path(__file__).resolve().parent
PROJECT_ROOT = next(
    (p for p in (_HERE, *_HERE.parents) if (p / "namematch" / "__init__.py").is_file()),
    _HERE,
)
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))
os.environ.setdefault("NAMEMATCH_ROOT", str(PROJECT_ROOT))

from namematch import paths  # noqa: E402  (must follow the sys.path fix above)

random.seed(20260918)

GIVEN = [
    "Ramesh", "Suresh", "Mahesh", "Rajesh", "Anita", "Sunita", "Priya", "Deepa",
    "Krishna", "Lakshmi", "Venkatesh", "Narayan", "Vishwanath", "Prathap",
    "Sandhya", "Kavita", "Manoj", "Sanjay", "Vijay", "Ajay", "Ravi", "Arun",
    "Shivakumar", "Nagaraj", "Basavaraj", "Chandrashekar", "Girish", "Harish",
    "Meena", "Geeta", "Radha", "Savitri", "Aslam", "Farhan", "Imran", "Nazir",
    "Thomas", "Joseph", "Mary", "Elizabeth", "Rekha", "Usha", "Pushpa",
]
SURNAME = [
    "Kumar", "Devi", "Sharma", "Verma", "Reddy", "Naidu", "Rao", "Singh",
    "Gowda", "Shetty", "Hegde", "Patil", "Desai", "Iyer", "Nair", "Menon",
    "Khan", "Sheikh", "Ansari", "Das", "Mukherjee", "Bhattacharya", "Kumari",
]

# The corruptions real data actually contains.
FOLD_SWAPS = [
    ("sh", "s"), ("aa", "a"), ("ee", "i"), ("th", "t"), ("ksh", "x"),
    ("w", "v"), ("v", "w"), ("oo", "u"),
]
HONORIFICS = ["Shri ", "Smt ", "Sri ", "Kum ", "Late "]


def a_name() -> str:
    return f"{random.choice(GIVEN)} {random.choice(SURNAME)}"


def a_mobile() -> str:
    return f"{random.choice('6789')}{random.randint(10**8, 10**9 - 1)}"


def corrupt_mobile(number: str) -> str:
    roll = random.random()
    if roll < 0.18:
        return f"+91 {number[:5]} {number[5:]}"
    if roll < 0.30:
        return f"0{number}"
    if roll < 0.38:
        return f"+91-{number}"
    if roll < 0.44:  # one mistyped digit
        pos = random.randrange(1, 10)
        digit = str((int(number[pos]) + 1) % 10)
        return number[:pos] + digit + number[pos + 1:]
    if roll < 0.50:  # a second number in the same cell
        return f"{number} / {a_mobile()}"
    if roll < 0.54:  # number changed entirely -- churn
        return a_mobile()
    return number


def a_dob() -> str:
    year = random.randint(1955, 2005)
    if random.random() < 0.12:  # placeholder cohort
        return f"01/01/{year}"
    return f"{random.randint(1, 28):02d}/{random.randint(1, 12):02d}/{year}"


def corrupt_name(name: str) -> str:
    out = name
    roll = random.random()
    if roll < 0.30:  # transliteration drift
        src, dst = random.choice(FOLD_SWAPS)
        out = out.replace(src, dst, 1)
    elif roll < 0.45:  # collapse the given name to an initial
        parts = out.split()
        if len(parts) > 1:
            out = f"{parts[0][0]}. {' '.join(parts[1:])}"
    elif roll < 0.55:  # honorific bolted on
        out = random.choice(HONORIFICS) + out
    elif roll < 0.65:  # surname dropped
        out = out.split()[0]
    elif roll < 0.72:  # reversed order
        out = " ".join(reversed(out.split()))
    if random.random() < 0.15:  # case and spacing noise
        out = out.upper() if random.random() < 0.5 else out.replace(" ", "  ")
    return out


def corrupt_dob(dob: str) -> str:
    roll = random.random()
    day, month, year = dob.split("/")
    if roll < 0.20:  # day/month transposed
        return f"{month}/{day}/{year}"
    if roll < 0.32:  # different format
        return f"{year}-{month}-{day}"
    if roll < 0.40:  # became a placeholder
        return f"01/01/{year}"
    if roll < 0.46:  # year only
        return year
    if roll < 0.50:  # off by a day
        return f"{int(day) % 28 + 1:02d}/{month}/{year}"
    return dob


def main() -> None:
    reference = []
    for index in range(1, 201):
        # A sparse master list: name always, the rest only sometimes. This is
        # the case the coverage model exists for.
        row = {
            "Sl No": index,
            "Name of Person": a_name(),
            "Father's Name": a_name() if random.random() < 0.55 else None,
            "Mother's Name": a_name() if random.random() < 0.35 else None,
            "Date of Birth": a_dob() if random.random() < 0.80 else None,
            "Mobile No": a_mobile() if random.random() < 0.35 else None,
            "Gender": random.choice(["M", "F"]) if random.random() < 0.70 else None,
            "Village": random.choice(["Anekal", "Attibele", "Sarjapur", "Hoskote"]),
        }
        reference.append(row)

    duplicates = random.sample(reference, 60)
    new_rows = []

    for index, person in enumerate(duplicates, start=1):
        # New records are near-complete, so whichever fields the master list
        # happens to carry are the ones that get compared.
        father = person["Father's Name"] or a_name()
        mother = person["Mother's Name"] or a_name()
        row = {
            "user_id": f"U{index:05d}",
            "full_name": corrupt_name(person["Name of Person"]),
            "father_name": corrupt_name(father),
            "mother_name": corrupt_name(mother),
            "dob": corrupt_dob(person["Date of Birth"] or a_dob()),
            "mobile": corrupt_mobile(person["Mobile No"] or a_mobile()),
            "sex": person["Gender"] or random.choice(["M", "F"]),
        }
        if random.random() < 0.10:  # father's name absent on the new side too
            row["father_name"] = None
        if random.random() < 0.08:  # parent columns transposed
            row["father_name"], row["mother_name"] = row["mother_name"], row["father_name"]
        if random.random() < 0.10:  # filler phone number
            row["mobile"] = random.choice(["9999999999", "1234567890", "0000000000"])
        new_rows.append(row)

    for index in range(61, 2001):
        new_rows.append(
            {
                "user_id": f"U{index:05d}",
                "full_name": a_name(),
                "father_name": a_name(),
                "mother_name": a_name(),
                "dob": a_dob(),
                "mobile": a_mobile(),
                "sex": random.choice(["M", "F"]),
            }
        )

    random.shuffle(new_rows)

    # Written straight into the folders the tool picks inputs up from, so
    # `python -m namematch run` finds them with no arguments.
    list_path = paths.list_dir() / "sample_list.xlsx"
    new_path = paths.new_dir() / "sample_new.xlsx"
    list_path.parent.mkdir(parents=True, exist_ok=True)
    new_path.parent.mkdir(parents=True, exist_ok=True)
    pd.DataFrame(reference).to_excel(list_path, index=False)
    pd.DataFrame(new_rows).to_excel(new_path, index=False)
    print(f"{list_path}  {len(reference)} rows")
    print(f"{new_path}   {len(new_rows)} rows ({len(duplicates)} planted duplicates)")
    print("\nmaster list field coverage:")
    for label, key in (
        ("name", "Name of Person"), ("dob", "Date of Birth"),
        ("mobile", "Mobile No"), ("father", "Father's Name"),
        ("mother", "Mother's Name"), ("gender", "Gender"),
    ):
        filled = sum(1 for r in reference if r.get(key))
        print(f"  {label:<8} {filled / len(reference):6.1%}")
    print("\nThe two files use completely different column headers on purpose,")
    print("to exercise the column auto-detection.")


if __name__ == "__main__":
    main()
