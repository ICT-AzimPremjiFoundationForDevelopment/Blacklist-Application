"""Where the workbooks live.

Operators drop spreadsheets into folders rather than typing paths, so the two
inputs are discovered by convention and picked newest-first by modification
time:

    Blacklist/        the reference list   (was sample_list.xlsx)
    New Admissions/   the records to check (was sample_new.xlsx)
    Results/          every workbook this tool writes

The three folders sit beside the package, so they are found the same way from
any working directory -- `python -m namematch run` from D:\\ or from a
subdirectory uses the same Blacklist/, New Admissions/ and Results/. Set
NAMEMATCH_ROOT to point them somewhere else. An explicit path on the command
line always wins over discovery.

A bare `--db` filename is anchored the same way -- see db_path() -- so the
database and the workbooks a run writes cannot end up in different places.
"""

from __future__ import annotations

import os
import sys
from pathlib import Path

LIST_DIR = "Blacklist"
NEW_DIR = "New Admissions"
RESULTS_DIR = "Results"

# .xls is included for discovery because that is what an operator may well
# drop in; whether pandas can read it is a separate problem with its own error.
WORKBOOK_SUFFIXES = (".xlsx", ".xlsm", ".xls")


def root() -> Path:
    """The directory the three folders live in.

    Anchored to the package's own location rather than the working directory:
    the folders belong to the project, and an output silently landing in
    whatever directory the terminal was sitting in is the bug this avoids.
    An installed package has no project beside it, so that case falls back to
    the working directory.
    """
    explicit = os.environ.get("NAMEMATCH_ROOT")
    if explicit:
        return Path(explicit)
    beside_package = Path(__file__).resolve().parent.parent
    if {"site-packages", "dist-packages"} & set(beside_package.parts):
        return Path.cwd()
    return beside_package


def list_dir() -> Path:
    return root() / LIST_DIR


def new_dir() -> Path:
    return root() / NEW_DIR


def results_dir() -> Path:
    return root() / RESULTS_DIR


def _is_workbook(path: Path) -> bool:
    # ~$ files are Excel's lock files for an open workbook: same suffix, not a
    # spreadsheet. Picking one up would look exactly like a corrupt input.
    return (
        path.is_file()
        and path.suffix.lower() in WORKBOOK_SUFFIXES
        and not path.name.startswith(("~$", "."))
    )


def is_own_output(path: Path) -> bool:
    """True if `path` is a workbook this tool wrote.

    Review and evaluation workbooks get copied back into an input folder by
    accident, and a review workbook has a `new_name` column that column
    detection would cheerfully accept as the reference list -- scoring against
    the last run's output, silently. Identified by sheet layout rather than by
    filename, so renaming the file does not defeat it.
    """
    try:
        from openpyxl import load_workbook
    except ImportError:  # discovery still works, just without the guard
        return False
    try:
        workbook = load_workbook(path, read_only=True)
        try:
            sheets = {name.lower() for name in workbook.sheetnames}
        finally:
            workbook.close()
    except Exception:
        # Unreadable or not really a spreadsheet. Let the reader downstream
        # produce the real error rather than guessing here.
        return False
    review = "legend" in sheets and {"strong", "medium", "low"} <= sheets
    evaluation = {"summary", "recall", "precision", "missed"} <= sheets
    return review or evaluation


def latest_workbook(directory: str | Path, label: str) -> Path:
    """Newest spreadsheet directly inside `directory`, by modification time."""
    directory = Path(directory)
    # Paths are interpolated bare rather than with !r, which would escape every
    # backslash in a Windows path and make it unpastable.
    if not directory.is_dir():
        raise FileNotFoundError(
            f'the {label} folder "{directory}" does not exist. Create it and '
            f"drop the spreadsheet in, or pass the file path explicitly."
        )
    candidates = [p for p in directory.iterdir() if _is_workbook(p)]
    if not candidates:
        raise FileNotFoundError(
            f'no spreadsheet in the {label} folder "{directory}" '
            f"(looked for {', '.join(WORKBOOK_SUFFIXES)})."
        )
    # Ties broken by name so two files stamped in the same second are still
    # picked deterministically.
    candidates.sort(key=lambda p: (p.stat().st_mtime, p.name), reverse=True)
    for candidate in candidates:
        if is_own_output(candidate):
            print(
                f'note: ignoring "{candidate.name}" in the {label} folder -- it is '
                f"a workbook this tool wrote. Move it to {RESULTS_DIR}/.",
                file=sys.stderr,
            )
            continue
        return candidate
    raise FileNotFoundError(
        f'the {label} folder "{directory}" holds only workbooks this tool wrote. '
        f"Move them to {RESULTS_DIR}/ and drop the input spreadsheet in."
    )


def resolve_list_file(explicit: str | Path | None) -> Path:
    if explicit:
        return Path(explicit)
    return latest_workbook(list_dir(), "reference list")


def resolve_new_file(explicit: str | Path | None) -> Path:
    if explicit:
        return Path(explicit)
    return latest_workbook(new_dir(), "new records")


def db_path(name: str | Path) -> Path:
    """Place the database beside the project, like the three folders.

    Anchored the same way as Results/, and for the same reason: the outputs of
    a run are written to the project's Results/ whatever directory the terminal
    was sitting in, so a bare `--db match.db` resolving against the *working*
    directory splits a single run across two places. Results/ then accumulates
    workbooks from databases that live in unrelated folders, and because run
    ids restart per database they collide on names like `review_run1.xlsx`.

    Anything carrying its own directory -- absolute or relative -- is left
    alone, so `--db D:\\elsewhere\\match.db` still does what it says. So is a
    database URL (`--db postgresql+psycopg://...`), which is not a path at all.
    """
    if isinstance(name, str) and "://" in name:
        return name  # type: ignore[return-value]
    path = Path(name)
    if path.is_absolute() or path.parent != Path("."):
        return path
    return root() / path.name


def results_path(name: str | Path) -> Path:
    """Place an output workbook in Results/.

    A bare filename lands in the Results folder, which is created if needed.
    Anything carrying its own directory -- absolute or relative -- is left
    alone, so `--out D:\\elsewhere\\review.xlsx` still does what it says.
    """
    path = Path(name)
    if path.is_absolute() or path.parent != Path("."):
        return path
    directory = results_dir()
    directory.mkdir(parents=True, exist_ok=True)
    return directory / path.name


def find_input(name: str | Path) -> Path:
    """Locate a workbook the user named, checking Results/ as a fallback.

    Reviewers hand back the file the tool wrote, which now lives in Results/,
    so `import-decisions review.xlsx` should find it from the project root.
    """
    path = Path(name)
    if path.exists() or path.is_absolute() or path.parent != Path("."):
        return path
    fallback = results_dir() / path.name
    return fallback if fallback.exists() else path
