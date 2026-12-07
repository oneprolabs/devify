"""Codex OAuth policy and persistence for OAuthlib's code/refresh grants."""

import base64
import hashlib
import re
import secrets
from datetime import timedelta
from types import SimpleNamespace
from urllib.parse import urlsplit

from django.contrib.auth import get_user_model
from django.db import transaction
from django.db.models import Q
from django.utils import timezone
from oauthlib.oauth2 import RequestValidator, WebApplicationServer
from oauthlib.oauth2.rfc6749 import errors

from agent_access.models import McpAuthorizationCode, McpGrant, McpToken
from spaces.models import Space, SpaceMembership

CLIENT_ID = "devify-codex"
SCOPES = ("todos:read", "reports:read", "events:read")
TOKEN_FORMAT = re.compile(r"[A-Za-z0-9_-]{43}")
CALLBACK = re.compile(
    r"http://127\.0\.0\.1:[0-9]{1,5}/callback(?:/([A-Za-z0-9_-]{12}))?"
)
CHALLENGE = re.compile(r"[A-Za-z0-9_-]{43}")
VERIFIER = re.compile(r"[A-Za-z0-9._~-]{43,128}")
ACCESS_SECONDS = 3600


def digest(value):
    return hashlib.sha256(value.encode()).hexdigest()


def callback_id(resource):
    raw = hashlib.sha256(resource.encode()).digest()
    return base64.urlsafe_b64encode(raw)[:12].decode()


def random_token(_request):
    return secrets.token_urlsafe(32)


def personal_spaces(user_id):
    return Space.objects.filter(
        personal_owner_id=user_id,
        kind=Space.Kind.PERSONAL,
        status=Space.Status.ACTIVE,
        memberships__user_id=user_id,
        memberships__status=SpaceMembership.Status.ACTIVE,
    )


def granted_spaces(grant):
    return personal_spaces(grant.user_id).filter(mcpgrant=grant)


def current_grant(user, resource):
    return (
        McpGrant.objects.filter(
            user=user,
            resource=resource,
            kind=McpGrant.Kind.OAUTH,
            revoked_at__isnull=True,
        )
        .order_by("-id")
        .first()
    )


@transaction.atomic
def consent(user, resource, scopes, space_id):
    # Serialize replacements so old tokens cannot retain withdrawn permissions.
    get_user_model().objects.select_for_update().get(pk=user.pk)
    space = personal_spaces(user.pk).filter(pk=space_id).first()
    if space is None:
        raise ValueError("The personal space is unavailable or changed.")
    McpGrant.objects.filter(
        user=user,
        resource=resource,
        kind=McpGrant.Kind.OAUTH,
        revoked_at__isnull=True,
    ).update(revoked_at=timezone.now())
    grant = McpGrant.objects.create(
        user=user, resource=resource, scopes=scopes
    )
    grant.spaces.add(space)
    return grant


def authenticate_access(value, resource):
    if not TOKEN_FORMAT.fullmatch(value):
        return None
    return (
        McpToken.objects.select_related("grant")
        .filter(
            Q(access_expires_at__gt=timezone.now())
            | Q(
                access_expires_at__isnull=True,
                grant__expires_at__isnull=True,
                grant__kind__in=(
                    McpGrant.Kind.NATIVE,
                    McpGrant.Kind.WORKBUDDY,
                ),
            ),
            access_digest=digest(value),
            rotated_at__isnull=True,
            grant__revoked_at__isnull=True,
            grant__resource=resource,
            grant__kind__in=McpGrant.Kind.values,
            grant__user__is_active=True,
        )
        .first()
    )


