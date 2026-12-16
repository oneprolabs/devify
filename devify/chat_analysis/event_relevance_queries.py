"""Filter and count personal event labels within an API queryset."""

from django.db.models import (
    Case,
    CharField,
    Count,
    Exists,
    OuterRef,
    Q,
    Subquery,
    Value,
    When,
)
from django.db.models.functions import Coalesce, Collate
from django.db.models.lookups import Exact

from chat_analysis.event_relevance import (
    KEY_COLLATION,
    cited_participant_evidence,
    legacy_identity_origins,
    visible_event_evidence,
)
from chat_analysis.models import Event, EventActionOverride
from chat_domain.models import ConversationIdentity

RELEVANCE_LABELS = ("my_todo", "related", "other")
TODO_STATUSES = ("unfinished", "done", "unknown")


def _viewer_identity(user_id, sender_field, conversation_field):
    conversation = OuterRef(conversation_field)
    sender = OuterRef(sender_field)
    identities = ConversationIdentity.objects.filter(
        user_id=user_id, conversation_id=conversation,
    )
    # Opaque sender keys compare exactly, including trailing spaces.
    known_sender = Exact(Collate("sender_key", KEY_COLLATION), sender)
    legacy_sender = Exact(
        Collate("message__sender_key", KEY_COLLATION), sender,
    )
    legacy = legacy_identity_origins(user_id).filter(
        legacy_sender, message__conversation_id=conversation,
    )
    return (
        Q(Exists(identities.filter(known_sender)))
        | (Q(~Exists(identities)) & Q(Exists(legacy)))
    )


def with_viewer_relevance(events, user_id):
    """Annotate the same label projected by event_relevance for a page."""
    updates = viewer_evidence(user_id).filter(
        suggestion__event_id=OuterRef("pk"),
    )
    responsibilities = updates.filter(
        Q(state="open") | (
            Q(state__in=("done", "cancelled")) & ~Q(reference="")
        ),
    )
    participation = visible_event_evidence().filter(
        _viewer_identity(
            user_id, "message__sender_key", "message__conversation_id",
        ),
        event_id=OuterRef("pk"),
    )
    return events.annotate(
        viewer_relevance=Case(
            When(Exists(responsibilities), then=Value("my_todo")),
            When(
                Q(Exists(updates)) | Q(Exists(participation)),
                then=Value("related"),
            ),
            default=Value("other"),
        )
    )


def viewer_evidence(user_id):
    return cited_participant_evidence().filter(
        _viewer_identity(user_id, "sender_key", "sender_conversation_id"),
    )


def _assignments(rows):
    return rows.filter(state="open").exclude(Q(reference="") | Q(action=""))


def _same_participant(rows):
    return rows.filter(
        Exact(Collate("sender_key", KEY_COLLATION), OuterRef("sender_key")),
        suggestion__event_id=OuterRef("suggestion__event_id"),
        sender_conversation_id=OuterRef("sender_conversation_id"),
    )


def _matching_action_reference():
    direct = Exact(Collate("reference", KEY_COLLATION), OuterRef("reference"))
    # Import may consolidate two messages after both copies were analyzed.
    # References remain valid for the same action on their surviving source.
    aliases = _assignments(cited_participant_evidence()).filter(
        direct,
        Exact(
            Collate("sender_key", KEY_COLLATION),
            OuterRef(OuterRef("sender_key")),
        ),
        Exact(
            Collate("action", KEY_COLLATION), OuterRef(OuterRef("action")),
        ),
        suggestion__event_id=OuterRef(OuterRef("suggestion__event_id")),
        message_id=OuterRef(OuterRef("message_id")),
    )
    return Q(direct) | Q(Exists(aliases))


def action_rows(evidence, *, viewer_id=None):
    """One row per cited assignment, with its effective action state."""
    reference = _matching_action_reference()
    completed = _same_participant(
        cited_participant_evidence().filter(state__in=("done", "cancelled")),
    ).filter(reference)
    automatic = Case(
        When(Exists(completed), then=Value("done")),
        default=Value("open"),
    )
    if viewer_id is None:
        return _assignments(evidence).annotate(action_status=automatic)

    correction = EventActionOverride.objects.filter(
        reference,
        event_id=OuterRef("suggestion__event_id"),
        user_id=viewer_id,
    ).order_by("-updated_at", "-pk")
    return _assignments(evidence).annotate(
        action_status=Coalesce(
            Subquery(correction.values("state")[:1]), automatic,
        ),
    )


def with_viewer_todo_status(events, user_id):
    rows = viewer_evidence(user_id).filter(suggestion__event_id=OuterRef("pk"))
    remaining = action_rows(rows, viewer_id=user_id).filter(
        action_status="open",
    )
    # Partial historical evidence is not proof that all work is done.
    assignments = _same_participant(
        _assignments(cited_participant_evidence()),
    ).filter(
        Exact(Collate("reference", KEY_COLLATION), OuterRef("reference")),
    )
    incomplete = rows.filter(
        (Q(state="open") & (Q(reference="") | Q(action="")))
        | (
            Q(state__in=("done", "cancelled"))
            & ~Q(reference="") & ~Exists(assignments)
        )
    )
    return events.annotate(
        viewer_todo_status=Case(
            When(Exists(remaining), then=Value("unfinished")),
            When(Exists(incomplete), then=Value("unknown")),
            When(Exists(_assignments(rows)), then=Value("done")),
            default=Value(None),
            output_field=CharField(),
        ),
    )


def relevance_counts(events):
    counts = dict.fromkeys(RELEVANCE_LABELS, 0)
    counts.update(
        events.order_by()
        .values("viewer_relevance")
        .annotate(total=Count("pk", distinct=True))
        .values_list("viewer_relevance", "total")
    )
    return counts


def _event_status_q(status):
    if status == "unfinished":
        return Q(
            status__in=(Event.Status.OPEN, Event.Status.IN_PROGRESS)
        )
    return Q(status=status) if status else Q()


def filter_event_status(events, status):
    return events.filter(_event_status_q(status))


def filter_viewer_completion(events, user_id, status, personal_status):
    if personal_status is not None:
        events = filter_event_status(events, status)
        if personal_status == "all":
            return events
        return with_viewer_todo_status(events, user_id).filter(
            viewer_todo_status=personal_status,
        )
    if status not in ("unfinished", "done"):
        return filter_event_status(events, status)
    # Older personal clients send one completion filter for all categories.
    own = Q(viewer_relevance="my_todo")
    return with_viewer_todo_status(events, user_id).filter(
        (own & Q(viewer_todo_status=status))
        | (~own & _event_status_q(status)),
    )
