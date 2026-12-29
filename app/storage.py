"""File storage.

Raw bytes live here and never in Postgres. Buckets are never public:
every read goes through a short-lived presigned URL issued only after an
app-level permission check.

Two backends behind one protocol. S3Storage is production. LocalStorage
exists so dev and tests run with no AWS account — it signs its URLs the
same way and expires them the same way, so the permission path being
exercised is the real one, not a bypass.
"""

import os
import re
import shutil
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import BinaryIO, Protocol
from uuid import UUID

import jwt

from app.config import get_settings

settings = get_settings()

# Where LocalStorage's signed URLs point. Must match the route registered
# in app/routers/documents.py — and must move with it if the API ever gains
# a /v1 prefix. S3 presigned URLs are absolute and unaffected.
LOCAL_CONTENT_PATH = "/v1/documents/content"

# S3 keys cap at 1024 bytes and our prefix already spends ~250 on UUIDs.
_MAX_FILENAME = 80
_UNSAFE = re.compile(r"[^A-Za-z0-9._-]+")


def sanitise_filename(name: str) -> str:
    """Make a user-supplied filename safe to embed in a storage key.

    Filenames arrive with slashes, newlines, unicode and no length limit.
    Unsanitised they can forge key prefixes (`../`, `/`) and blow the key
    ceiling. The original is preserved in `documents.file_name`; this is
    only what goes into the key.
    """
    name = os.path.basename(name).strip()
    stem, dot, ext = name.rpartition(".")
    if not dot:
        stem, ext = name, ""
    stem = _UNSAFE.sub("_", stem).strip("._-")
    ext = _UNSAFE.sub("", ext)[:10]
    if not stem:
        stem = "file"
    stem = stem[:_MAX_FILENAME]
    return f"{stem}.{ext}" if ext else stem


def build_storage_key(
    *, tenant_id: UUID, matter_id: UUID,
    document_id: UUID, version: int, filename: str,
) -> str:
    """The hierarchy-encoding key from architecture-decisions.md.

    The database does the actual lookups; this layout exists so a human
    browsing the bucket can tell what they are looking at.

    The client segment was removed on 7 Dec 2026 along with the entity.
    That was only safe because nothing had shipped: every existing key
    embeds a client id, so making this change after launch would need a
    copy-and-repoint job across every object, not an edit here.

    NOTE: the filename lands in S3 access logs and CloudTrail, which means
    matter-related names leave the database boundary. Tracked as a gap —
    the documented key format is kept here rather than changed unilaterally.
    """
    return (
        f"{tenant_id}/{matter_id}"
        f"/documents/{document_id}/v{version}_{sanitise_filename(filename)}"
    )


class Storage(Protocol):
    def put(self, key: str, fileobj: BinaryIO, content_type: str) -> None: ...
    def open(self, key: str) -> BinaryIO: ...
    def presigned_url(
        self, key: str, *, filename: str, expires_in: int = 300, inline: bool = False
    ) -> str: ...
    def delete(self, key: str) -> None: ...


class S3Storage:
    def __init__(self, bucket: str, region: str):
        import boto3

        self._bucket = bucket
        self._client = boto3.client("s3", region_name=region)

    def put(self, key: str, fileobj: BinaryIO, content_type: str) -> None:
        self._client.upload_fileobj(
            fileobj, self._bucket, key, ExtraArgs={"ContentType": content_type}
        )

    def open(self, key: str) -> BinaryIO:
        return self._client.get_object(Bucket=self._bucket, Key=key)["Body"]

    def presigned_url(
        self, key: str, *, filename: str, expires_in: int = 300, inline: bool = False
    ) -> str:
        # ContentDisposition carries the ORIGINAL filename, so the user
        # downloads "Writ Petition.pdf" rather than the sanitised key.
        # `inline` is what lets the preview pane show a file in place
        # instead of downloading it — the thing the old tool cannot do.
        how = "inline" if inline else "attachment"
        return self._client.generate_presigned_url(
            "get_object",
            Params={
                "Bucket": self._bucket,
                "Key": key,
                "ResponseContentDisposition": f'{how}; filename="{sanitise_filename(filename)}"',
            },
            ExpiresIn=expires_in,
        )

    def delete(self, key: str) -> None:
        self._client.delete_object(Bucket=self._bucket, Key=key)


class LocalStorage:
    """Filesystem backend for dev and tests.

    Issues the same short-lived signed URLs as S3 — pointing at an app
    route that verifies the signature — so no code path differs between
    environments except where the bytes sit.
    """

    def __init__(self, root: str):
        self._root = Path(root)
        self._root.mkdir(parents=True, exist_ok=True)

    def _path(self, key: str) -> Path:
        # Keys we build are safe, but a stored key must never escape root.
        p = (self._root / key).resolve()
        if not p.is_relative_to(self._root.resolve()):
            raise ValueError("storage key escapes root")
        return p

    def put(self, key: str, fileobj: BinaryIO, content_type: str) -> None:
        path = self._path(key)
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("wb") as fh:
            shutil.copyfileobj(fileobj, fh)

    def open(self, key: str) -> BinaryIO:
        return self._path(key).open("rb")

    def presigned_url(
        self, key: str, *, filename: str, expires_in: int = 300, inline: bool = False
    ) -> str:
        token = jwt.encode(
            {
                "key": key,
                "filename": filename,
                "inline": inline,
                "exp": datetime.now(UTC) + timedelta(seconds=expires_in),
            },
            settings.jwt_secret,
            algorithm=settings.jwt_algorithm,
        )
        return f"{LOCAL_CONTENT_PATH}/{token}"

    def delete(self, key: str) -> None:
        self._path(key).unlink(missing_ok=True)


def verify_local_token(token: str) -> tuple[str, str, bool]:
    """Return (key, filename, inline) from a LocalStorage URL token.

    The disposition is inside the signed token rather than a query
    parameter, so a recipient cannot flip a download into an inline render
    by editing the URL.
    """
    payload = jwt.decode(token, settings.jwt_secret, algorithms=[settings.jwt_algorithm])
    return payload["key"], payload["filename"], bool(payload.get("inline"))


def get_storage() -> Storage:
    if settings.s3_bucket:
        return S3Storage(settings.s3_bucket, settings.aws_region)
    return LocalStorage(settings.local_storage_root)
