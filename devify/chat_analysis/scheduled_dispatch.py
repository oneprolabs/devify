"""Build bounded scheduled jobs from fully ingested messages."""

import uuid
from datetime import UTC, timedelta

from django.conf import settings
from django.contrib.auth import get_user_model
from django.db import transaction
from django.db.models import (
    BigIntegerField,
    CharField,
    Exists,
    F,
    Func,
    OuterRef,
    Q,
    Subquery,
    Value,
)
from django.db.models.fields.json import KT, KeyTextTransform
from django.db.models.functions import Cast, Coalesce, Concat
from django.utils import timezone

from chat_analysis.followups import archived_reply_with_event
from chat_analysis.keys import ENTITY_LEFT, ENTITY_PREFIX, ENTITY_RIGHT
from chat_analysis.models import (
    AnalysisJob,
    AnalysisJobMessage,
    Event,
    EventEvidence,
    EventParticipantEvidence,
    EventSuggestion,
    NoteEvidence,
    ScheduledAnalysisRun,
)
from chat_analysis.schedule_window import (
    DEFAULT_SCHEDULE,
    HISTORY_LANE,
    RECENT_LANE,
    RECENT_WINDOW,
    due_slot,
    slot_boundary,
)
from chat_analysis.services import (
    ChatAnalysisPermissionError,
    create_analysis_job,
    disallowed_conversation_q,
    ensure_can_contribute,
    get_analysis_preferences,
    readable_text_parts,
)
from chat_analysis.user_dispatch import dispatch_lock
from chat_domain.models import Conversation, Message, MessageOrigin
from chat_ingestion.models import UploadBatch
from spaces.models import (
    Space,
    SpaceMembership,
    SpaceTakeover,
    SpaceWorkflowConfig,
)
from spaces.services import SpacePermissionService

MAX_MESSAGES_PER_JOB = 1000
MAX_RECENT_MESSAGES_PER_JOB = 128
COMPLETION_LOOKBACK = timedelta(days=7)
COMPLETION_HINT = r"已完成|已经完成|已发出?|已经发|发送成功|completed|already sent"
LEGACY_OVERSIZE_ERROR = "Message exceeds the model input budget."


def _retryable_partials():
    readable = (
        AnalysisJobMessage.objects.filter(
            job_id=OuterRef("pk"),
            completed_at__isnull=True,
            message__orphaned_at__isnull=True,
            error__in=("", LEGACY_OVERSIZE_ERROR),
        )
        .annotate(
            readable=Exists(readable_text_parts(OuterRef("message_id"))),
        )
        .filter(readable=True)
    )
    return (
        AnalysisJob.objects.filter(
            state=AnalysisJob.State.PARTIAL,
        )
        .annotate(retryable=Exists(readable))
        .filter(retryable=True)
        .exclude(
            disallowed_conversation_q(
                "conversation__kind",
                "specification__chat_analysis_preferences",
            ),
        )
    )


def ensure_due_run(now, schedule=None):
    """Return the configured round and whether it was newly opened."""
    if schedule is None:
        schedule = getattr(
            settings, "CHAT_ANALYSIS_SCHEDULE", DEFAULT_SCHEDULE
        )
    slot = due_slot(now, schedule)
    if slot is None:
        return None, False
    run, created = ScheduledAnalysisRun.objects.get_or_create(
        slot=slot, defaults={"boundary": slot_boundary(slot)}
    )
    run.boundary = run.boundary.astimezone(UTC)
    return run, created


def _lane_jobs(jobs, lane):
    # MariaDB's JSON comparison quotes string RHS values; compare plain text.
    jobs = jobs.alias(
        lane_text=Cast(KT("specification__analysis_lane"), CharField()),
    )
    if lane == HISTORY_LANE:
        # Already-frozen automatic work keeps its messages and checkpoint.
        return jobs.filter(
            Q(lane_text=HISTORY_LANE)
            | Q(
                specification__analysis_lane__isnull=True,
                specification__scheduled_message_scope=True,
            )
        )
    return jobs.filter(lane_text=lane)


