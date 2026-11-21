"""Storage backend assembly."""

from __future__ import annotations

from ..config import Settings
from .base import Storage, Stored, digest_and_size
from .local import LocalStorage

__all__ = ["Storage", "Stored", "LocalStorage", "build_storage", "digest_and_size"]


def build_storage(settings: Settings) -> Storage:
    if settings.storage_backend == "local":
        root = settings.storage_local_dir
        if not root.is_absolute():
            # Relative to the project, matching how namematch.paths anchors
            # Blacklist/, New Admissions/ and Results/ -- so the upload store
            # does not move when the server is started from a different shell.
            from namematch import paths

            root = paths.root() / root
        return LocalStorage(root)

    if settings.storage_backend == "gcs":
        from .gcs import GcsStorage

        return GcsStorage(settings.storage_gcs_bucket, settings.storage_gcs_prefix)

    if settings.storage_backend == "blob":
        raise NotImplementedError(
            "Azure Blob storage is not implemented yet. The port is "
            "api/storage/base.py:Storage -- implement put/open/local_path/"
            "delete against azure-storage-blob and register it here. "
            "local_path() must download to a temporary file, because the "
            "engine reads workbooks through pandas by path."
        )

    raise RuntimeError(f"unknown storage backend {settings.storage_backend!r}")
