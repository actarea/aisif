from aisif_sdk import RunnerOutbox


class _FakeClient:
    """Stand-in for RunnerClient that records post() calls and can be told
    to fail in different ways to exercise RunnerOutbox's retry/reject logic.
    """

    def __init__(self):
        self.calls = []
        self.outbox = None
        self.fail_status = None  # e.g. 409 to simulate a permanent rejection
        self.fail_transiently = False

    def post(self, path, body):
        self.calls.append((path, body))
        if self.fail_transiently:
            raise ConnectionError("simulated network blip")
        if self.fail_status is not None:
            from aisif_sdk import AisifAPIError

            raise AisifAPIError("POST", path, self.fail_status, "simulated error")
        return {"ok": True}


def _job(job_id="job1", attempt_id="att1"):
    return {"id": job_id, "attemptId": attempt_id}


def test_enqueue_then_flush_delivers_pending_call(tmp_path):
    outbox = RunnerOutbox(tmp_path)
    client = _FakeClient()

    outbox.enqueue(worker_id="w1", kind="complete", job=_job(), path="/aisif/v1/jobs/job1/complete", body={"x": 1})
    assert outbox.has_pending_for_worker("w1")

    delivered = outbox.flush(client, worker_id="w1")

    assert delivered is True
    assert len(client.calls) == 1
    assert not outbox.has_pending_for_worker("w1")


def test_flush_keeps_pending_on_transient_failure(tmp_path):
    outbox = RunnerOutbox(tmp_path)
    client = _FakeClient()
    client.fail_transiently = True

    outbox.enqueue(worker_id="w1", kind="complete", job=_job(), path="/aisif/v1/jobs/job1/complete", body={"x": 1})
    delivered = outbox.flush(client, worker_id="w1")

    assert delivered is False
    assert outbox.has_pending_for_worker("w1")  # still pending, will retry later


def test_flush_moves_permanent_conflict_to_rejected(tmp_path):
    outbox = RunnerOutbox(tmp_path)
    client = _FakeClient()
    client.fail_status = 409

    outbox.enqueue(worker_id="w1", kind="complete", job=_job(), path="/aisif/v1/jobs/job1/complete", body={"x": 1})
    outbox.flush(client, worker_id="w1")

    assert not outbox.has_pending_for_worker("w1")
    assert list(outbox.rejected_dir.glob("*.json"))


def test_has_pending_attempt_matches_by_attempt_id(tmp_path):
    outbox = RunnerOutbox(tmp_path)
    outbox.enqueue(
        worker_id="w1", kind="complete", job=_job(attempt_id="att-42"),
        path="/aisif/v1/jobs/job1/complete", body={"attemptId": "att-42"},
    )

    assert outbox.has_pending_attempt(worker_id="w1", attempt_id="att-42")
    assert not outbox.has_pending_attempt(worker_id="w1", attempt_id="other")


def test_flush_is_scoped_to_worker_id(tmp_path):
    outbox = RunnerOutbox(tmp_path)
    client = _FakeClient()

    outbox.enqueue(worker_id="w1", kind="complete", job=_job(), path="/p", body={})
    outbox.enqueue(worker_id="w2", kind="complete", job=_job(), path="/p", body={})

    outbox.flush(client, worker_id="w1")

    assert len(client.calls) == 1
    assert not outbox.has_pending_for_worker("w1")
    assert outbox.has_pending_for_worker("w2")
