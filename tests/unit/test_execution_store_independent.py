"""Independent SQLite counterexamples for execution ownership and capacity fencing.

These cases use canonical queue initialization and public execution APIs. Resize
helpers preserve the same operation sequence on the recorded pre-CAS API so its
failure is an actual stale acknowledgment, rather than an unexpected keyword.
"""

import inspect
from types import SimpleNamespace
from uuid import uuid4

import pytest

from jobagent.config import get_settings
from jobagent.execution import store
from jobagent.tools import company_queue, queue_ingest


@pytest.fixture
def isolated_queue(tmp_path, monkeypatch):
    """Initialize canonical identities through the real queue, away from user data."""
    for name in ("data", "state", "outputs"):
        path = tmp_path / name
        path.mkdir()
        monkeypatch.setenv(name.upper() + "_DIR", str(path))
    get_settings.cache_clear()
    connection = queue_ingest.connect(SimpleNamespace(state_dir=tmp_path / "state"))
    queue_ingest.add(connection, ["Independent Review Employer"])
    company_id = connection.execute("SELECT id FROM companies WHERE company='Independent Review Employer'").fetchone()[0]
    jobs = []
    with connection:
        for number in (1, 2):
            jobs.append(connection.execute(
                "INSERT INTO jobs(url,company,company_id,title,status) VALUES (?,?,?,?,'queued')",
                (f"https://careers.example.test/independent/{number}", "Independent Review Employer", company_id,
                 f"Software Engineer {number}"),
            ).lastrowid)
    store.ensure_schema(connection)
    run = store.create_execution(connection, str(uuid4()), {
        "mode": "multi-container", "replicas": 2, "scope": {"job_ids": jobs}, "through": "apply", "limit": 2,
    })
    try:
        yield SimpleNamespace(conn=connection, run=run, jobs=jobs, company_id=company_id)
    finally:
        connection.close()
        get_settings.cache_clear()


def pending_opening(world, job_id=None):
    """Add one full-pipeline task without claiming it."""
    return store.add_task(world.conn, world.run["id"], "full", job_id=job_id or world.jobs[0])


@pytest.mark.parametrize("mutation", ["legacy_claim", "cancel", "filled", "closed"])
def test_claim_rechecks_canonical_opening_changed_after_task_creation(isolated_queue, mutation):
    world = isolated_queue
    task = pending_opening(world)
    with world.conn:
        if mutation == "legacy_claim":
            world.conn.execute("UPDATE jobs SET claimed_by='independent-legacy-owner' WHERE id=?", (world.jobs[0],))
        elif mutation == "cancel":
            world.conn.execute("UPDATE jobs SET company_cancel_requested=1 WHERE id=?", (world.jobs[0],))
        else:
            world.conn.execute("UPDATE jobs SET status=? WHERE id=?", (mutation, world.jobs[0]))
    attempt = store.claim_task(world.conn, world.run["id"], "independent-worker")
    assert attempt is None, "Canonical protection must be rechecked atomically at claim"
    assert store.get_task(world.conn, task["id"])["state"] == "pending"
    assert world.conn.execute("SELECT COUNT(*) FROM execution_attempts").fetchone()[0] == 0


@pytest.mark.parametrize("application_state", [
    "filled", "approved", "submission_in_progress", "submission_unknown", "submitted", "confirmed",
])
def test_claim_cannot_reapply_after_a_protected_application_appears(isolated_queue, application_state):
    world = isolated_queue
    pending_opening(world)
    with world.conn:
        world.conn.execute("INSERT INTO applications(job_id,job_dir,company,url,state) SELECT id,?,company,url,? FROM jobs WHERE id=?",
            ("outputs/independent-review/protected", application_state, world.jobs[0]))
    assert store.claim_task(world.conn, world.run["id"], "independent-worker") is None, (
        "A previously queued execution task must not bypass protected application history"
    )
    assert world.conn.execute("SELECT state FROM applications").fetchone()[0] == application_state


