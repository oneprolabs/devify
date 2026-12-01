"""Read filters shared by the event workspace and MCP."""

from django.db.models import Q


def filter_event_text(events, query):
    return (
        events.filter(Q(title__icontains=query) | Q(content__icontains=query))
        if query
        else events
    )