def _unquoted_completion_candidate(prefix):
    """Prioritize bounded text hints only for a known sender and incident."""
    safe_entity = Func(
        OuterRef("suggestion__event__entity_key"),
        Value(rf"^{ENTITY_PREFIX}[0-9]{{3,}}$"),
        function="REGEXP_SUBSTR", output_field=CharField(),
    )
    entity = Func(
        safe_entity,
        Value(rf"^({ENTITY_PREFIX})([0-9]{{3,}})$"),
        Value(r"\1[-_[:blank:]]*\2"),
        function="REGEXP_REPLACE", output_field=CharField(),
    )
    parts = (
        readable_text_parts(OuterRef(OuterRef(f"{prefix}pk")))
        .filter(text__iregex=COMPLETION_HINT)
        .filter(text__iregex=Concat(
            Value(ENTITY_LEFT), entity, Value(ENTITY_RIGHT),
        ))
    )
    return Exists(EventParticipantEvidence.objects.filter(
        Exists(parts),
        message__conversation_id=OuterRef(f"{prefix}conversation_id"),
        sender_key=OuterRef(f"{prefix}sender_key"),
        state="open",
        message__orphaned_at__isnull=True,
        suggestion__status=EventSuggestion.Status.ACCEPTED,
        suggestion__event__space_id=OuterRef(
            f"{prefix}conversation__space_id",
        ),
        suggestion__event__status__in=(
            Event.Status.OPEN, Event.Status.IN_PROGRESS,
        ),
        suggestion__event__entity_key__regex=rf"^{ENTITY_PREFIX}[0-9]{{3,}}$",
        message__occurred_at__lt=OuterRef(f"{prefix}occurred_at"),
    ).exclude(sender_key="").exclude(reference=""))


def _completion_priority(boundary, prefix=""):
    """Exact reply anchors and bounded, grounded text hints."""
    stamp = f"{prefix}occurred_at"
    anchored = Exists(EventEvidence.objects.filter(
        message_id=OuterRef(f"{prefix}reply_to_id"),
        message__conversation_id=OuterRef(f"{prefix}conversation_id"),
        message__orphaned_at__isnull=True,
        event__status__in=(Event.Status.OPEN, Event.Status.IN_PROGRESS),
        event__space_id=OuterRef(f"{prefix}conversation__space_id"),
        message__occurred_at__lt=OuterRef(stamp),
    ))
    message_pk = OuterRef(f"{prefix}pk")
    completion_candidate = Q(**{
        f"{stamp}__gte": boundary - COMPLETION_LOOKBACK,
        f"{prefix}reply_to_id__isnull": True,
    }) & ~Q(**{
        f"{prefix}relation_kind": Message.RelationKind.REPLY,
    }) & Q(_unquoted_completion_candidate(prefix))
    return Q(**{f"{stamp}__lte": boundary}) & (
        Q(anchored) | Q(archived_reply_with_event(message_pk))
        | completion_candidate
    )


def recent_messages(boundary, prefix=""):
    stamp = f"{prefix}occurred_at"
    return (
        Q(**{
            f"{stamp}__gte": boundary - RECENT_WINDOW,
            f"{stamp}__lte": boundary,
        }) | _completion_priority(boundary, prefix)
    )


def _for_lane(messages, lane, boundary, prefix=""):
    if lane is None:
        return messages
    recent = recent_messages(boundary, prefix)
    return (
        messages.filter(recent)
        if lane == RECENT_LANE else messages.exclude(recent)
    )


def _first_origin(origins, lane, boundary):
    origins = origins.order_by("created_at", "pk")
    if lane == RECENT_LANE:
        completion = origins.filter(
            _completion_priority(boundary, "message__"),
        ).first()
        if completion is not None:
            return completion, True
    return _for_lane(origins, lane, boundary, "message__").first(), False


