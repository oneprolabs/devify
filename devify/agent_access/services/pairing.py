"""Issue and redeem a one-time code for one personal-space grant."""

from datetime import timedelta
from secrets import token_urlsafe

from django.db import transaction
from django.utils import timezone

from agent_access.models import McpConnectionCode, McpGrant, McpToken
from agent_access.services.oauth import (
    SCOPES,
    TOKEN_FORMAT,
    digest,
    granted_spaces,
    personal_spaces,
)

PAIRING_SCOPES = (*SCOPES, "events:read")
VALIDITY_DAYS = (7, 30, 90)


@transaction.atomic
def issue(user, resource, space_id, scopes, days):
    space = personal_spaces(user.pk).filter(pk=space_id).first()
    if space is None:
        return None
    now = timezone.now()
    grant = McpGrant.objects.create(
        kind=McpGrant.Kind.PAIRED,
        user=user,
        resource=resource,
        scopes=scopes,
        expires_at=now + timedelta(days=days),
    )
    grant.spaces.add(space)
    code = token_urlsafe(32)
    record = McpConnectionCode.objects.create(
        grant=grant,
        digest=digest(code),
        expires_at=now + timedelta(minutes=5),
    )
    return grant, record, code


@transaction.atomic
def redeem(resource, code):
    if not isinstance(code, str) or not TOKEN_FORMAT.fullmatch(code):
        return None
    records = McpConnectionCode.objects.filter(digest=digest(code))
    grant_id = records.values_list("grant_id", flat=True).first()
    # Lock in the same order as revoke; the second exchange sees used_at.
    grant = (
        McpGrant.objects.select_for_update()
        .filter(
            pk=grant_id,
            kind=McpGrant.Kind.PAIRED,
            resource=resource,
            revoked_at__isnull=True,
            user__is_active=True,
        )
        .first()
    )
    now = timezone.now()
    if (
        not grant
        or grant.expires_at <= now
        or not granted_spaces(grant).exists()
    ):
        return None
    if not records.filter(used_at__isnull=True, expires_at__gt=now).update(
        used_at=now
    ):
        return None
    access = token_urlsafe(32)
    McpToken.objects.create(
        grant=grant,
        access_digest=digest(access),
        scopes=grant.scopes,
        access_expires_at=grant.expires_at,
        refresh_expires_at=grant.expires_at,
    )
    return grant, access
