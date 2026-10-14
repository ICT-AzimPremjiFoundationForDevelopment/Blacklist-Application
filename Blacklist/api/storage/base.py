"""Where uploaded workbooks live.

Hosting is undecided, so this is a port with a local-disk implementation now
and a blob one when it is needed. Keys are content-addressed and generated
here; the client's filename is metadata on the database row and never part of
a path, so an upload called `..\\..\\namematch\\cli.py` cannot steer a write.
"""

from __future__ import annotations

import hashlib
from dataclasses import dataclass
from pathlib import Path
from typing import BinaryIO, Protocol, runtime_checkable


@dataclass(frozen=True)
class Stored:
    key: str
    sha256: str
    byte_size: int


@runtime_checkable
class Storage(Protocol):
    name: str

    def put(self, kind: str, fileobj: BinaryIO) -> Stored: ...

    def open(self, key: str) -> BinaryIO: ...

    def local_path(self, key: str) -> Path:
        """A real filesystem path for `key`.

        The engine reads workbooks with pandas, which wants a path. A backend
        that has no local files is expected to download to a temporary one and
        return that.
        """
        ...

    def delete(self, key: str) -> None: ...


def digest_and_size(fileobj: BinaryIO, chunk: int = 1 << 20) -> tuple[str, int]:
    """SHA-256 and length of `fileobj`, read from wherever it currently is."""
    sha, size = hashlib.sha256(), 0
    while block := fileobj.read(chunk):
        sha.update(block)
        size += len(block)
    return sha.hexdigest(), size