def _admission_users(eligible):
    last_batch = (
        AnalysisJob.objects.filter(created_by_id=OuterRef("pk"))
        .order_by("-created_at")
        .values("created_at")[:1]
    )
    return (
        get_user_model().objects.filter(eligible)
        .annotate(last_batch=Subquery(last_batch))
        .order_by(F("last_batch").asc(nulls_first=True), "pk")
        .values_list("pk", flat=True)[
            :max(1, settings.CHAT_ANALYSIS_DISPATCH_LIMIT)
        ]
    )


def _admit_scheduled_round(boundary):
    """Choose at most one initial job per eligible user for this slot."""
    pending = _pending_origins(boundary)
    partials = _retryable_partials()
    active = AnalysisJob.objects.filter(
        state__in=(AnalysisJob.State.QUEUED, AnalysisJob.State.RUNNING)
    )
    eligible = Q()
    lanes = (RECENT_LANE, HISTORY_LANE)
    for lane in lanes:
        blocking = _lane_jobs(active, lane).values("created_by_id")
        lane_origins = _for_lane(pending, lane, boundary, "message__")
        candidates = (
            Q(pk__in=lane_origins.values("upload_item__batch__uploaded_by_id"))
            | Q(pk__in=_lane_jobs(partials, lane).values("created_by_id"))
        )
        if lane == RECENT_LANE:
            candidates |= Q(pk__in=_promotable_history(boundary).values(
                "job__created_by_id",
            ))
        eligible |= candidates & ~Q(pk__in=blocking)
    jobs = 0
    for user_id in _admission_users(eligible):
        for lane in lanes:
            try:
                job = schedule_user(
                    user_id, boundary, lane=lane,
                )
            except ChatAnalysisPermissionError:
                continue
            if job is not None:
                jobs += 1
                break
    return jobs


@transaction.atomic
def dispatch_due_analysis(now=None, schedule=None):
    """Open an hourly round for users with an eligible uploaded backlog.

    The slot controls admission. Actual input is selected when the worker
    starts, including uploads received while this user was waiting.
    Each admitted batch stays within its original space.
    The run and its admitted jobs commit together so retries cannot admit
    a second batch for the same slot.
    """
    now = now or timezone.now()
    run, created = ensure_due_run(now, schedule)
    if run is None:
        return {"jobs": 0}
    if not created:
        return {"jobs": 0, "slot": run.slot}
    return {
        "jobs": _admit_scheduled_round(run.boundary),
        "slot": run.slot,
    }


def _pending_origins(
    boundary, user_id=None, *, space_id=None, unassigned_only=True,
):
    excluded = (
        SpaceWorkflowConfig.objects.filter(
            space_id=OuterRef("message__conversation__space_id"),
        )
        .annotate(
            chat_kind=Cast(
                OuterRef("message__conversation__kind"),
                CharField(),
            ),
        )
        .filter(
            disallowed_conversation_q(
                "chat_kind", "chat_analysis_preferences"
            ),
        )
    )
    membership = SpaceMembership.objects.filter(
        space_id=OuterRef("message__conversation__space_id"),
        user_id=OuterRef("upload_item__batch__uploaded_by_id"),
        status=SpaceMembership.Status.ACTIVE,
        role__in=SpacePermissionService.WRITE_ROLES,
    )
    takeover = SpaceTakeover.objects.filter(
        space_id=OuterRef("message__conversation__space_id"),
        admin_id=OuterRef("upload_item__batch__uploaded_by_id"),
        admin__is_staff=True,
        active=True,
    )
    analyzed = NoteEvidence.objects.filter(
        message_id=OuterRef("message_id"),
        note__analysis_job__state=AnalysisJob.State.READY,
        note__analysis_job__conversation_id=OuterRef(
            "message__conversation_id"
        ),
    )
    origins = (
        MessageOrigin.objects.filter(
            created_at__lte=boundary,
            upload_item__batch__status=UploadBatch.Status.COMPLETED,
            upload_item__batch__completed_at__lte=boundary,
            message__created_at__lte=boundary,
            message__orphaned_at__isnull=True,
            message__conversation__space__status=Space.Status.ACTIVE,
            upload_item__batch__space_id=F("message__conversation__space_id"),
        )
        .annotate(
            analyzed=Exists(analyzed),
            writable=Exists(membership),
            takeover=Exists(takeover),
            readable=Exists(readable_text_parts(OuterRef("message_id"))),
            excluded=Exists(excluded),
        )
        .filter(analyzed=False, readable=True, excluded=False)
        .filter(Q(writable=True) | Q(takeover=True))
    )
    if unassigned_only:
        origins = origins.filter(message__scheduled_analysis__isnull=True)
    if user_id is not None:
        origins = origins.filter(upload_item__batch__uploaded_by_id=user_id)
    if space_id is not None:
        origins = origins.filter(message__conversation__space_id=space_id)
    return origins


