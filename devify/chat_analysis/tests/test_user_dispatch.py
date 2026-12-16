"""Exercise user exclusion, bounded continuation and recovery on MariaDB."""

from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta
from threading import Barrier
from unittest.mock import patch

import pytest
from django.contrib.auth.models import User
from django.db import close_old_connections, connections
from django.utils import timezone

from chat_analysis import execution
from chat_analysis.execution import (
    AnalysisLeaseLost,
    claim_analysis_job,
    complete_analysis_job,
    execute_analysis_job,
)
from chat_analysis.models import (
    AnalysisExecutionSlot,
    AnalysisJob,
    AnalysisJobMessage,
    NoteEvidence,
)
from chat_analysis.schedule_window import BEIJING, HISTORY_LANE, RECENT_LANE
from chat_analysis.scheduled_dispatch import dispatch_due_analysis
from chat_analysis.services import create_analysis_job, retry_analysis_job
from chat_analysis.task_status import recover_expired_analysis_jobs
from chat_analysis.tasks import execute_analysis_job_task
from chat_analysis.tests.test_execution import (
    add_message,
    make_conversation,
    make_job,
    make_space,
)
from chat_analysis.tests.test_scheduled_dispatch import origin
from chat_analysis.user_dispatch import (
    claim_publication_slot,
    dispatch_lock,
    dispatch_pending_analysis,
    publication_slot_valid,
    release_publication_slot,
)
from chat_domain.models import Message, MessageOrigin, MessagePart
from chat_ingestion.models import UploadBatch
from spaces.models import SpaceMembership

pytestmark = pytest.mark.django_db(transaction=True)


def user_job(key, count=1):
    owner = User.objects.create_user(username=f"user-dispatch-{key}")
    space = make_space(owner, f"user-dispatch-{key}")
    conversation = make_conversation(space, f"user-dispatch-{key}")
    for seq in range(1, count + 1):
        add_message(conversation, seq)
    return make_job(space, owner, conversation, end_seq=count, key=key)


def test_user_exclusion_and_global_upper_bound(settings):
    settings.CHAT_ANALYSIS_MAX_CONCURRENT_USERS = 2
    first = user_job("first")
    conversation = make_conversation(first.space, "other-group")
    same_user = make_job(first.space, first.created_by, conversation)
    second = user_job("second")
    third = user_job("third")

    assert claim_analysis_job(first.pk, worker_id="one") is not None
    assert claim_analysis_job(same_user.pk, worker_id="two") is None
    assert claim_analysis_job(second.pk, worker_id="two") is not None
    assert claim_analysis_job(third.pk, worker_id="three") is None
    assert AnalysisExecutionSlot.objects.filter(job__isnull=False).count() == 2


def test_different_keys_keep_independent_tasks_and_stable_retries():
    job = user_job("independent")
    values = {
        "actor": job.created_by,
        "space": job.space,
        "conversation": job.conversation,
        "start_seq": job.start_seq,
        "end_seq": job.end_seq,
        "input_version": job.input_version,
    }
    second = create_analysis_job(request_key="another-key", **values)
    assert second.pk != job.pk
    assert AnalysisJob.objects.filter(space=job.space).count() == 2
    AnalysisJob.objects.filter(pk=job.pk).update(
        state=AnalysisJob.State.FAILED
    )
    assert (
        create_analysis_job(request_key="another-key", **values).pk
        == second.pk
    )
    assert (
        create_analysis_job(request_key=job.request_key, **values).pk == job.pk
    )


