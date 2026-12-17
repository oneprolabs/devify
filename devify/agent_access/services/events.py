"""Read event summaries and checked source locations, not chat messages."""

from typing import Literal
from urllib.parse import urlencode, urlsplit
from uuid import UUID

from django.db.models import Exists, OuterRef, Q

from agent_access.services.tools import (
    Keyword,
    Page,
    PageSize,
    ReadError,
    RecordId,
    Timestamp,
    authorized_token,
    bounds,
    date_value,
    paged,
    require_space,
)
from chat_analysis.event_filters import filter_event_text
from chat_analysis.event_relevance_queries import filter_event_status
from chat_analysis.models import (
    Event,
    EventEvidence,
    EventRelation,
    Note,
    NoteEvidence,
)
from chat_domain.models import Conversation


def browser_link(space_id, page, **query):
    resource = urlsplit(authorized_token.get().grant.resource)
    base = f"{resource.scheme}://{resource.netloc}/spaces/{space_id}/{page}"
    return f"{base}?{urlencode(query)}"


def event_row(event):
    return {
        "id": event.pk,
        "title": event.title,
        "status": event.status,
        "resolution_kind": (event.status_resolution or {}).get("kind"),
        "last_activity_at": date_value(event.last_activity_at),
        "source_url": browser_link(event.space_id, "analysis", event=event.pk),
    }


def visible_sources(query, space_id):
    return query.filter(
        message__conversation__space_id=space_id,
        message__orphaned_at__isnull=True,
    )


def list_events(
    space_id: UUID,
    query: Keyword | None = None,
    conversation_id: RecordId | None = None,
    status: Literal[
        "all", "unfinished", "open", "in_progress", "done"
    ] = "all",
    activity_from: Timestamp | None = None,
    activity_before: Timestamp | None = None,
    page: Page = 1,
    page_size: PageSize = 25,
) -> dict:
    """Find existing Devify events by keyword, conversation and status.

    Use for event lookup and filter by last-activity time when requested.
    """
    space, _ = require_space(space_id, "events:read")
    events = filter_event_status(
        Event.objects.filter(space=space), None if status == "all" else status
    )
    events = filter_event_text(events, (query or "").strip())
    if conversation_id is not None:
        if not Conversation.objects.filter(
            pk=conversation_id, space=space
        ).exists():
            raise ReadError("Conversation not found in the selected space.")
        direct = visible_sources(
            EventEvidence.objects.filter(event_id=OuterRef("pk")), space.pk
        )
        linked = visible_sources(
            NoteEvidence.objects.filter(
                note__space=space, note__event_links__event_id=OuterRef("pk")
            ),
            space.pk,
        )
        events = events.filter(
            Exists(direct.filter(message__conversation_id=conversation_id))
            | Exists(linked.filter(message__conversation_id=conversation_id))
        )
    events = bounds(events, "last_activity_at", activity_from, activity_before)
    return paged(
        events.order_by("-last_activity_at", "-id"), page, page_size, event_row
    )


def get_event(space_id: UUID, event_id: RecordId) -> dict:
    """Read an event with recent progress and visible evidence links."""
    space, _ = require_space(space_id, "events:read")
    event = Event.objects.filter(space=space, pk=event_id).first()
    if not event:
        raise ReadError("Event not found in the selected space.")
    sources = NoteEvidence.objects.filter(note_id=OuterRef("pk"))
    visible_notes = (
        Note.objects.filter(space=space, event_links__event=event)
        .filter(
            Exists(visible_sources(sources, space.pk)),
            ~Exists(
                sources.exclude(
                    pk__in=visible_sources(
                        NoteEvidence.objects.all(), space.pk
                    ).values("pk")
                )
            ),
        )
        .order_by("-end_at", "-start_at", "-created_at", "-id")
    )
    relations = (
        EventRelation.objects.filter(
            Q(left_event=event) | Q(right_event=event),
            space=space,
            left_event__space=space,
            right_event__space=space,
            decision=EventRelation.Decision.ACCEPTED,
        )
        .exclude(relation_kind=EventRelation.RelationKind.SEPARATE)
        .select_related("left_event", "right_event")
    )
    evidence = (
        visible_sources(event.evidence.all(), space.pk)
        .values_list(
            "message_id",
            "message__conversation_id",
            "message__conversation__title",
            "message__occurred_at",
        )
        .order_by("-message__occurred_at", "-id")
    )
    return {
        **event_row(event),
        "summary": event.content[:2000],
        "progress": [
            {
                "title": row.title,
                "summary": row.content[:1000],
                "at": date_value(row.end_at or row.start_at or row.created_at),
                "source_url": browser_link(space.pk, "analysis", note=row.pk),
            }
            for row in visible_notes[:5]
        ],
        "related_events": [
            {
                **event_row(
                    row.right_event
                    if row.left_event_id == event.pk
                    else row.left_event
                ),
                "relation": row.relation_kind,
            }
            for row in relations[:10]
        ],
        "evidence": [
            {
                "message_id": message,
                "conversation_id": conversation,
                "conversation_title": title,
                "occurred_at": date_value(at),
                "summary": (
                    "Supporting message in "
                    f"{title or 'the linked conversation'}."
                ),
                "source_url": browser_link(
                    space.pk,
                    "chats",
                    conversation_id=conversation,
                    message_id=message,
                ),
            }
            for message, conversation, title, at in evidence[:20]
        ],
    }
