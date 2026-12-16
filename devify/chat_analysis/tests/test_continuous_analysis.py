from datetime import timedelta
from importlib import import_module
from unittest.mock import patch

import pytest
from django.contrib.auth.models import User
from django.urls import reverse
from django.utils import timezone
from django.utils.dateparse import parse_datetime
from django_celery_beat.models import CrontabSchedule, PeriodicTask

from chat_analysis.execution import execute_analysis_job
from chat_analysis.models import AnalysisExecutionSlot, AnalysisJob, Event
from chat_analysis.observability import job_timings
from chat_analysis.scheduled_dispatch import schedule_conversation
from chat_analysis.tasks import (
    execute_analysis_job_task,
    run_due_scheduled_analysis_task,
)
from chat_analysis.tests.test_execution import (
    add_message,
    make_conversation,
    make_space,
)
from chat_analysis.tests.test_scheduled_dispatch import origin
from chat_analysis.user_dispatch import next_analysis_hour
from chat_domain.models import Message, MessageOrigin, MessagePart
from chat_ingestion.models import UploadBatch, UploadItem

pytestmark = pytest.mark.django_db


@pytest.fixture
def scheduled(settings):
    settings.CHAT_ANALYSIS_MAX_CONCURRENT_USERS = 1
    settings.CHAT_ANALYSIS_LLM_ENABLED = True
    settings.CHAT_ANALYSIS_AUTO_CREATE_EVENTS = False
    PeriodicTask.objects.update_or_create(
        name="chat-analysis-run-due-scheduled-analysis",
        defaults={
            "task": "chat_analysis.tasks.run_due_scheduled_analysis_task",
            "crontab": CrontabSchedule.objects.create(minute="0"),
            "interval": None,
            "enabled": True,
        },
    )


def _run_at_next_hour():
    slot = timezone.now().replace(minute=0, second=0, microsecond=0)
    next_hour = slot + timedelta(hours=1)
    with patch("django.utils.timezone.now", return_value=next_hour):
        return run_due_scheduled_analysis_task.run()


def test_recent_input_takes_next_slot_without_reassigning_history(
    scheduled, django_capture_on_commit_callbacks,
):
    owner = User.objects.create_user(username="fast-next-slot")
    space = make_space(owner, "fast-next-slot")
    chat = make_conversation(space)
    old = add_message(
        chat, 1, occurred_at=timezone.now() - timedelta(days=7),
    )
    origin(old, owner, space, "historical", timezone.now())
    historical = schedule_conversation(chat.pk, timezone.now(), dispatch=False)
    historical.checkpoint = {
        "resume_after": (timezone.now() + timedelta(hours=2)).isoformat(),
    }
    historical.save(update_fields=("checkpoint",))
    fresh = add_message(chat, 2)
    origin(fresh, owner, space, "fresh", timezone.now())

    with (
        patch("chat_analysis.tasks.execute_analysis_job_task.delay") as send,
        django_capture_on_commit_callbacks(execute=True),
    ):
        _run_at_next_hour()
        slot = AnalysisExecutionSlot.objects.get(user=owner)
        assert slot.job_id != historical.pk
        assert slot.job.space_id == space.pk
    assert send.call_count == 1
    job = slot.job
    with (
        patch("chat_analysis.execution._prepare_chunk", return_value=({}, [])),
        patch("chat_analysis.tasks.dispatch_pending_analysis"),
    ):
        execute_analysis_job_task.run(job.pk, worker_id="fast-worker")
    job.refresh_from_db()
    assert job.state == AnalysisJob.State.READY
    assert list(
        job.scheduled_messages.values_list("message_id", flat=True)
    ) == [fresh.pk]
    assert list(
        historical.scheduled_messages.values_list("message_id", flat=True)
    ) == [old.pk]
    assert old.scheduled_analysis.completed_at is None


