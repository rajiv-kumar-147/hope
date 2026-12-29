"""Storage with graceful fallback.

Primary: Cloudflare R2 (S3-compatible, free 10GB, zero egress fees).
Fallback: local disk served by the API at /media/... (dev + emergency prod).
"""

import shutil
import uuid
from pathlib import Path

import anyio


def _safe_name(name: str) -> str:
    keep = "".join(c if (c.isalnum() or c in "._-") else "_" for c in name)
    return f"{uuid.uuid4().hex[:8]}_{keep[-80:]}" or f"{uuid.uuid4().hex}.bin"


class Storage:
    def __init__(
        self,
        endpoint: str = "",
        access_key: str = "",
        secret_key: str = "",
        bucket: str = "hope",
        public_base: str = "",
        local_dir: str = "./data/media",
    ) -> None:
        self._endpoint = endpoint
        self._access = access_key
        self._secret = secret_key
        self._bucket = bucket
        self._public = public_base.rstrip("/")
        self._local = Path(local_dir)

    @property
    def backend(self) -> str:
        if self._endpoint and self._access and self._secret and self._public:
            return "r2"
        return "local"

    def _client(self):
        import boto3

        return boto3.client(
            "s3",
            endpoint_url=self._endpoint,
            aws_access_key_id=self._access,
            aws_secret_access_key=self._secret,
        )

    async def put_bytes(self, name: str, data: bytes, content_type: str = "application/octet-stream") -> str:
        key = _safe_name(name)
        MAX_S3_BYTES = 48 * 1024 * 1024  # 48MB safety limit for free-tier S3 (Supabase 50MB limit)
        if self.backend == "r2" and len(data) <= MAX_S3_BYTES:
            try:
                client = self._client()
                await anyio.to_thread.run_sync(
                    lambda: client.put_object(Bucket=self._bucket, Key=key, Body=data, ContentType=content_type)
                )
                return f"{self._public}/{key}"
            except Exception:
                pass  # Fall back to local storage
        self._local.mkdir(parents=True, exist_ok=True)
        await anyio.Path(self._local / key).write_bytes(data)
        return f"/media/{key}"

    async def put_file(self, name: str, path: str, content_type: str = "application/octet-stream") -> str:
        """Stream a file from disk. If >48MB (exceeds free S3 single-file limit) or upload fails, store locally."""
        key = _safe_name(name)
        size = Path(path).stat().st_size if Path(path).is_file() else 0
        MAX_S3_BYTES = 48 * 1024 * 1024  # 48MB safety cap for free-tier S3 buckets
        if self.backend == "r2" and size <= MAX_S3_BYTES:
            try:
                client = self._client()
                await anyio.to_thread.run_sync(
                    lambda: client.upload_file(path, self._bucket, key, ExtraArgs={"ContentType": content_type})
                )
                return f"{self._public}/{key}"
            except Exception:
                pass  # Fall back to local disk if S3 rejects, bucket is full, or file is too large
        self._local.mkdir(parents=True, exist_ok=True)
        dest = self._local / key
        await anyio.to_thread.run_sync(lambda: shutil.copyfile(str(path), str(dest)))
        return f"/media/{key}"

    def local_path(self, url: str) -> Path | None:
        """Resolve a /media/<name> URL to a file inside the local store.

        Returns ``None`` for remote URLs and for any path that tries to escape
        the media directory. This is the only place retention code resolves a
        stored URL, so traversal protection lives in one spot.
        """
        url = str(url or "").strip()
        if not url.startswith("/media/"):
            return None
        relative = url[len("/media/"):].replace("\\", "/")
        if not relative or relative.startswith("/") or ".." in relative.split("/"):
            return None
        base = self._local.resolve()
        candidate = (base / relative).resolve()
        if candidate != base and base not in candidate.parents:
            return None
        return candidate

    def owns_url(self, url: str) -> bool:
        """True only for objects this Storage instance is allowed to delete."""
        url = str(url or "").strip()
        if not url:
            return False
        if self.local_path(url) is not None:
            return True
        return bool(self.backend == "r2" and self._public
                    and url.startswith(self._public + "/"))

    def owned_prefixes(self) -> list[str]:
        """URL prefixes this backend may own; used to skip foreign sources."""
        prefixes = ["/media/"]
        if self.backend == "r2" and self._public:
            prefixes.append(self._public + "/")
        return prefixes

    async def size_of(self, url: str) -> int:
        """Bytes for one owned object (local stat or R2 HEAD)."""
        path = self.local_path(url)
        if path is not None:
            try:
                return path.stat().st_size if path.is_file() else 0
            except OSError:
                return 0
        url = str(url or "").strip()
        if self.backend == "r2" and self._public and url.startswith(
                self._public + "/"):
            key = url[len(self._public) + 1:]
            try:
                client = self._client()
                head = await anyio.to_thread.run_sync(
                    lambda: client.head_object(Bucket=self._bucket, Key=key))
                return int(head.get("ContentLength") or 0)
            except Exception:
                return 0
        return 0

    async def delete_url(self, url: str) -> bool:
        """Delete a stored object by its public URL. Returns True if removed.

        Remote third-party URLs are never deleted (Hope does not own them).
        Local files are removed only inside the configured media directory.
        """
        url = str(url or "").strip()
        if not url:
            return False
        if url.startswith("/media/"):
            candidate = self.local_path(url)
            if candidate is None or not candidate.is_file():
                return False
            try:
                await anyio.to_thread.run_sync(candidate.unlink)
                return True
            except OSError:
                return False
        if self.backend == "r2" and self._public and url.startswith(
                self._public + "/"):
            key = url[len(self._public) + 1:]
            try:
                client = self._client()
                await anyio.to_thread.run_sync(
                    lambda: client.delete_object(Bucket=self._bucket, Key=key))
                return True
            except Exception:
                return False
        return False

    def usage(self) -> dict:
        """Bytes and file count for the local media store."""
        total = 0
        files = 0
        try:
            for item in self._local.rglob("*"):
                if item.is_file():
                    total += item.stat().st_size
                    files += 1
        except OSError:
            pass
        disk = {}
        try:
            stats = shutil.disk_usage(str(self._local))
            disk = {"total": stats.total, "used": stats.used,
                    "free": stats.free}
        except OSError:
            pass
        return {"backend": self.backend, "files": files, "bytes": total,
                "disk": disk, "local_dir": str(self._local)}

    @property
    def local_dir(self) -> Path:
        return self._local


def build_storage() -> Storage:
    from app.core.config import get_settings

    s = get_settings()
    backend = (s.STORAGE_BACKEND or "auto").lower()
    if backend == "local":
        return Storage(local_dir=s.LOCAL_STORAGE_DIR)
    return Storage(
        endpoint=s.R2_ENDPOINT,
        access_key=s.R2_ACCESS_KEY,
        secret_key=s.R2_SECRET_KEY,
        bucket=s.R2_BUCKET,
        public_base=s.R2_PUBLIC_BASE_URL,
        local_dir=s.LOCAL_STORAGE_DIR,
    )
