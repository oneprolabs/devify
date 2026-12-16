"""Only fixed, space-scoped queries may surface data to external agents."""

from contextvars import ContextVar
from datetime import datetime
from typing import Annotated, Literal
from urllib.parse import urlsplit
from uuid import UUID

from django.db.models import Q
from django.urls import reverse
from django.utils.html import strip_tags
from pydantic import Field

from agent_access.services.oauth import granted_spaces
from chat_analysis.event_relevance_queries import (
    filter_event_status,
    with_viewer_todo_status,
)
from chat_analysis.event_todos import viewer_todos
from chat_analysis.models import Event, Report
from chat_analysis.report_services import report_viewer_todos
from threadline.models import EmailMessage
from threadline.services.space_email import space_email_q

authorized_token = ContextVar("agent_access_token")
Page = Annotated[int, Field(ge=1, le=10000)]
PageSize = Annotated[int, Field(ge=1, le=25)]
Timestamp = Annotated[str, Field(max_length=48)]
Keyword = Annotated[str, Field(min_length=1, max_length=200)]
RecordId = Annotated[int, Field(ge=1, le=2**63 - 1)]


class ReadError(Exception):
    """An error safe to show to the requesting agent."""


def require_space(space_id, scope):
    token = authorized_token.get()
    if scope not in token.scopes:
        raise ReadError("This data type has not been authorized.")
    space = granted_spaces(token.grant).filter(pk=space_id).first()
    if space is None:
        raise ReadError("This space is no longer accessible or authorized.")
    return space, token


def source(route, **kwargs):
    endpoint = urlsplit(authorized_token.get().grant.resource)
    return f"{endpoint.scheme}://{endpoint.netloc}" + reverse(
        route, kwargs=kwargs
    )


def date_value(value):
    return value.isoformat() if value is not None else None


def bounds(query, field, start, end):
    def parse(value):
        if value is not None:
            try:
                dt = datetime.fromisoformat(value)
                if dt.utcoffset() is not None:
                    return dt
            except ValueError:
                pass
            raise ReadError("Time filters must be ISO 8601 with a timezone.")
        return None

    since, before = parse(start), parse(end)
    if since and before and since >= before:
        raise ReadError("The start must be earlier than the end.")
    if since:
        query = query.filter(**{f"{field}__gte": since})
    if before:
        query = query.filter(**{f"{field}__lt": before})
    return query


def paged(query, page, page_size, project):
    start = (page - 1) * page_size
    rows = list(query[start : start + page_size + 1])
    return {
        "items": [project(row) for row in rows[:page_size]],
        "next_page": (
            page + 1 if len(rows) > page_size and page < 10000 else None
        ),
        "truncated": len(rows) > page_size and page == 10000,
    }


def bounded_text(value, limit):
    return {"body": value[:limit], "body_truncated": len(value) > limit}


def list_spaces() -> dict:
    """List Devify spaces this connection currently lets you read."""
    token = authorized_token.get()
    items = [
        {"space_id": str(row.pk), "name": row.name}
        for row in granted_spaces(token.grant)
    ]
    if not items:
        raise ReadError(
            "No authorized space is still accessible. Reauthorize in Devify."
        )
    return {"spaces": items, "scopes": token.scopes}


def list_todos(
    space_id: UUID,
    status: Literal[
        "unfinished", "open", "in_progress", "done", "all"
    ] = "unfinished",
    activity_from: Timestamp | None = None,
    activity_before: Timestamp | None = None,
    page: Page = 1,
    page_size: PageSize = 25,
) -> dict:
    """List only chat-derived to-dos assigned to the current user.

    Defaults to unfinished. Use viewer_todo_status and viewer_actions for
    the user's work; status describes the shared event. Time filters use
    event activity (inclusive start, exclusive end).
    Email to-dos are not supported by this MCP server.
    Use this tool by default for to-do requests without a specified source.
    """
    space, token = require_space(space_id, "todos:read")
    user_id = token.grant.user_id
    events = with_viewer_todo_status(
        Event.objects.filter(space=space), user_id,
    ).filter(viewer_todo_status__isnull=False)
    if status in ("unfinished", "done"):
        events = events.filter(viewer_todo_status=status)
    elif status != "all":
        events = filter_event_status(
            events.filter(viewer_todo_status="unfinished"), status,
        )
    events = bounds(events, "last_activity_at", activity_from, activity_before)
    result = paged(
        events.order_by("-last_activity_at", "-id"),
        page,
        page_size,
        lambda row: {
            "id": row.pk,
            "space_id": str(space.pk),
            "title": row.title,
            "status": row.status,
            "viewer_relevance": "my_todo",
            "last_activity_at": date_value(row.last_activity_at),
            "source_url": source("chat-event-detail", event_id=row.pk),
            **bounded_text(row.content, 1200),
        },
    )
    todos = viewer_todos((item["id"] for item in result["items"]), user_id)
    for item in result["items"]:
        item.update(todos.get(item["id"], {}))
    return result


