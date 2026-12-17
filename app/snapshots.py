"""Keeps the database when the container restarts.

The app runs on SQLite on the container's own disk, which is fast but wiped on every restart. So after each
change a copy goes to Azure Blob Storage, and at start-up the latest copy comes back. This suits one running
copy of the app; to run several, move to a shared database such as PostgreSQL.

Without STORAGE_ACCOUNT_URL (on a laptop, for example) this module does nothing: the local disk is enough.
"""

import logging
import sqlite3
import tempfile
import time
from functools import cache
from pathlib import Path

from . import config

log = logging.getLogger("planner.snapshots")
BLOB_NAME = "inventory.db"


@cache
def _blob():
    from azure.identity import DefaultAzureCredential  # imported here so a laptop run starts faster
    from azure.storage.blob import BlobClient

    # In Azure this signs in as the app's managed identity, so there is no storage key to leak.
    # Short limits, because a person is waiting for their click to go through.
    return BlobClient(
        account_url=config.STORAGE_ACCOUNT_URL,
        container_name=config.STORAGE_CONTAINER,
        blob_name=BLOB_NAME,
        credential=DefaultAzureCredential(),
        retry_total=2,
        retry_backoff_factor=0.5,
        connection_timeout=5,
        read_timeout=15,
    )


def restore(attempts: int = 6, pause: float = 10) -> bool:
    """Fetch the last saved copy. Returns False only when there really is none.

    Any other problem is raised after a few tries. Carrying on without the copy would start a fresh store, and
    its first save would overwrite everything people had approved.
    """
    if not config.STORAGE_ACCOUNT_URL:
        return False
    from azure.core.exceptions import AzureError, ResourceNotFoundError

    for attempt in range(1, attempts + 1):
        try:
            data = _blob().download_blob().readall()
            break
        except ResourceNotFoundError:
            log.info("No saved copy yet, starting fresh")
            return False
        except AzureError as error:
            # Right after the first deployment, permissions can take a few minutes to reach the storage account.
            # That shows up as 403. No status at all means no connection. Anything else will not fix itself.
            status = getattr(error, "status_code", None)
            if attempt == attempts or status not in (None, 403, 500, 503):
                raise
            log.warning("Storage is not ready yet (%s), trying again", status or type(error).__name__)
            time.sleep(pause)
    config.DB_PATH.write_bytes(data)
    log.info("Restored the saved copy (%d KB)", len(data) // 1024)
    return True


def save(conn: sqlite3.Connection) -> None:
    """Upload a consistent copy of the database."""
    if not config.STORAGE_ACCOUNT_URL:
        return
    with tempfile.TemporaryDirectory() as folder:
        path = Path(folder) / BLOB_NAME
        copy = sqlite3.connect(path)
        conn.backup(copy)
        copy.close()
        try:
            with path.open("rb") as file:
                _blob().upload_blob(file, overwrite=True)
        except Exception:
            # The change itself is already committed. Losing the copy must not fail the person's click.
            log.exception("Could not save a copy to blob storage")