def _promotable_history(boundary):
    """Unstarted message portions of an idle, scheduled history job."""
    donors = _lane_jobs(AnalysisJob.objects.filter(
        state=AnalysisJob.State.QUEUED,
        lease_owner="",
        lease_until__isnull=True,
        analysisexecutionslot__isnull=True,
        specification__scheduled_message_scope=True,
    ), HISTORY_LANE)
    valid_origin = _pending_origins(
        boundary, unassigned_only=False,
    ).filter(
        message_id=OuterRef("message_id"),
        upload_item__batch__uploaded_by_id=OuterRef("job__created_by_id"),
    )
    existing_note = NoteEvidence.objects.filter(
        message_id=OuterRef("message_id"),
        note__analysis_job_id=OuterRef("job_id"),
    )
    return AnalysisJobMessage.objects.filter(
        _completion_priority(boundary, "message__"),
        Exists(valid_origin),
        ~Exists(existing_note),
        job__in=donors,
        completed_at__isnull=True,
        error="",
        message__conversation_id=F("job__conversation_id"),
        message__conversation__space_id=F("job__space_id"),
        message__ingest_seq__gt=F("job__start_seq"),
        message__ingest_seq__lte=F("job__end_seq"),
    ).alias(
        last_processed=Coalesce(
            Cast(
                KeyTextTransform("last_ingest_seq", "job__checkpoint"),
                BigIntegerField(),
            ),
            F("job__start_seq"),
            output_field=BigIntegerField(),
        ),
        partial_seq=Coalesce(
            Cast(
                KeyTextTransform("fragment_seq", "job__checkpoint"),
                BigIntegerField(),
            ),
            Value(0, output_field=BigIntegerField()),
        ),
    ).filter(
        message__ingest_seq__gt=F("last_processed"),
    ).exclude(message__ingest_seq=F("partial_seq"))


def _promote_history_feedback(user_id, boundary, *, space_id=None):
    """Transfer existing reservations under the global dispatch lock."""
    candidates = _promotable_history(boundary).filter(
        job__created_by_id=user_id,
    )
    if space_id is not None:
        candidates = candidates.filter(job__space_id=space_id)
    donor_id = candidates.order_by("job__updated_at", "job_id").values_list(
        "job_id", flat=True,
    ).first()
    if donor_id is None:
        return None
    donor = AnalysisJob.objects.select_for_update().select_related(
        "created_by", "conversation", "space",
    ).get(pk=donor_id)
    limit = min(
        MAX_RECENT_MESSAGES_PER_JOB,
        max(1, settings.CHAT_ANALYSIS_BATCH_MESSAGES),
    )
    reservations = list(candidates.filter(job_id=donor_id).select_related(
        "message",
    ).order_by("message__ingest_seq")[:limit])
    if not reservations:
        return None
    job = create_analysis_job(
        actor=donor.created_by,
        space=donor.space,
        conversation=donor.conversation,
        request_key=f"scheduled:{uuid.uuid4()}",
        start_seq=reservations[0].message.ingest_seq - 1,
        end_seq=reservations[-1].message.ingest_seq,
        input_version="scheduled.v1",
        specification={
            "scheduled_message_scope": True,
            "boundary": boundary.isoformat(),
            "analysis_lane": RECENT_LANE,
            "completion_priority": True,
        },
    )
    moved = AnalysisJobMessage.objects.filter(
        pk__in=[row.pk for row in reservations],
        job=donor,
        completed_at__isnull=True,
    ).update(job=job)
    if moved != len(reservations):
        raise RuntimeError("Analysis reservations changed during promotion.")
    job.upload_batches.set(
        UploadBatch.objects.filter(
            space=donor.space,
            uploaded_by_id=user_id,
            status=UploadBatch.Status.COMPLETED,
            completed_at__lte=boundary,
            items__chat_message_origins__created_at__lte=boundary,
            items__chat_message_origins__message_id__in=[
                row.message_id for row in reservations
            ],
        ).distinct(),
    )
    return job