def test_recent_result_publishes_while_history_in_same_round_is_queued(
    scheduled, settings,
):
    settings.CHAT_ANALYSIS_AUTO_CREATE_EVENTS = True
    owner = User.objects.create_user(username="fast-publish-owner")
    space = make_space(owner, "fast-publish-space")
    chat = make_conversation(space, "history")
    old = add_message(
        chat, 1, occurred_at=timezone.now() - timedelta(days=3),
    )
    origin(old, owner, space, "old-round", timezone.now())
    current = make_conversation(space, "recent")
    fresh = add_message(current, 1)
    origin(fresh, owner, space, "recent-round", timezone.now())
    boundary = timezone.now()

    historical = schedule_conversation(
        chat.pk, boundary, dispatch=False, lane="history",
    )
    recent = schedule_conversation(
        current.pk, boundary, dispatch=False, lane="recent",
    )
    with (
        patch(
            "chat_analysis.execution._prepare_chunk",
            return_value=({}, [{
                "title": "Send the report",
                "summary": "The report is ready to send.",
                "source_seqs": [1],
            }]),
        ),
        patch("chat_analysis.tasks.dispatch_pending_analysis"),
    ):
        result = execute_analysis_job_task.run(
            recent.pk, worker_id="fast-publisher",
        )
    recent.refresh_from_db()
    assert result["claimed"]
    assert recent.state == AnalysisJob.State.READY, recent.error
    event = Event.objects.get(space=space)
    assert list(event.evidence.values_list("message_id", flat=True)) == [
        fresh.pk,
    ]
    assert job_timings(recent)["Parsed to event update (s)"] is not None
    historical.refresh_from_db()
    assert historical.state == AnalysisJob.State.QUEUED


def test_admin_backlog_counts_unique_assigned_and_unassigned(client):
    owner = User.objects.create_superuser(username="analysis-backlog-staff")
    client.force_login(owner)
    url = reverse("admin:chat_analysis_analysisjob_changelist")
    before = client.get(url).context["analysis_backlog"]
    space = make_space(owner, "analysis-backlog-staff")
    chat = make_conversation(space)
    old = add_message(
        chat, 1, occurred_at=timezone.now() - timedelta(days=2),
    )
    origin(old, owner, space, "assigned-history", timezone.now())
    schedule_conversation(chat.pk, timezone.now(), dispatch=False)
    fresh = add_message(chat, 2)
    origin(fresh, owner, space, "fresh-origin-1", timezone.now())
    origin(fresh, owner, space, "fresh-origin-2", timezone.now())

    after = client.get(url).context["analysis_backlog"]
    assert after["pending"] == before["pending"] + 2
    assert after["historical"] == before["historical"] + 1
    assert after["recent"] == before["recent"] + 1


def test_ten_thousand_backfilled_messages_leave_room_for_live_traffic(
    scheduled, settings, django_capture_on_commit_callbacks,
):
    settings.CHAT_ANALYSIS_BATCH_MESSAGES = 20
    a = User.objects.create_user(username="large-backfill-a")
    b = User.objects.create_user(username="large-backfill-b")
    space_a = make_space(a, "large-backfill-a")
    space_b = make_space(b, "large-backfill-b")
    chat_a = make_conversation(space_a)
    chat_b = make_conversation(space_b)
    before = timezone.now() - timedelta(days=3)
    rows = Message.objects.bulk_create([
        Message(
            conversation=chat_a, message_key=f"old-{seq}",
            ingest_seq=seq, occurred_at=before,
        )
        for seq in range(1, 10001)
    ], batch_size=500)
    MessagePart.objects.bulk_create([
        MessagePart(
            message=row, part_key="text", ordinal=0,
            kind=MessagePart.Kind.TEXT, text="Historical message",
        )
        for row in rows
    ], batch_size=500)
    baseline = UploadBatch.objects.create(
        space=space_a, uploaded_by=a, source_type="wechat",
        idempotency_key="large-backfill", status=UploadBatch.Status.COMPLETED,
        completed_at=timezone.now(),
    )
    item = UploadItem.objects.create(batch=baseline, path="messages.jsonl")
    MessageOrigin.objects.bulk_create([
        MessageOrigin(
            message=row, upload_item=item, locator_key=row.message_key,
            parser_version="v1",
        )
        for row in rows
    ], batch_size=500)
    first = add_message(chat_a, 10001)
    second = add_message(chat_b, 1)
    origin(first, a, space_a, "new-a", timezone.now())
    origin(second, b, space_b, "new-b", timezone.now())

    with (
        patch.object(execute_analysis_job_task, "delay") as deliver,
        patch("chat_analysis.execution._prepare_chunk", return_value=({}, [])),
    ):
        with django_capture_on_commit_callbacks(execute=True):
            assert _run_at_next_hour()["jobs"] == 2
            assert _run_at_next_hour()["jobs"] == 0
        for _ in range(2):
            slot = AnalysisExecutionSlot.objects.get(job__isnull=False)
            assert slot.user_id in (a.pk, b.pk)
            with django_capture_on_commit_callbacks(execute=True):
                execute_analysis_job_task.run(slot.job_id, worker_id="load")
    expected_latest = {first.pk, second.pk}
    latest = Message.objects.filter(
        pk__in=expected_latest,
        scheduled_analysis__completed_at__isnull=False,
    )
    assert set(latest.values_list("pk", flat=True)) == expected_latest
    assert Message.objects.filter(
        conversation=chat_a, ingest_seq__lte=10000,
        scheduled_analysis__completed_at__isnull=False,
    ).count() == 19
    assert deliver.call_count == 2


