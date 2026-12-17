"""Write freeze during deploys.

The databases are SQLite files restored from the Litestream replica when an
instance starts. During a deploy, Cloud Run starts the new revision (which
restores) while the old one is still serving for up to a minute, so writes
the old instance accepts in that window never reach the new one. On 17 Dec
2026 three outcome corrections were lost this way (written 15:48:41-15:49:17
by revision 00083 after 00084 had restored at 15:48:47).

scripts/deploy.sh therefore creates a flag object in the backup bucket
before deploying and deletes it afterwards. While the flag exists, every
instance refuses requests that can change data (anything but GET, HEAD and
OPTIONS) with 503 and Retry-After, so the scheduled jobs fail and retry on
their next run instead of writing into an instance about to be discarded.

The flag is read through the GCS JSON API with the instance's metadata-server
token, cached for a few seconds. If the check itself fails (no metadata
server outside Cloud Run, GCS error), writes are allowed: the freeze must
never take the service down on its own.
"""

from __future__ import annotations

import logging
import os
import time
from typing import Optional

import requests

logger = logging.getLogger("nfcc.maintenance")

FLAG_BUCKET = os.getenv(
    "MAINTENANCE_FLAG_BUCKET", "nfcc-earth-engine-2026-sqlite-backup"
)
FLAG_OBJECT = "maintenance/write-freeze"
CACHE_SECONDS = 5.0
SAFE_METHODS = {"GET", "HEAD", "OPTIONS"}

_METADATA_TOKEN_URL = (
    "http://metadata.google.internal/computeMetadata/v1/"
    "instance/service-accounts/default/token"
)

_cache: dict = {"checked_at": 0.0, "frozen": False}
_token: dict = {"value": None, "expires_at": 0.0}


def _access_token() -> Optional[str]:
    now = time.time()
    if _token["value"] and now < _token["expires_at"] - 60:
        return _token["value"]
    resp = requests.get(
        _METADATA_TOKEN_URL, headers={"Metadata-Flavor": "Google"}, timeout=2
    )
    resp.raise_for_status()
    data = resp.json()
    _token["value"] = data["access_token"]
    _token["expires_at"] = now + float(data.get("expires_in", 300))
    return _token["value"]


def _flag_exists() -> bool:
    token = _access_token()
    resp = requests.get(
        f"https://storage.googleapis.com/storage/v1/b/{FLAG_BUCKET}/o/"
        + requests.utils.quote(FLAG_OBJECT, safe=""),
        headers={"Authorization": f"Bearer {token}"},
        timeout=3,
    )
    if resp.status_code == 404:
        return False
    resp.raise_for_status()
    return True


def writes_frozen() -> bool:
    """True while scripts/deploy.sh holds the write freeze."""
    if os.getenv("ENVIRONMENT") != "production":
        return False
    now = time.time()
    if now - _cache["checked_at"] < CACHE_SECONDS:
        return _cache["frozen"]
    try:
        frozen = _flag_exists()
    except Exception as e:  # never let the check itself block the service
        logger.warning(f"Write-freeze check failed, allowing writes: {e}")
        frozen = False
    _cache.update(checked_at=now, frozen=frozen)
    return frozen