def report_info(row):
    return {
        "id": row.pk,
        "space_id": str(row.space_id),
        "title": row.title,
        "status": row.status,
        "generated_at": date_value(row.generated_at),
        "period_start": date_value(row.period_start),
        "period_end": date_value(row.period_end),
        "source_url": source("chat-report-detail", report_id=row.pk),
    }


def list_reports(
    space_id: UUID, page: Page = 1, page_size: PageSize = 25
) -> dict:
    """List existing Devify reports, including partial results.

    Use for requests to find a previous report. This does not generate one.
    """
    space, _ = require_space(space_id, "reports:read")
    return paged(
        generated_reports(space).defer("body", "content", "snapshot_ref"),
        page,
        page_size,
        report_info,
    )


def generated_reports(space):
    return Report.objects.filter(
        space=space, status__in=(Report.Status.READY, Report.Status.PARTIAL)
    ).order_by("-generated_at", "-id")


def get_report(space_id: UUID, report_id: RecordId) -> dict:
    """Read one already generated report in the same authorized space."""
    space, token = require_space(space_id, "reports:read")
    row = generated_reports(space).filter(pk=report_id).first()
    if row is None:
        raise ReadError("Generated report not found in the selected space.")
    body = (
        strip_tags(row.body)
        if row.body_format == Report.BodyFormat.HTML
        else row.body
    )
    result = {**report_info(row), **bounded_text(body, 24000)}
    if "todos:read" in token.scopes:
        result["viewer_todos"] = report_viewer_todos(row, token.grant.user_id)
    return result


def space_emails(space):
    return (
        EmailMessage.objects.filter(
            space_email_q(space), merged_into__isnull=True
        )
        .distinct()
        .order_by("-received_at", "-id")
    )


def email_info(row, space_id):
    return {
        "id": str(row.uuid),
        "space_id": str(space_id),
        "subject": row.subject,
        "sender": row.sender,
        "received_at": date_value(row.received_at),
        "source_url": source(
            "space-email-detail", space_id=space_id, email_uuid=row.uuid
        ),
    }


def search_email(
    space_id: UUID,
    query: Keyword,
    received_from: Timestamp | None = None,
    received_before: Timestamp | None = None,
    page: Page = 1,
    page_size: PageSize = 25,
) -> dict:
    """Search space emails by subject or sender. Times filter receipt."""
    space, _ = require_space(space_id, "email:read")
    query = query.strip()
    if not query:
        raise ReadError("Provide a subject or sender keyword.")
    emails = (
        space_emails(space)
        .filter(Q(subject__icontains=query) | Q(sender__icontains=query))
        .only("uuid", "subject", "sender", "received_at")
    )
    emails = bounds(emails, "received_at", received_from, received_before)
    return paged(
        emails, page, page_size, lambda row: email_info(row, space.pk)
    )


def get_email(space_id: UUID, email_id: UUID) -> dict:
    """Read one email in the selected space, without attachments."""
    space, _ = require_space(space_id, "email:read")
    row = space_emails(space).filter(uuid=email_id).first()
    if row is None:
        raise ReadError("Email not found in the selected space.")
    return {
        **email_info(row, space.pk),
        **bounded_text(
            row.text_content or strip_tags(row.html_content), 16000
        ),
    }
