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

    @property
    def local_dir(self) -> Path:
        return self._local


def build_storage() -> Storage:
    from app.core.config import get_settings

    s = get_settings()
    return Storage(
        endpoint=s.R2_ENDPOINT,
        access_key=s.R2_ACCESS_KEY,
        secret_key=s.R2_SECRET_KEY,
        bucket=s.R2_BUCKET,
        public_base=s.R2_PUBLIC_BASE_URL,
        local_dir=s.LOCAL_STORAGE_DIR,
    )