def schedule_user(
    user_id,
    boundary,
    *,
    space_id=None,
    dispatch=True,
    pending_before=None,
    lane=None,
):
    """Queue a user wakeup; freeze its messages only when execution starts."""
    from chat_analysis.tasks import dispatch_analysis_job

    with dispatch_lock():
        active = AnalysisJob.objects.filter(
            created_by_id=user_id,
            state__in=(AnalysisJob.State.QUEUED, AnalysisJob.State.RUNNING),
        )
        if (active if lane is None else _lane_jobs(active, lane)).exists():
            return None
        partials = _retryable_partials().filter(created_by_id=user_id)
        if space_id is not None:
            partials = partials.filter(space_id=space_id)
        if lane is not None:
            partials = _lane_jobs(partials, lane)
        partial = partials.order_by("updated_at").first()
        input_cutoff = pending_before or boundary
        if lane == RECENT_LANE:
            promoted = _promote_history_feedback(
                user_id, input_cutoff, space_id=space_id,
            )
            if promoted is not None:
                if dispatch:
                    transaction.on_commit(
                        lambda: dispatch_analysis_job(promoted),
                    )
                return promoted
        origins = _pending_origins(
            input_cutoff, user_id, space_id=space_id,
        ).select_related(
            "message__conversation__space",
            "upload_item__batch__uploaded_by",
        )
        origin, prioritised = _first_origin(origins, lane, input_cutoff)
        if partial and not prioritised and (
            origin is None or partial.updated_at <= origin.created_at
        ):
            return schedule_conversation(
                partial.conversation_id,
                boundary,
                user_id=user_id,
                dispatch=dispatch,
                lane=lane,
            )
        if origin is None:
            return None
        conversation = origin.message.conversation
        job = create_analysis_job(
            actor=origin.upload_item.batch.uploaded_by,
            space=conversation.space,
            conversation=conversation,
            request_key=f"scheduled:{uuid.uuid4()}",
            start_seq=0,
            end_seq=0,
            input_version="scheduled.v1",
            specification={
                "scheduled_message_scope": True,
                "snapshot_pending": True,
                "boundary": boundary.isoformat(),
                **({"analysis_lane": lane} if lane else {}),
            },
        )
        if dispatch:
            transaction.on_commit(lambda: dispatch_analysis_job(job))
        return job


def freeze_scheduled_input(job, *, input_boundary=None):
    """Select the user's latest eligible input after obtaining execution."""
    from chat_analysis.execution import _ensure_lease

    with dispatch_lock():
        locked = AnalysisJob.objects.select_for_update().get(pk=job.pk)
        _ensure_lease(locked, job.lease_owner, job.fencing_token)
        if not locked.specification.get("snapshot_pending"):
            return locked
        boundary = input_boundary or timezone.now()
        lane = locked.specification.get("analysis_lane")
        origins = _pending_origins(
            boundary, job.created_by_id, space_id=locked.space_id,
        )
        origin = None
        if lane == HISTORY_LANE:
            # An unfrozen wakeup can take recent arrivals in its own space.
            active = AnalysisJob.objects.filter(
                created_by_id=job.created_by_id,
                state__in=(
                    AnalysisJob.State.QUEUED, AnalysisJob.State.RUNNING,
                ),
            )
            if not _lane_jobs(active, RECENT_LANE).exists():
                origin, _ = _first_origin(origins, RECENT_LANE, boundary)
                if origin is not None:
                    lane = RECENT_LANE
        if origin is None:
            origin, _ = _first_origin(origins, lane, boundary)
        if origin is not None:
            locked = (
                schedule_conversation(
                    origin.message.conversation_id,
                    boundary,
                    user_id=job.created_by_id,
                    dispatch=False,
                    existing_job=locked,
                    lane=lane,
                )
                or locked
            )
        locked.specification = {
            **locked.specification,
            "snapshot_pending": False,
            "input_boundary": boundary.isoformat(),
        }
        _ensure_lease(locked, job.lease_owner, job.fencing_token)
        locked.save(update_fields=("specification", "updated_at"))
        return locked