def test_yield_preserves_progress_and_gives_another_user_a_turn(
    settings,
    monkeypatch,
):
    settings.CHAT_ANALYSIS_LLM_ENABLED = False
    settings.CHAT_ANALYSIS_MAX_CONCURRENT_USERS = 1
    settings.CHAT_ANALYSIS_BATCH_MESSAGES = 2
    monkeypatch.setattr(execution, "ANALYSIS_CHUNK_SIZE", 1)
    backlog = user_job("backlog", count=5)
    other = user_job("waiting")
    with patch("chat_analysis.tasks.execute_analysis_job_task.delay") as send:
        execute_analysis_job_task.run(backlog.pk, worker_id="first-turn")
        backlog.refresh_from_db()
        assert backlog.state == AnalysisJob.State.QUEUED
        assert backlog.checkpoint["last_ingest_seq"] == 2
        assert backlog.attempts == 0
        send.assert_called_once_with(other.pk)
        execute_analysis_job_task.run(other.pk, worker_id="other-user")
        send.assert_called_once_with(other.pk)
        assert execute_analysis_job_task.run(backlog.pk)["claimed"] is False
        with patch(
            "django.utils.timezone.now",
            return_value=datetime.fromisoformat(
                backlog.checkpoint["resume_after"],
            ),
        ):
            execute_analysis_job_task.run(backlog.pk, worker_id="second-turn")
        backlog.refresh_from_db()
        assert backlog.checkpoint["last_ingest_seq"] == 4
        assert backlog.attempts == 0
        with patch(
            "django.utils.timezone.now",
            return_value=datetime.fromisoformat(
                backlog.checkpoint["resume_after"],
            ),
        ):
            execute_analysis_job_task.run(backlog.pk, worker_id="last-turn")
    backlog.refresh_from_db()
    assert backlog.state == AnalysisJob.State.READY
    assert backlog.attempts == 1
    assert backlog.checkpoint["messages_processed"] == 5
    assert NoteEvidence.objects.filter(note__analysis_job=backlog).count() == 5


def test_time_budget_yields_at_a_committed_chunk(settings, monkeypatch):
    settings.CHAT_ANALYSIS_LLM_ENABLED = False
    settings.CHAT_ANALYSIS_BATCH_SECONDS = 1
    monkeypatch.setattr(execution, "ANALYSIS_CHUNK_SIZE", 1)
    job = user_job("timed", count=3)
    with patch.object(execution, "monotonic", side_effect=[0, 2]):
        result = execute_analysis_job(job.pk, worker_id="timed")
    assert result.job.state == AnalysisJob.State.QUEUED
    assert result.job.checkpoint["last_ingest_seq"] == 1
    assert result.job.attempts == 0
    assert NoteEvidence.objects.filter(note__analysis_job=job).count() == 1


def test_manual_requests_keep_independent_input_windows(settings):
    settings.CHAT_ANALYSIS_LLM_ENABLED = False
    first = user_job("overlap", count=6)
    first.end_seq = 4
    first.save(update_fields=("end_seq",))
    second = create_analysis_job(
        actor=first.created_by,
        space=first.space,
        conversation=first.conversation,
        request_key="overlap-tail",
        start_seq=2,
        end_seq=6,
        input_version=first.input_version,
    )
    execute_analysis_job(first.pk, worker_id="overlap-first")
    result = execute_analysis_job(second.pk, worker_id="overlap-second")
    assert result.job.state == AnalysisJob.State.READY
    assert result.job.checkpoint["messages_processed"] == 4
    assert NoteEvidence.objects.filter(note__space=first.space).count() == 8
    assert (
        Message.objects.filter(
            conversation=first.conversation,
            scheduled_analysis__isnull=False,
        ).count()
        == 0
    )


def test_duplicate_ticks_and_broker_failure_keep_one_delivery():
    job = user_job("broker")
    with patch(
        "chat_analysis.tasks.execute_analysis_job_task.delay",
        side_effect=RuntimeError("broker unavailable"),
    ):
        assert dispatch_pending_analysis() == 1
    assert AnalysisExecutionSlot.objects.get(job=job).dispatched_at is None
    with patch("chat_analysis.tasks.execute_analysis_job_task.delay") as send:
        assert dispatch_pending_analysis() == 1
        assert dispatch_pending_analysis() == 0
        send.assert_called_once_with(job.pk)