class CodexValidator(RequestValidator):
    def validate_client_id(self, client_id, request):
        return client_id == CLIENT_ID

    def authenticate_client_id(self, client_id, request):
        if not self.validate_client_id(client_id, request):
            return False
        request.client = SimpleNamespace(client_id=client_id)
        return True

    def client_authentication_required(self, request):
        return False

    def validate_redirect_uri(self, client_id, redirect_uri, request):
        match = CALLBACK.fullmatch(redirect_uri)
        if not match:
            return False
        try:
            if not urlsplit(redirect_uri).port:
                return False
        except ValueError:
            return False
        # Older Codex clients namespace the callback by the MCP resource URL.
        return match[1] in (None, callback_id(request.resource))

    def get_default_redirect_uri(self, client_id, request):
        return None

    def validate_response_type(
        self, client_id, response_type, client, request
    ):
        return response_type == "code"

    def is_pkce_required(self, client_id, request):
        return True

    def validate_scopes(self, client_id, scopes, client, request):
        return bool(scopes) and set(scopes) <= set(SCOPES)

    def get_default_scopes(self, client_id, request):
        return list(SCOPES)

    def save_authorization_code(self, client_id, code, request):
        now = timezone.now()
        McpAuthorizationCode.objects.filter(
            grant=request.grant, expires_at__lte=now
        ).delete()
        McpAuthorizationCode.objects.create(
            grant=request.grant,
            digest=digest(code["code"]),
            redirect_uri=request.redirect_uri,
            challenge=request.code_challenge,
            scopes=request.scopes,
            expires_at=now + timedelta(minutes=2),
        )

    def validate_grant_type(self, client_id, grant_type, client, request):
        return grant_type in {"authorization_code", "refresh_token"}

    def _locked_credential(self, records, request):
        grant_id = records.values_list("grant_id", flat=True).first()
        grant = (
            McpGrant.objects.select_for_update()
            .filter(
                pk=grant_id,
                resource=request.resource,
                kind=McpGrant.Kind.OAUTH,
                revoked_at__isnull=True,
            )
            .first()
        )
        if (
            not grant
            or not grant.user.is_active
            or not granted_spaces(grant).exists()
        ):
            return None
        record = records.select_for_update().first()
        if record:
            request.grant = grant
            request.user = grant.user
        return record

    def validate_code(self, client_id, code, client, request):
        record = self._locked_credential(
            McpAuthorizationCode.objects.filter(
                digest=digest(code), expires_at__gt=timezone.now()
            ),
            request,
        )
        if not record:
            return False
        request.code_record = record
        request.scopes = record.scopes
        return True

    def get_code_challenge(self, code, request):
        return request.code_record.challenge

    def get_code_challenge_method(self, code, request):
        return "S256"

    def confirm_redirect_uri(
        self, client_id, code, redirect_uri, client, request
    ):
        return redirect_uri == request.code_record.redirect_uri

    def invalidate_authorization_code(self, client_id, code, request):
        request.code_record.delete()

    def validate_refresh_token(self, refresh_token, client, request):
        record = self._locked_credential(
            McpToken.objects.filter(
                refresh_digest=digest(refresh_token),
                refresh_expires_at__gt=timezone.now(),
            ),
            request,
        )
        if not record:
            return False
        if record.rotated_at:
            McpToken.objects.filter(family=record.family).delete()
            return False
        request.refresh_record = record
        return True

    def get_original_scopes(self, refresh_token, request):
        return request.refresh_record.scopes

    def is_within_original_scope(self, scopes, refresh_token, request):
        return False

    def rotate_refresh_token(self, request):
        return True

    def save_bearer_token(self, token, request):
        now = timezone.now()
        McpToken.objects.filter(
            grant=request.grant, refresh_expires_at__lte=now
        ).delete()
        previous = getattr(request, "refresh_record", None)
        duration = {"refresh_expires_at": now + timedelta(days=30)}
        if previous:
            previous.rotated_at = now
            previous.save(update_fields=["rotated_at"])
            duration = {
                "family": previous.family,
                "refresh_expires_at": previous.refresh_expires_at,
            }
        McpToken.objects.create(
            grant=request.grant,
            access_digest=digest(token["access_token"]),
            refresh_digest=digest(token["refresh_token"]),
            scopes=request.scopes,
            access_expires_at=now + timedelta(seconds=ACCESS_SECONDS),
            **duration,
        )


def validate_auth_parameters(request):
    if (
        request.code_challenge_method != "S256"
        or not CHALLENGE.fullmatch(request.code_challenge or "")
        or not request.state
        or len(request.state) > 512
    ):
        raise errors.InvalidRequestError(
            description="State and S256 PKCE are required.", request=request
        )
    return {}


def validate_verifier(request):
    if not VERIFIER.fullmatch(request.code_verifier or ""):
        raise errors.InvalidRequestError(
            description="A valid PKCE verifier is required.", request=request
        )


server = WebApplicationServer(
    CodexValidator(),
    token_generator=random_token,
    refresh_token_generator=random_token,
    token_expires_in=ACCESS_SECONDS,
)
server.auth_grant.custom_validators.pre_auth.append(validate_auth_parameters)
server.auth_grant.custom_validators.pre_token.append(validate_verifier)