def schedule_conversation(
    conversation_id,
    boundary,
    *,
    user_id=None,
    dispatch=True,
    existing_job=None,
    lane=None,
):
    """Reserve a finite window at the caller's cutoff."""
    from chat_analysis.tasks import dispatch_analysis_job

    with dispatch_lock():
        conversation = (
            Conversation.objects.select_for_update()
            .select_related("space")
            .get(pk=conversation_id)
        )
        if existing_job is not None:
            if existing_job.space_id != conversation.space_id:
                raise ChatAnalysisPermissionError(
                    "Analysis input must remain in its original space."
                )
            ensure_can_contribute(existing_job.created_by, conversation.space)
        active = AnalysisJob.objects.filter(
            conversation=conversation,
            state__in=(AnalysisJob.State.QUEUED, AnalysisJob.State.RUNNING),
        )
        if lane is not None:
            active = _lane_jobs(active.filter(created_by_id=user_id), lane)
        if existing_job is None and active.exists():
            return None
        partials = _retryable_partials().filter(
            conversation=conversation,
        )
        if existing_job is not None:
            partials = partials.none()
        if user_id is not None:
            partials = partials.filter(created_by_id=user_id)
        if lane is not None:
            partials = _lane_jobs(partials, lane)
        retryable = []
        for partial in partials:
            unfinished = (
                partial.scheduled_messages.filter(completed_at__isnull=True)
                .annotate(
                    readable=Exists(
                        readable_text_parts(OuterRef("message_id"))
                    ),
                )
                .filter(readable=True)
            )
            skipped = unfinished.filter(error=LEGACY_OVERSIZE_ERROR)
            legacy_skip = skipped.exists()
            if legacy_skip:
                skipped.update(error="")
                partial.attempts = 0
            first_seq = (
                unfinished.filter(error="")
                .order_by("message__ingest_seq")
                .values_list("message__ingest_seq", flat=True)
                .first()
            )
            if first_seq is not None:
                # Rewind gaps without replaying completed assignments.
                partial.checkpoint = {
                    **partial.checkpoint,
                    "partial": False,
                    "last_ingest_seq": min(
                        partial.checkpoint.get(
                            "last_ingest_seq",
                            partial.start_seq,
                        ),
                        first_seq - 1,
                    ),
                }
                partial.save(
                    update_fields=(
                        "checkpoint",
                        "attempts",
                        "updated_at",
                    )
                )
                retryable.append(partial)
        if retryable:
            for partial in retryable[:1]:
                partial.state = AnalysisJob.State.QUEUED
                partial.lease_owner = ""
                partial.lease_until = None
                partial.error = ""
                partial.save(
                    update_fields=(
                        "state",
                        "lease_owner",
                        "lease_until",
                        "error",
                        "updated_at",
                    )
                )
                resumed = partial
                if dispatch:
                    transaction.on_commit(
                        lambda job=resumed: dispatch_analysis_job(job)
                    )
            return retryable[0]
        eligible_origins = MessageOrigin.objects.filter(
            message_id=OuterRef("pk"),
            created_at__lte=boundary,
            upload_item__batch__space_id=conversation.space_id,
            upload_item__batch__status=UploadBatch.Status.COMPLETED,
            upload_item__batch__completed_at__lte=boundary,
        )
        if user_id is not None:
            eligible_origins = eligible_origins.filter(
                upload_item__batch__uploaded_by_id=user_id,
            )
        analyzed_evidence = NoteEvidence.objects.filter(
            message_id=OuterRef("pk"),
            note__space_id=conversation.space_id,
            note__analysis_job__conversation_id=conversation.pk,
            note__analysis_job__state=AnalysisJob.State.READY,
        )
        eligible_messages = (
            Message.objects.filter(
                conversation=conversation,
                orphaned_at__isnull=True,
                scheduled_analysis__isnull=True,
                created_at__lte=boundary,
            )
            .annotate(
                eligible=Exists(eligible_origins),
                already_analyzed=Exists(analyzed_evidence),
                readable=Exists(readable_text_parts(OuterRef("pk"))),
            )
            .filter(eligible=True, already_analyzed=False, readable=True)
        )
        lane_limit = (
            MAX_RECENT_MESSAGES_PER_JOB if lane == RECENT_LANE
            else MAX_MESSAGES_PER_JOB
        )
        limit = min(lane_limit, max(1, settings.CHAT_ANALYSIS_BATCH_MESSAGES))
        # Keep each reservation in ingest order for the worker checkpoint,
        # but publish completion candidates before analysing normal traffic.
        ordered = eligible_messages.order_by("ingest_seq", "pk")
        messages = []
        if lane == RECENT_LANE:
            messages = list(
                ordered.filter(_completion_priority(boundary))[:limit]
            )
        completion_priority = bool(messages)
        if not messages:
            messages = list(_for_lane(ordered, lane, boundary)[:limit])
        if not messages:
            return None
        batches = UploadBatch.objects.filter(
            space=conversation.space,
            status=UploadBatch.Status.COMPLETED,
            completed_at__lte=boundary,
            items__chat_message_origins__message=messages[0],
            items__chat_message_origins__created_at__lte=boundary,
        )
        if user_id is not None:
            batches = batches.filter(uploaded_by_id=user_id)
        batch = (
            batches.select_related("uploaded_by")
            .order_by("completed_at", "pk")
            .first()
        )
        if batch is None:
            return None
        if existing_job is None and user_id is not None:
            active = AnalysisJob.objects.filter(
                created_by=batch.uploaded_by,
                state__in=(
                    AnalysisJob.State.QUEUED, AnalysisJob.State.RUNNING,
                ),
            )
            if (active if lane is None else _lane_jobs(active, lane)).exists():
                return None
        job = existing_job or create_analysis_job(
            actor=batch.uploaded_by,
            space=conversation.space,
            conversation=conversation,
            request_key=f"scheduled:{uuid.uuid4()}",
            start_seq=messages[0].ingest_seq - 1,
            end_seq=messages[-1].ingest_seq,
            input_version="scheduled.v1",
            specification={
                "scheduled_message_scope": True,
                "boundary": boundary.isoformat(),
                **({"analysis_lane": lane} if lane else {}),
                **({"completion_priority": True} if completion_priority
                   else {}),
            },
        )
        if existing_job is not None:
            job.conversation = conversation
            job.start_seq = messages[0].ingest_seq - 1
            job.end_seq = messages[-1].ingest_seq
            job.specification = {
                **job.specification,
                **({"analysis_lane": lane} if lane else {}),
                **({"completion_priority": True} if completion_priority
                   else {}),
                "chat_analysis_preferences": get_analysis_preferences(
                    conversation.space,
                ),
                "analysis_conversation_kind": conversation.kind,
            }
            job.save(
                update_fields=(
                    "conversation",
                    "start_seq",
                    "end_seq",
                    "specification",
                    "updated_at",
                )
            )
        AnalysisJobMessage.objects.bulk_create(
            [
                AnalysisJobMessage(job=job, message=message)
                for message in messages
            ]
        )
        job.upload_batches.set(
            UploadBatch.objects.filter(
                space=conversation.space,
                status=UploadBatch.Status.COMPLETED,
                completed_at__lte=boundary,
                items__chat_message_origins__message__in=messages,
                items__chat_message_origins__created_at__lte=boundary,
            ).distinct()
        )
        if dispatch:
            transaction.on_commit(lambda: dispatch_analysis_job(job))
        return job