def test_large_backlog_resumes_without_duplicate_assignments(
    settings,
    monkeypatch,
):
    settings.CHAT_ANALYSIS_LLM_ENABLED = True
    settings.CHAT_ANALYSIS_AUTO_CREATE_EVENTS = False
    monkeypatch.setattr(
        execution, "_messages_for_model", lambda job, rows: rows
    )
    monkeypatch.setattr(
        execution, "_prepare_chunk", lambda *_, **_kwargs: ({}, [])
    )
    settings.CHAT_ANALYSIS_BATCH_MESSAGES = 250
    job = user_job("large")
    rows = Message.objects.bulk_create(
        [
            Message(
                conversation=job.conversation,
                message_key=f"large-{seq}",
                ingest_seq=seq,
                occurred_at=timezone.now(),
                sender_name="Alice",
            )
            for seq in range(2, 1202)
        ]
    )
    MessagePart.objects.bulk_create(
        [
            MessagePart(
                message=row,
                part_key="text",
                ordinal=0,
                kind=MessagePart.Kind.TEXT,
                text=f"Message {row.ingest_seq}",
            )
            for row in rows
        ]
    )
    job.end_seq = 1201
    job.specification["scheduled_message_scope"] = True
    job.save(update_fields=("end_seq", "specification"))
    AnalysisJobMessage.objects.bulk_create(
        [
            AnalysisJobMessage(job=job, message=message)
            for message in Message.objects.filter(
                conversation=job.conversation
            )
        ]
    )
    for turn in range(5):
        job.refresh_from_db()
        now = (
            datetime.fromisoformat(job.checkpoint["resume_after"])
            if turn
            else timezone.now()
        )
        with patch("django.utils.timezone.now", return_value=now):
            result = execute_analysis_job(job.pk, worker_id=f"large-{turn}")
        if turn < 4:
            assert result.job.state == AnalysisJob.State.QUEUED
            assert result.job.attempts == 0
    assert result.job.state == AnalysisJob.State.READY
    assert result.job.checkpoint["messages_processed"] == 1201
    assert NoteEvidence.objects.filter(note__analysis_job=job).count() == 1201
    assert (
        job.scheduled_messages.filter(completed_at__isnull=False).count()
        == 1201
    )


def test_manual_retry_waits_behind_the_same_user(settings):
    settings.CHAT_ANALYSIS_LLM_ENABLED = False
    job = user_job("retry-gate")
    AnalysisJob.objects.filter(pk=job.pk).update(
        state=AnalysisJob.State.FAILED
    )
    conversation = make_conversation(job.space, "retry-other-group")
    other = make_job(
        job.space, job.created_by, conversation, key="retry-other"
    )
    claimed = claim_analysis_job(other.pk, worker_id="other-group")
    retry_analysis_job(actor=job.created_by, job=job)
    with patch("chat_analysis.tasks.execute_analysis_job_task.delay") as send:
        assert dispatch_pending_analysis() == 0
        complete_analysis_job(
            claimed,
            worker_id=claimed.lease_owner,
            fencing_token=claimed.fencing_token,
        )
        assert dispatch_pending_analysis() == 1
        send.assert_called_once_with(job.pk)


def test_expired_user_execution_releases_capacity_and_fences_old_writes():
    job = user_job("expired")
    other_group = make_conversation(job.space, "expiry-other-group")
    pending = make_job(job.space, job.created_by, other_group, key="pending")
    old = claim_analysis_job(job.pk, worker_id="lost")
    AnalysisJob.objects.filter(pk=job.pk).update(
        lease_until=timezone.now() - timedelta(seconds=1),
    )
    with pytest.raises(AnalysisLeaseLost):
        execution.renew_analysis_lease(
            old,
            worker_id="lost",
            fencing_token=old.fencing_token,
        )
    recover_expired_analysis_jobs()
    assert claim_analysis_job(pending.pk, worker_id="replacement") is not None
    with pytest.raises(AnalysisLeaseLost):
        complete_analysis_job(
            old,
            worker_id="lost",
            fencing_token=old.fencing_token,
            checkpoint={"last_ingest_seq": 999},
        )
    job.refresh_from_db()
    assert job.checkpoint == {}


def test_event_publication_uses_capacity_and_fences_expired_owners():
    job = user_job("publication")
    execute_analysis_job(
        job.pk, worker_id="extract", handler=lambda *a, **k: {}
    )
    old = claim_publication_slot(job.pk)
    assert old is not None
    other = user_job("publication-other")
    assert claim_analysis_job(other.pk, worker_id="other") is None
    assert claim_publication_slot(job.pk) is None
    AnalysisExecutionSlot.objects.filter(job=job).update(
        dispatched_at=timezone.now() - timedelta(seconds=301),
    )
    replacement = claim_publication_slot(job.pk)
    assert replacement is not None
    assert not publication_slot_valid(old)
    release_publication_slot(old)
    assert publication_slot_valid(replacement)
    release_publication_slot(replacement)
    assert claim_analysis_job(other.pk, worker_id="other") is not None