def test_budget_yield_resumes_history_without_replaying_completed_chunk(
    scheduled, settings,
):
    owner = User.objects.create_user(username="short-history-yield")
    space = make_space(owner, "short-history-yield")
    conversation = make_conversation(space)
    for seq in (1, 2):
        message = add_message(
            conversation, seq, occurred_at=timezone.now() - timedelta(days=2),
        )
        origin(message, owner, space, f"old-{seq}", timezone.now())
    job = schedule_conversation(
        conversation.pk, timezone.now(), dispatch=False, lane="history",
    )
    settings.CHAT_ANALYSIS_BATCH_MESSAGES = 1
    with (
        patch("chat_analysis.execution._prepare_chunk", return_value=({}, [])),
        patch("chat_analysis.tasks.dispatch_pending_analysis"),
    ):
        execute_analysis_job_task.run(job.pk, worker_id="initial")
        job.refresh_from_db()
        resume = parse_datetime(job.checkpoint["resume_after"])
        assert resume == parse_datetime(next_analysis_hour())
        assert job.attempts == 0
        assert job.scheduled_messages.filter(
            completed_at__isnull=False,
        ).count() == 1
        with patch("django.utils.timezone.now", return_value=resume):
            execute_analysis_job_task.run(job.pk, worker_id="continuation")
    job.refresh_from_db()
    assert job.state == AnalysisJob.State.READY
    assert job.checkpoint["messages_processed"] == 2
    assert job.scheduled_messages.filter(
        completed_at__isnull=False,
    ).count() == 2


def test_analysis_migration_does_not_change_existing_schedule():
    migration = import_module(
        "chat_analysis.migrations.0013_continuous_analysis_tick",
    )
    assert migration.Migration.operations == []


def test_history_yields_at_chunk_boundary_for_same_users_recent_job(settings):
    settings.CHAT_ANALYSIS_LLM_ENABLED = True
    settings.CHAT_ANALYSIS_AUTO_CREATE_EVENTS = False
    settings.CHAT_ANALYSIS_MAX_CONCURRENT_USERS = 8
    owner = User.objects.create_user(username="yield-for-same-owner")
    space = make_space(owner, "yield-for-same-owner")
    chat = make_conversation(space)
    for seq in (1, 2):
        row = add_message(chat, seq, occurred_at=timezone.now() -
                          timedelta(days=3))
        origin(row, owner, space, f"history-{seq}", timezone.now())
    history = schedule_conversation(
        chat.pk, timezone.now(), user_id=owner.pk, lane="history",
        dispatch=False,
    )
    recent = add_message(chat, 3)
    origin(recent, owner, space, "recent", timezone.now())
    recent_job = schedule_conversation(
        chat.pk, timezone.now(), user_id=owner.pk, lane="recent",
        dispatch=False,
    )
    assert recent_job is not None
    with (
        patch("chat_analysis.execution.ANALYSIS_CHUNK_SIZE", 1),
        patch("chat_analysis.execution._prepare_chunk", return_value=({}, [])),
    ):
        result = execute_analysis_job(history.pk, worker_id="yield-test")
    assert result.job.state == AnalysisJob.State.QUEUED
    assert result.job.checkpoint["last_ingest_seq"] == 1
    assert result.job.scheduled_messages.filter(
        completed_at__isnull=False,
    ).count() == 1


def test_scheduled_tick_publishes_ready_batches_before_admission(
    scheduled, settings,
):
    settings.CHAT_ANALYSIS_BATCH_SECONDS = 40
    called = []

    def publish(*, time_limit, lane=None):
        called.append(("publish", lane, time_limit))
        return 0

    def wake():
        called.append("admit")
        return {"jobs": 0, "dispatched": 0}

    with (
        patch("chat_analysis.tasks.recover_expired_analysis_jobs"),
        patch("chat_analysis.tasks.monotonic", side_effect=[100, 104]),
        patch(
            "chat_analysis.tasks.publish_ready_event_batches",
            side_effect=publish,
        ),
        patch(
            "chat_analysis.scheduled_dispatch.dispatch_due_analysis",
            side_effect=wake,
        ),
        patch("chat_analysis.tasks.dispatch_pending_analysis"),
    ):
        run_due_scheduled_analysis_task.run()
    assert called == [("publish", None, 15), "admit", ("publish", None, 36)]
