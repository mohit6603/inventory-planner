"""Surviving a restart. Azure itself is replaced by a dictionary; everything else is the real code."""

import pytest
from azure.core.exceptions import HttpResponseError, ResourceNotFoundError, ServiceRequestError
from azure.identity import DefaultAzureCredential
from conftest import query

from app import approvals, checks, config, db, snapshots


def test_the_real_storage_client_is_set_up_correctly(monkeypatch):
    """The other tests replace the client, so check the real one too. Creating it does not use the network."""
    monkeypatch.setattr(config, "STORAGE_ACCOUNT_URL", "https://account.blob.core.windows.net/")
    snapshots._blob.cache_clear()
    blob = snapshots._blob()
    snapshots._blob.cache_clear()
    assert blob.url == "https://account.blob.core.windows.net/planner/inventory.db"
    assert blob.snapshot is None
    assert isinstance(blob.credential, DefaultAzureCredential)


@pytest.fixture
def cloud(monkeypatch):
    saved = {}

    class Blob:
        def upload_blob(self, file, overwrite):
            if saved.get("broken"):
                raise OSError("storage is down")
            saved["db"] = file.read()

        def download_blob(self):
            saved["tries"] = saved.get("tries", 0) + 1
            if saved.get("broken"):
                raise saved["broken"]
            if "db" not in saved:
                raise ResourceNotFoundError("nothing here yet")
            return type("Download", (), {"readall": lambda _: saved["db"]})()

    monkeypatch.setattr(config, "STORAGE_ACCOUNT_URL", "https://example.invalid")
    monkeypatch.setattr(snapshots, "_blob", Blob)
    return saved


def approve_first_order():
    order = query("SELECT * FROM purchase_orders WHERE status = 'pending' ORDER BY id LIMIT 1")[0]
    with db.writing() as conn:
        approvals.decide_order(conn, order["id"], True)
    return order["id"]


def test_an_approval_survives_losing_the_disk(store, cloud):
    checks.check()
    order_id = approve_first_order()
    config.DB_PATH.unlink()  # what happens when the container is replaced
    assert snapshots.restore()
    assert query("SELECT status FROM purchase_orders WHERE id = ?", order_id)[0]["status"] == "approved"


def test_the_first_start_has_nothing_to_restore(store, cloud):
    cloud.pop("db", None)
    assert snapshots.restore() is False


def test_an_outage_at_start_up_never_replaces_the_saved_store(store, cloud):
    cloud["broken"] = ServiceRequestError("storage is down")
    with pytest.raises(ServiceRequestError):
        snapshots.restore(attempts=2, pause=0)
    assert cloud["tries"] == 2


def test_a_mistake_of_ours_is_reported_at_once_instead_of_retried(store, cloud):
    cloud["broken"] = HttpResponseError("bad request")
    cloud["broken"].status_code = 400
    with pytest.raises(HttpResponseError):
        snapshots.restore(attempts=5, pause=0)
    assert cloud["tries"] == 1


def test_a_copy_from_an_older_version_is_not_used(store, cloud, monkeypatch):
    assert db.is_ready()
    monkeypatch.setattr(db, "SCHEMA_VERSION", db.SCHEMA_VERSION + 1)
    assert not db.is_ready()


def test_a_storage_outage_does_not_lose_the_click(store, cloud):
    checks.check()
    cloud["broken"] = ServiceRequestError("storage is down")
    order_id = approve_first_order()
    assert query("SELECT status FROM purchase_orders WHERE id = ?", order_id)[0]["status"] == "approved"


def test_a_laptop_needs_no_cloud(store, monkeypatch):
    monkeypatch.setattr(snapshots, "_blob", lambda: pytest.fail("should not touch the cloud"))
    checks.check()
    assert snapshots.restore() is False