def test_reduction_yield_resumes_saved_progress_without_failure_attempts(
    settings,
    monkeypatch,
):
    settings.CHAT_ANALYSIS_LLM_ENABLED = True
    settings.CHAT_ANALYSIS_AUTO_CREATE_EVENTS = True
    job = user_job("reduce-yield", count=2)
    job.specification["scheduled_message_scope"] = True
    job.save(update_fields=("specification",))
    AnalysisJobMessage.objects.bulk_create(
        [
            AnalysisJobMessage(job=job, message=message)
            for message in Message.objects.filter(
                conversation=job.conversation
            )
        ]
    )
    monkeypatch.setattr(
        execution, "_messages_for_model", lambda job, rows: rows
    )
    mapped = []

    def extract(job, rows, **_kwargs):
        mapped.append([row.ingest_seq for row in rows])
        return {}, [
            {
                "title": "Case PR-55",
                "summary": "Alice reported the issue.",
                "source_seqs": [row.ingest_seq for row in rows],
            }
        ]

    def reduce(job, candidates, *, call_json, progress, save_progress):
        if progress is None:
            save_progress({"saved_batch": 1})
            raise execution.AnalysisBatchYield()
        assert progress == {"saved_batch": 1}
        return [candidates]

    monkeypatch.setattr(execution, "_prepare_chunk", extract)
    monkeypatch.setattr(execution, "prepare_event_reduction", reduce)
    first = execute_analysis_job(job.pk, worker_id="reduce-first")
    assert first.job.state == AnalysisJob.State.QUEUED
    assert first.job.attempts == 0
    assert first.job.checkpoint["last_ingest_seq"] == 2
    with patch(
        "django.utils.timezone.now",
        return_value=datetime.fromisoformat(
            first.job.checkpoint["resume_after"],
        ),
    ):
        second = execute_analysis_job(job.pk, worker_id="reduce-resume")
    assert second.job.state == AnalysisJob.State.READY
    assert second.job.attempts == 1
    assert "event_reduction" not in second.job.checkpoint
    assert mapped == [[1, 2]]
    assert NoteEvidence.objects.filter(note__space=job.space).count() == 2


@pytest.mark.parametrize(
    "same_user,limit,expected",
    [(True, 2, 1), (False, 2, 2), (False, 1, 1)],
)
def test_concurrent_claims_respect_user_and_global_limits(
    settings,
    same_user,
    limit,
    expected,
):
    settings.CHAT_ANALYSIS_MAX_CONCURRENT_USERS = limit
    first = user_job("race-first")
    if same_user:
        conversation = make_conversation(first.space, "race-second-group")
        second = make_job(first.space, first.created_by, conversation)
    else:
        second = user_job("race-second")
    with dispatch_lock():
        pass
    barrier = Barrier(2)

    def claim(job_id):
        close_old_connections()
        try:
            barrier.wait(timeout=10)
            job = claim_analysis_job(job_id, worker_id=f"race-{job_id}")
            return job.pk if job else None
        finally:
            connections.close_all()

    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(claim, (first.pk, second.pk)))
    assert sum(item is not None for item in results) == expected


def test_scheduler_bounds_users_and_keeps_one_job_per_user(settings):
    settings.CHAT_ANALYSIS_DISPATCH_LIMIT = 1
    job = user_job("scheduled-owner")
    owner, space = job.created_by, job.space
    job.delete()
    boundary = timezone.now() + timedelta(seconds=2)
    before = boundary - timedelta(seconds=1)
    for index in range(3):
        conversation = make_conversation(space, f"scheduled-group-{index}")
        message = add_message(conversation, 1)
        origin(message, owner, space, f"scheduled-origin-{index}", before)
    now = boundary
    boundary = boundary.astimezone(BEIJING).replace(second=0, microsecond=0)
    Message.objects.filter(conversation__space=space).update(
        created_at=boundary - timedelta(seconds=2),
    )
    MessageOrigin.objects.filter(message__conversation__space=space).update(
        created_at=boundary - timedelta(seconds=2),
    )
    UploadBatch.objects.filter(space=space).update(
        completed_at=boundary - timedelta(seconds=2),
    )
    schedule = boundary.strftime("%H:%M")
    with patch("chat_analysis.tasks.dispatch_analysis_job") as dispatch:
        assert dispatch_due_analysis(now, schedule)["jobs"] == 1
        assert dispatch_due_analysis(now, schedule)["jobs"] == 0
    assert AnalysisJob.objects.filter(created_by=owner).count() == 1
    dispatch.assert_called_once()


