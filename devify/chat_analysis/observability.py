"""Privacy-preserving queue counts and timings for the internal admin."""

from django.db.models import (
    Count,
    IntegerField,
    Max,
    Min,
    OuterRef,
    Q,
    Subquery,
    Sum,
)
from django.db.models.fields.json import KT
from django.db.models.functions import Cast
from django.utils import timezone
from django.utils.dateparse import parse_datetime

from chat_analysis.models import (
    AnalysisJob,
    AnalysisJobMessage,
    EventSuggestion,
)
from chat_analysis.schedule_window import RECENT_WINDOW
from chat_domain.models import Message, MessageOrigin
from chat_ingestion.models import UploadBatch


def analysis_backlog():
    from chat_analysis.scheduled_dispatch import _pending_origins

    now = timezone.now()
    assigned = AnalysisJobMessage.objects.filter(
        completed_at__isnull=True,
        job__state__in=(
            AnalysisJob.State.QUEUED, AnalysisJob.State.RUNNING,
            AnalysisJob.State.PARTIAL, AnalysisJob.State.FAILED,
        ),
    )
    first_parse = (
        MessageOrigin.objects.filter(
            message_id=OuterRef("pk"),
            upload_item__batch__space_id=OuterRef("conversation__space_id"),
            upload_item__batch__status=UploadBatch.Status.COMPLETED,
            upload_item__batch__completed_at__isnull=False,
        )
        .order_by("upload_item__batch__completed_at")
        .values("upload_item__batch__completed_at")[:1]
    )
    recent = Q(occurred_at__gte=now - RECENT_WINDOW, occurred_at__lte=now)
    counts = Message.objects.filter(orphaned_at__isnull=True).filter(
        Q(pk__in=assigned.values("message_id"))
        | Q(pk__in=_pending_origins(now).values("message_id"))
    ).annotate(parsed_at=Subquery(first_parse)).aggregate(
        pending=Count("pk"),
        recent=Count("pk", filter=recent),
        oldest=Min("parsed_at"),
        oldest_recent=Min("parsed_at", filter=recent),
    )
    counts["historical"] = counts["pending"] - counts["recent"]
    counts["recent_wait_seconds"] = _elapsed(counts["oldest_recent"], now)
    counts.update(AnalysisJob.objects.filter(
        specification__analysis_lane__isnull=False,
    ).aggregate(
        failures=Sum(
            Cast(KT("checkpoint__timing__failures"), IntegerField()),
            default=0,
        ),
        retries=Sum(
            Cast(KT("checkpoint__timing__retries"), IntegerField()),
            default=0,
        ),
    ))
    return counts


def _elapsed(start, end):
    return max(0, (end - start).total_seconds()) if start and end else None


def job_timings(job):
    timing = job.checkpoint.get("timing", {})
    upload = job.upload_batches.filter(
        completed_at__isnull=False,
    ).order_by("completed_at", "pk").first()
    parsed = upload.completed_at if upload else None
    claimed = (
        parse_datetime(timing["claimed_at"])
        if timing.get("claimed_at") else None
    )
    extracted = job.scheduled_messages.aggregate(at=Max("completed_at"))["at"]
    published = job.event_suggestions.filter(
        status=EventSuggestion.Status.ACCEPTED,
    ).aggregate(at=Max("reviewed_at"))["at"]
    return {
        "Archive received to parsed (s)": _elapsed(
            upload.archive_received_at if upload else None, parsed,
        ),
        "Parsed to worker claim (s)": _elapsed(parsed, claimed),
        "Extraction, including model calls (ms)": timing.get("extraction_ms"),
        "Extraction complete to event update (s)": _elapsed(
            extracted, published,
        ),
        "Reduction and publication turn (ms)": timing.get("publication_ms"),
        "Parsed to event update (s)": _elapsed(parsed, published),
        "Failures": timing.get("failures"),
        "Retries": timing.get("retries"),
    }
