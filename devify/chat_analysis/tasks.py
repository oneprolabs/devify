"""Celery entry points for analysis job execution."""

from datetime import datetime
from time import monotonic

from celery import shared_task
from django.conf import settings
from django.utils import timezone
from django_celery_beat.models import PeriodicTask

from chat_analysis.execution import (
    execute_analysis_job,
    publish_ready_event_batches,
)
from chat_analysis.models import AnalysisJob
from chat_analysis.schedule_window import (
    EVENT_TICK_NAME,
    HISTORY_LANE,
    RECENT_LANE,
)
from chat_analysis.summaries.tasks import generate_chat_summary  # noqa: F401
from chat_analysis.task_status import (
    recover_expired_analysis_jobs,
    sweep_stale_tasks,
)
from chat_analysis.topic_scheduler import run_due_topic_reports
from chat_analysis.user_dispatch import dispatch_pending_analysis


@shared_task(bind=True, max_retries=0)
def execute_analysis_job_task(self, job_id, worker_id=None):
    """Consume one bounded user batch without chaining new Celery tasks."""
    from chat_analysis.scheduled_dispatch import schedule_user

    worker = worker_id or f"celery:{self.request.id or 'local'}"
    started = monotonic()
    input_boundary = timezone.now()
    remaining = max(1, settings.CHAT_ANALYSIS_BATCH_MESSAGES)
    seconds = max(1, settings.CHAT_ANALYSIS_BATCH_SECONDS)
    current_id, first_result = job_id, None
    try:
        while remaining > 0:
            before = (
                AnalysisJob.objects.filter(pk=current_id)
                .values_list(
                    "checkpoint",
                    flat=True,
                )
                .first()
                or {}
            )
            next_recent = None

            def reserve_recent(ready):
                nonlocal next_recent
                processed = ready.checkpoint.get("messages_processed", 0)
                budget_left = remaining - max(
                    0, processed - before.get("messages_processed", 0),
                )
                boundary = ready.specification.get("boundary")
                if (
                    not boundary or budget_left <= 0
                    or monotonic() - started >= seconds
                ):
                    return
                frozen_at = ready.specification.get("input_boundary")
                cutoff = (
                    datetime.fromisoformat(frozen_at)
                    if frozen_at else input_boundary
                )
                # Commit readiness and the continuation together, so Beat
                # cannot publish the first half of a still-active recent lane.
                next_recent = schedule_user(
                    ready.created_by_id, datetime.fromisoformat(boundary),
                    space_id=ready.space_id, dispatch=False,
                    pending_before=cutoff, lane=RECENT_LANE,
                )

            result = execute_analysis_job(
                current_id,
                worker_id=worker,
                message_limit=remaining,
                time_limit=max(1, seconds - (monotonic() - started)),
                input_boundary=(
                    input_boundary if current_id != job_id else None
                ),
                after_ready=reserve_recent,
            )
            if result is None:
                break
            if first_result is None:
                first_result = result
                frozen_at = result.job.specification.get("input_boundary")
                if frozen_at:
                    input_boundary = datetime.fromisoformat(frozen_at)
            processed = result.job.checkpoint.get("messages_processed", 0)
            remaining -= max(
                0, processed - before.get("messages_processed", 0)
            )
            boundary = result.job.specification.get("boundary")
            lane = result.job.specification.get("analysis_lane")
            if (
                boundary and lane == RECENT_LANE
                and result.job.state == AnalysisJob.State.READY
            ):
                publication_budget = seconds - (monotonic() - started)
                if publication_budget > 0:
                    publish_ready_event_batches(
                        space_id=result.job.space_id, boundary=boundary,
                        lane=RECENT_LANE, time_limit=publication_budget,
                    )
                    result.job.refresh_from_db(fields=("state",))
            if (
                result.job.state != AnalysisJob.State.READY
                or not boundary
                or remaining <= 0
                or monotonic() - started >= seconds
            ):
                break
            following = next_recent
            if following is None:
                following = schedule_user(
                    result.job.created_by_id,
                    datetime.fromisoformat(boundary),
                    space_id=result.job.space_id,
                    dispatch=False,
                    pending_before=input_boundary,
                    lane=HISTORY_LANE if lane else None,
                )
            if following is None:
                break
            current_id = following.pk
        if first_result is None:
            return {"job_id": job_id, "claimed": False}
        if first_result.job.specification.get("boundary"):
            publish_ready_event_batches(
                space_id=first_result.job.space_id,
                time_limit=seconds - (monotonic() - started),
            )
            first_result.job.refresh_from_db(fields=("state",))
        return {
            "job_id": job_id,
            "state": first_result.job.state,
            "claimed": True,
        }
    finally:
        # Feed only jobs admitted to a round; never open one on completion.
        dispatch_pending_analysis()


def dispatch_analysis_job(job):
    """Queue the job on the existing chat_analysis worker."""
    return dispatch_pending_analysis()


@shared_task(bind=True, max_retries=0)
def run_due_topic_reports_task(self):
    """Create reports for topic subscriptions whose time has arrived."""
    return run_due_topic_reports()


@shared_task(bind=True, max_retries=0)
def run_due_scheduled_analysis_task(self):
    """Enqueue due conversations onto the existing analysis worker.

    Beat checks the Beijing schedule. Each job is
    ``execute_analysis_job_task``, which production routes to the
    ``chat_analysis`` queue consumed by ``devify-analysis-worker``.
    """
    from chat_analysis.scheduled_dispatch import dispatch_due_analysis

    if PeriodicTask.objects.filter(
        name=EVENT_TICK_NAME, enabled=False,
    ).exists():
        return {"jobs": 0}
    recover_expired_analysis_jobs()
    started = monotonic()
    budget = max(1, settings.CHAT_ANALYSIS_BATCH_SECONDS)
    # Publish ready batches before new jobs occupy their users' slots.
    # The publisher itself orders recent batches first.
    publish_ready_event_batches(time_limit=min(15, budget))
    result = dispatch_due_analysis()
    dispatch_pending_analysis()
    remaining = budget - (monotonic() - started)
    if remaining > 0:
        publish_ready_event_batches(time_limit=remaining)
    return result


@shared_task(bind=True, max_retries=0)
def sweep_stale_async_tasks(self):
    """Keep summary/question/report deadlines independent of events."""
    result = sweep_stale_tasks(include_analysis=False)
    result.pop("requeued_job_ids", None)
    return result
