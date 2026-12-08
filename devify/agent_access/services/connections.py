"""Issue and verify scoped credentials for direct MCP connections."""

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

DIRECT_KINDS = (McpGrant.Kind.NATIVE, McpGrant.Kind.WORKBUDDY)
DIRECT_SCOPES = SCOPES
VALIDITY_DAYS = (7, 30, 90, 0)


@transaction.atomic
def issue(user, resource, space_id, scopes, days, kind, direct_token=False):
    space = personal_spaces(user.pk).filter(pk=space_id).first()
    if space is None:
        return None
    now = timezone.now()
    grant = McpGrant.objects.create(
        kind=kind,
        user=user,
        resource=resource,
        scopes=scopes,
        expires_at=now + timedelta(days=days) if days else None,
    )
    grant.spaces.add(space)
    result = {"id": grant.pk, "expires_at": grant.expires_at}
    if direct_token or kind == McpGrant.Kind.WORKBUDDY:
        result["access_token"] = issue_token(grant)
    else:
        code = token_urlsafe(32)
        record = McpConnectionCode.objects.create(
            grant=grant,
            digest=digest(code),
            expires_at=now + timedelta(minutes=5),
        )
        result.update(code=code, code_expires_at=record.expires_at)
    return result


def exchange(resource, code):
    if not isinstance(code, str) or not TOKEN_FORMAT.fullmatch(code):
        return None
    with transaction.atomic():
        records = McpConnectionCode.objects.filter(digest=digest(code))
        grant_id = records.values_list("grant_id", flat=True).first()
        # Lock the same row as revocation before spending the code.
        grant = (
            McpGrant.objects.select_for_update()
            .filter(
                pk=grant_id,
                kind=McpGrant.Kind.NATIVE,
                resource=resource,
                revoked_at__isnull=True,
                user__is_active=True,
            )
            .first()
        )
        now = timezone.now()
        if (
            not grant
            or (grant.expires_at is not None and grant.expires_at <= now)
            or not granted_spaces(grant).exists()
        ):
            return None
        if not records.filter(used_at__isnull=True, expires_at__gt=now).update(
            used_at=now
        ):
            return None
        return {
            "access_token": issue_token(grant),
            "expires_at": grant.expires_at,
        }


def issue_token(grant):
    credential = token_urlsafe(32)
    McpToken.objects.create(
        grant=grant,
        access_digest=digest(credential),
        scopes=grant.scopes,
        access_expires_at=grant.expires_at,
        refresh_expires_at=grant.expires_at,
    )
    return credential


def is_expired_token(value, resource):
    """Identify an expired direct token for the same resource."""
    return TOKEN_FORMAT.fullmatch(value) is not None and (
        McpToken.objects.filter(
            access_digest=digest(value),
            access_expires_at__lte=timezone.now(),
            rotated_at__isnull=True,
            grant__resource=resource,
            grant__kind__in=DIRECT_KINDS,
            grant__revoked_at__isnull=True,
            grant__user__is_active=True,
        ).exists()
    )


async def record_direct_read(grant):
    if grant.kind in DIRECT_KINDS and grant.verified_at is None:
        await McpGrant.objects.filter(
            pk=grant.pk, verified_at__isnull=True, revoked_at__isnull=True
        ).aupdate(verified_at=timezone.now())
