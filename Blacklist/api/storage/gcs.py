"""Google Cloud Storage, for hosting on Cloud Run.

Same content-addressed keys as LocalStorage, so moving between the two is a
copy of the objects and nothing else. Credentials come from the environment
(Application Default Credentials): on Cloud Run that is the service's own
service account, so no key file is ever baked into the image or the config.
"""

from __future__ import annotations

import re
import shutil
import tempfile
from pathlib import Path
from typing import BinaryIO

from .base import Stored, digest_and_size

# put() only ever produces `<kind>/<2 hex>/<64 hex>`. Keys read back from the
# database are checked against that shape rather than trusted, mirroring the
# containment check LocalStorage does on its paths -- here the risk is a key
# that reaches outside the prefix, or into the local cache directory.
_KEY = re.compile(r"^[a-z][a-z0-9_-]*/[0-9a-f]{2}/[0-9a-f]{64}$")


class GcsStorage:
    name = "gcs"

    def __init__(
        self,
        bucket: str,
        prefix: str = "",
        cache_dir: Path | None = None,
        client=None,
    ) -> None:
        if not bucket:
            raise RuntimeError(
                "NAMEMATCH_STORAGE_BACKEND=gcs needs NAMEMATCH_STORAGE_GCS_BUCKET"
            )
        if client is None:
            # Imported here so local and test runs never need the library.
            from google.cloud import storage as gcs

            client = gcs.Client()
        self._bucket = client.bucket(bucket)
        self._prefix = prefix.strip("/")
        # The engine reads workbooks by path, so local_path() downloads them.
        # Objects are immutable (content-addressed), so a cached copy can
        # never be stale. On Cloud Run /tmp is memory-backed and per instance.
        self._cache = Path(cache_dir or Path(tempfile.gettempdir()) / "namematch-gcs")

    def _check(self, key: str) -> str:
        if not _KEY.match(key):
            raise ValueError(f"not a storage key this backend issued: {key!r}")
        return key

    def _name(self, key: str) -> str:
        key = self._check(key)
        return f"{self._prefix}/{key}" if self._prefix else key

    def put(self, kind: str, fileobj: BinaryIO) -> Stored:
        fileobj.seek(0)
        sha256, byte_size = digest_and_size(fileobj)
        key = self._check(f"{kind}/{sha256[:2]}/{sha256}")
        blob = self._bucket.blob(self._name(key))
        if not blob.exists():
            from google.api_core.exceptions import PreconditionFailed

            fileobj.seek(0)
            try:
                # if_generation_match=0: create only. Two instances uploading
                # the same workbook at once both succeed -- one writes, the
                # other is refused and the bytes are identical anyway. GCS
                # uploads are atomic, so a half-written object never appears.
                blob.upload_from_file(
                    fileobj,
                    size=byte_size,
                    content_type="application/octet-stream",
                    if_generation_match=0,
                )
            except PreconditionFailed:
                pass
        return Stored(key=key, sha256=sha256, byte_size=byte_size)

    def open(self, key: str) -> BinaryIO:
        return self.local_path(key).open("rb")

    def local_path(self, key: str) -> Path:
        from google.api_core.exceptions import NotFound

        path = self._cache / self._check(key)
        if path.exists():
            return path
        path.parent.mkdir(parents=True, exist_ok=True)
        # Downloaded to a sibling then moved, so a concurrent reader never
        # sees a partial file at the final path.
        fd, tmp_name = tempfile.mkstemp(dir=path.parent, suffix=".partial")
        tmp = Path(tmp_name)
        try:
            with open(fd, "wb") as out:
                self._bucket.blob(self._name(key)).download_to_file(out)
            tmp.replace(path)
        except NotFound as error:
            raise FileNotFoundError(f"no stored object for key {key!r}") from error
        finally:
            tmp.unlink(missing_ok=True)
        return path

    def delete(self, key: str) -> None:
        from google.api_core.exceptions import NotFound

        try:
            self._bucket.blob(self._name(key)).delete()
        except NotFound:
            pass
        cached = self._cache / self._check(key)
        cached.unlink(missing_ok=True)

    def clear_cache(self) -> None:
        shutil.rmtree(self._cache, ignore_errors=True)