def test_revoked_space_does_not_starve_another_user(settings):
    settings.CHAT_ANALYSIS_DISPATCH_LIMIT = 1
    denied = user_job("revoked-space")
    allowed = user_job("allowed-space")
    boundary = (
        timezone.now()
        .astimezone(BEIJING)
        .replace(
            second=0,
            microsecond=0,
        )
    )
    before = boundary - timedelta(seconds=1)
    allowed_user_id = allowed.created_by_id
    for job in (denied, allowed):
        message = Message.objects.get(conversation=job.conversation)
        origin(
            message,
            job.created_by,
            job.space,
            f"rights-{job.pk}",
            before,
        )
        Message.objects.filter(pk=message.pk).update(created_at=before)
        MessageOrigin.objects.filter(message=message).update(created_at=before)
    SpaceMembership.objects.filter(space=denied.space).delete()
    denied.delete()
    allowed.delete()
    with patch("chat_analysis.tasks.dispatch_analysis_job"):
        result = dispatch_due_analysis(boundary, boundary.strftime("%H:%M"))
    assert result["jobs"] == 1
    assert AnalysisJob.objects.get().created_by_id == allowed_user_id


def test_queue_wait_includes_latest_input_and_running_batch_stays_frozen(
    settings,
    monkeypatch,
):
    settings.CHAT_ANALYSIS_LLM_ENABLED = True
    settings.CHAT_ANALYSIS_AUTO_CREATE_EVENTS = False
    settings.CHAT_ANALYSIS_BATCH_MESSAGES = 2
    monkeypatch.setattr(
        execution, "_messages_for_model", lambda job, rows: rows
    )
    job = user_job("round-owner")
    owner, space, conversation = job.created_by, job.space, job.conversation
    job.delete()
    boundary = (
        (timezone.now() - timedelta(hours=1))
        .astimezone(BEIJING)
        .replace(
            minute=0,
            second=0,
            microsecond=0,
        )
    )
    old = Message.objects.get(conversation=conversation)
    origin(old, owner, space, "round-old", boundary)
    Message.objects.filter(pk=old.pk).update(
        created_at=boundary,
        occurred_at=boundary - timedelta(days=2),
    )
    MessageOrigin.objects.filter(message=old).update(created_at=boundary)
    during_execution = []

    def model(_job, _messages, **_kwargs):
        if not during_execution:
            message = add_message(conversation, 3)
            origin(message, owner, space, "round-during", timezone.now())
            during_execution.append(message)
        return {}, []

    monkeypatch.setattr(execution, "_prepare_chunk", model)
    with patch("chat_analysis.tasks.execute_analysis_job_task.delay") as send:
        dispatch_due_analysis(boundary, boundary.strftime("%H:%M"))
        first_id = send.call_args.args[0]
        first = AnalysisJob.objects.get(pk=first_id)
        assert first.end_seq == 0
        assert first.specification["snapshot_pending"] is True
        assert first.specification["analysis_lane"] == HISTORY_LANE
        assert first.scheduled_messages.count() == 0

        # Recent input arrives while the historical wakeup is still queued.
        queued_upload = add_message(conversation, 2)
        origin(
            queued_upload, owner, space, "round-while-waiting", timezone.now()
        )
        execute_analysis_job_task.run(first_id, worker_id="round-first")
        first.refresh_from_db()
        assert first.end_seq == 2
        assert first.checkpoint["messages_processed"] == 1
        assert first.specification["snapshot_pending"] is False
        assert first.specification["analysis_lane"] == RECENT_LANE
        assert first.scheduled_messages.filter(
            message=queued_upload, completed_at__isnull=False,
        ).exists()
        historical = AnalysisJobMessage.objects.get(message=old)
        assert historical.completed_at is not None
        assert historical.job.specification["analysis_lane"] == HISTORY_LANE
        assert historical.job.specification["input_boundary"] == (
            first.specification["input_boundary"]
        )
        assert not hasattr(during_execution[0], "scheduled_analysis")

        # A batch completed during execution waits for the next hourly round.
        send.assert_called_once_with(first_id)
        next_hour = boundary + timedelta(hours=2)
        with patch("django.utils.timezone.now", return_value=next_hour):
            dispatch_due_analysis(next_hour, next_hour.strftime("%H:%M"))
            second_id = send.call_args.args[0]
            assert second_id != first_id
            execute_analysis_job_task.run(second_id, worker_id="round-second")
        second = AnalysisJob.objects.get(pk=second_id)
        assert second.state == AnalysisJob.State.READY
        assert second.end_seq == 3
        assert second.checkpoint["messages_processed"] == 1
    assert AnalysisJob.objects.filter(space=space).count() == 3
    assert NoteEvidence.objects.filter(note__space=space).count() == 3