@pytest.mark.parametrize("change", ["pause", "cancel", "company_remove", "group_stop"])
@pytest.mark.parametrize("dispatch", ["start", "application_entry"])
def test_unlaunched_claim_cannot_dispatch_after_stop_policy_changes(isolated_queue, change, dispatch):
    world = isolated_queue
    group = store.reserve_group(world.conn, world.run["id"], "independent-slot", 4096)
    store.confirm_group_running(world.conn, group["id"], group["generation"], "runtime:independent-group")
    pending_opening(world)
    attempt = store.claim_task(world.conn, world.run["id"], "independent-worker", group_id=group["id"])
    assert attempt is not None and attempt["runtime_identity"] is None
    if change in {"pause", "cancel"}:
        store.command_execution(world.conn, world.run["id"], str(uuid4()), world.run["revision"], change)
    elif change == "company_remove":
        with world.conn:
            company_queue.remove(world.conn, [world.company_id])
    else:
        store.request_group_stop(world.conn, group["id"], group["generation"])
    with pytest.raises(store.Conflict):
        if dispatch == "start":
            store.start_attempt(world.conn, attempt["id"], attempt["token"], "runtime:independent-child")
        else:
            store.mark_application_entered(world.conn, attempt["id"], attempt["token"])
    after = store.get_attempt(world.conn, attempt["id"])
    assert after["runtime_identity"] is None and after["entered_application"] == 0


def test_running_uncertain_remote_action_keeps_its_account_lock(isolated_queue):
    world = isolated_queue
    pending_opening(world, world.jobs[0])
    pending_opening(world, world.jobs[1])
    first = store.claim_task(world.conn, world.run["id"], "independent-worker-one")
    second = store.claim_task(world.conn, world.run["id"], "independent-worker-two")
    store.start_attempt(world.conn, first["id"], first["token"], "runtime:independent-live-child")
    resource = "account:independent-review.example"
    permit = store.acquire_resource(world.conn, first["id"], first["token"], resource)
    store.mark_application_entered(world.conn, first["id"], first["token"], uncertain=True)
    before = store.get_attempt(world.conn, first["id"])
    assert before["state"] == "running" and before["remote_uncertain"] == 1 and before["stopped_at"] is None
    with pytest.raises(store.Conflict):
        store.release_resource(world.conn, permit["id"], first["id"], first["token"])
    with pytest.raises(store.Conflict):
        store.acquire_resource(world.conn, second["id"], second["token"], resource)
    assert world.conn.execute("SELECT state FROM execution_permits WHERE id=?", (permit["id"],)).fetchone()[0] == "held"


def request_capacity(world, group, memory_mb):
    """Use resize CAS when available; reproduce the original sequence otherwise."""
    kwargs = {}
    if "expected_revision" in inspect.signature(store.reserve_group_capacity).parameters:
        kwargs = {"expected_revision": group["capacity_revision"], "operation_id": str(uuid4())}
    return store.reserve_group_capacity(world.conn, group["id"], group["generation"], memory_mb, **kwargs)


def acknowledge_capacity(world, operation, memory_mb):
    """Return an acknowledgment bound to this exact observed resize operation."""
    kwargs = {}
    if "capacity_revision" in inspect.signature(store.confirm_group_capacity).parameters:
        kwargs = {"capacity_revision": operation["capacity_revision"], "operation_id": operation["capacity_operation_id"]}
    return store.confirm_group_capacity(world.conn, operation["id"], operation["generation"], memory_mb,
                                       "runtime:independent-memory-group", **kwargs)


def test_old_shrink_ack_cannot_release_a_later_same_size_reservation(isolated_queue):
    world = isolated_queue
    group = store.reserve_group(world.conn, world.run["id"], "independent-memory-slot", 6144)
    group = store.confirm_group_running(world.conn, group["id"], group["generation"], "runtime:independent-memory-group")
    first_shrink = request_capacity(world, group, 4096)
    group = acknowledge_capacity(world, first_shrink, 4096)
    increase = request_capacity(world, group, 6144)
    group = acknowledge_capacity(world, increase, 6144)
    # The actual runtime is now confirmed at 6144. A new shrink is only an intent.
    latest_shrink = request_capacity(world, group, 4096)
    assert latest_shrink["reserved_mb"] == 6144 and latest_shrink["requested_mb"] == 4096
    with pytest.raises(store.Conflict):
        acknowledge_capacity(world, first_shrink, 4096)
    row = world.conn.execute("SELECT reserved_mb FROM execution_groups WHERE id=?", (group["id"],)).fetchone()
    assert row[0] == 6144, "A stale receipt must not free memory that the runtime still owns"
    assert acknowledge_capacity(world, latest_shrink, 4096)["reserved_mb"] == 4096


def test_one_group_cannot_have_two_unconfirmed_resize_operations(isolated_queue):
    world = isolated_queue
    group = store.reserve_group(world.conn, world.run["id"], "independent-memory-slot", 6144)
    group = store.confirm_group_running(world.conn, group["id"], group["generation"], "runtime:independent-memory-group")
    request_capacity(world, group, 4096)
    with pytest.raises(store.Conflict):
        request_capacity(world, group, 6144)
