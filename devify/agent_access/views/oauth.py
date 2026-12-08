"""Public OAuth discovery and the existing Devify web login/consent bridge."""

import re
from datetime import timedelta
from pathlib import Path
from urllib.parse import parse_qs, urlencode, urlsplit

from django.conf import settings
from django.core import signing
from django.db import transaction
from django.db.models import Exists, OuterRef, Q
from django.http import (
    Http404,
    HttpResponse,
    HttpResponseRedirect,
    JsonResponse,
)
from django.urls import reverse
from django.utils import timezone
from django.utils.decorators import method_decorator
from django.views.decorators.cache import never_cache
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.http import require_GET, require_POST
from oauthlib.common import add_params_to_uri
from oauthlib.oauth2.rfc6749 import errors
from rest_framework import serializers
from rest_framework.response import Response
from rest_framework.views import APIView

from agent_access.models import McpAuthorizationCode, McpGrant, McpToken
from agent_access.services.connections import DIRECT_KINDS, VALIDITY_DAYS
from agent_access.services.oauth import (
    CLIENT_ID,
    SCOPES,
    consent,
    current_grant,
    digest,
    granted_spaces,
    personal_spaces,
    server,
)

REQUEST_SALT = "agent_access.oauth_request"
COMPLETION_SALT = "agent_access.oauth_completion"
AUTH_FIELDS = {
    "response_type",
    "client_id",
    "redirect_uri",
    "scope",
    "state",
    "code_challenge",
    "code_challenge_method",
    "resource",
}
SKILL_FILE = (
    Path(__file__).resolve().parents[1] / "skills/aimychats-cloud/SKILL.md"
)


def public_origin(request):
    """Return the public origin, recovering HTTPS from a same-host proxy."""
    origin = settings.DEVIFY_MCP_ORIGIN
    if origin is None:
        origin = settings.FRONTEND_URL
    origin = origin.strip().rstrip("/")
    try:
        parsed = urlsplit(origin)
        seen = _request_origin(request, parsed)
        loopback = parsed.hostname in {"127.0.0.1", "localhost", "::1"}
        https = parsed.scheme == "https" or (
            parsed.scheme == "http" and loopback
        )
        if (
            not parsed.hostname
            or parsed.username is not None
            or parsed.path
            or parsed.query
            or parsed.fragment
            or not https
            or seen != origin
        ):
            raise Http404
    except ValueError as exc:
        raise Http404 from exc
    return origin


def _request_origin(request, parsed):
    seen = request.build_absolute_uri("/").rstrip("/")
    same_host = parsed.netloc.lower() == request.get_host().lower()
    if not request.is_secure() and parsed.scheme == "https" and same_host:
        return f"https://{parsed.netloc}"
    return seen


def url(origin, name):
    return origin + reverse(name)


def resource_url(origin):
    return url(origin, "agent-mcp")


def distribution_url(origin, route, filename):
    revision = settings.DEVIFY_RELEASE_SHA
    if not re.fullmatch(r"[0-9a-f]{40}", revision):
        return url(origin, route)
    return (
        f"https://raw.githubusercontent.com/oneprolabs/devify/{revision}/"
        f"devify/agent_access/skills/aimychats-cloud/{filename}"
    )


@require_GET
def protected_resource(request):
    origin = public_origin(request)
    return JsonResponse(
        {
            "resource": resource_url(origin),
            "authorization_servers": [origin],
            "scopes_supported": SCOPES,
            "bearer_methods_supported": ["header"],
        }
    )


@require_GET
def authorization_metadata(request):
    origin = public_origin(request)
    return JsonResponse(
        {
            "issuer": origin,
            "authorization_endpoint": url(origin, "agent-authorization"),
            "token_endpoint": url(origin, "agent-token"),
            "response_types_supported": ["code"],
            "grant_types_supported": ["authorization_code", "refresh_token"],
            "code_challenge_methods_supported": ["S256"],
            "token_endpoint_auth_methods_supported": ["none"],
            "authorization_response_iss_parameter_supported": True,
            "scopes_supported": SCOPES,
        }
    )


def auth_request(origin, query):
    return server.validate_authorization_request(
        f"{url(origin, 'agent-authorization')}?{query}"
    )


def valid_parameters(params, resource):
    # RFC 8707 allows repeated resource parameters; only our audience is valid.
    return all(
        (
            all(value == resource for value in values)
            if key == "resource"
            else len(values) == 1
        )
        for key, values in params.lists()
    )


@never_cache
@require_GET
def authorize(request):
    origin = public_origin(request)
    args = request.GET
    resource = resource_url(origin)
    if (
        len(request.META.get("QUERY_STRING", "")) > 2200
        or not set(args) <= AUTH_FIELDS
        or not valid_parameters(args, resource)
    ):
        return JsonResponse({"error": "invalid_request"}, status=400)
    args = args.copy()
    args["resource"] = resource
    query = args.urlencode()
    try:
        auth_request(origin, query)
    except errors.OAuth2Error as exc:
        return JsonResponse(dict(exc.twotuples), status=400)
    pending = signing.dumps([origin, query], salt=REQUEST_SALT)
    response = HttpResponseRedirect(
        f"/auth/agent/authorize?{urlencode({'request': pending})}"
    )
    response["Referrer-Policy"] = "no-referrer"
    return response


@csrf_exempt
@never_cache
@require_POST
def exchange_token(request):
    origin = public_origin(request)
    resource = resource_url(origin)
    if (
        request.content_type != "application/x-www-form-urlencoded"
        or len(request.body) > 4096
        or request.headers.get("Authorization")
    ):
        return JsonResponse({"error": "invalid_request"}, status=400)
    params = request.POST.copy()
    if request.GET or not valid_parameters(params, resource):
        return JsonResponse({"error": "invalid_target"}, status=400)
    params["resource"] = resource
    with transaction.atomic():
        headers, body, status = server.create_token_response(
            url(origin, "agent-token"), body=params.urlencode()
        )
    return HttpResponse(body, status=status, headers=headers)


class ConsentDecision(serializers.Serializer):
    request = serializers.CharField(max_length=4000)
    allow = serializers.BooleanField()
    space_id = serializers.UUIDField(required=False)


def pending_authorization(origin, value):
    if not value or len(value) > 4000:
        return None
    try:
        issuer, query = signing.loads(value, salt=REQUEST_SALT, max_age=900)
        if issuer == origin:
            scopes, params = auth_request(origin, query)
            return query, scopes, params
    except (signing.BadSignature, errors.OAuth2Error):
        return None
    return None


def finish(origin, query, scopes, grant):
    headers, _body, status = server.create_authorization_response(
        f"{url(origin, 'agent-authorization')}?{query}",
        scopes=scopes,
        credentials={"grant": grant, "user": grant.user},
    )
    if status != 302:
        return Response(
            {"detail": "Could not issue authorization."}, status=500
        )
    callback = add_params_to_uri(headers["Location"], [("iss", origin)])
    code = parse_qs(urlsplit(callback).query)["code"][0]
    completion = signing.dumps(
        [origin, grant.pk, digest(code)], salt=COMPLETION_SALT
    )
    return Response(
        {"data": {"redirect_url": callback, "completion": completion}}
    )


def authorization_completed(request, origin, receipt):
    if not receipt or len(receipt) > 1024:
        return Response(status=400)
    try:
        issuer, grant_id, code_digest = signing.loads(
            receipt, salt=COMPLETION_SALT, max_age=60
        )
    except signing.BadSignature:
        return Response(status=400)
    grant = McpGrant.objects.filter(
        pk=grant_id,
        user=request.user,
        resource=resource_url(origin),
        kind=McpGrant.Kind.OAUTH,
        revoked_at__isnull=True,
    )
    if issuer != origin or not grant.exists():
        return Response(status=400)
    pending = McpAuthorizationCode.objects.filter(
        grant_id=grant_id, digest=code_digest
    ).exists()
    return Response({"data": {"completed": not pending}})


def spaces_data(spaces):
    return [{"id": str(space.id), "name": space.name} for space in spaces]


def can_reuse(grant, scopes):
    return bool(
        grant
        and set(scopes) <= set(grant.scopes)
        and granted_spaces(grant).exists()
    )


@method_decorator(never_cache, name="dispatch")
class ConsentView(APIView):
    def get(self, request):
        origin = public_origin(request)
        receipt = request.query_params.get("completion")
        if receipt is not None:
            return authorization_completed(request, origin, receipt)
        pending = pending_authorization(
            origin, request.query_params.get("request")
        )
        if pending is None:
            return Response(
                {"detail": "Authorization request expired or invalid."},
                status=400,
            )
        _query, scopes, _params = pending
        grant = current_grant(request.user, resource_url(origin))
        space = personal_spaces(request.user.pk).first()
        return Response(
            {
                "data": {
                    "reuse": can_reuse(grant, scopes),
                    "space": spaces_data([space])[0] if space else None,
                    "scopes": scopes,
                }
            }
        )

    @transaction.atomic
    def post(self, request):
        origin = public_origin(request)
        resource = resource_url(origin)
        if isinstance(request.data, dict) and set(request.data) - {
            "request",
            "allow",
            "space_id",
        }:
            return Response({"detail": "Unknown consent field."}, status=400)
        decision = ConsentDecision(data=request.data)
        decision.is_valid(raise_exception=True)
        data = decision.validated_data
        pending = pending_authorization(origin, data["request"])
        if pending is None:
            return Response(
                {"detail": "Authorization request expired or invalid."},
                status=400,
            )
        query, requested, params = pending
        if not data["allow"]:
            denied = errors.AccessDeniedError(state=params["state"])
            callback = add_params_to_uri(
                denied.in_uri(params["redirect_uri"]), [("iss", origin)]
            )
            return Response({"data": {"redirect_url": callback}})
        if "space_id" not in data:
            grant = current_grant(request.user, resource)
            if not can_reuse(grant, requested):
                return Response({"detail": "Consent is required."}, status=409)
        else:
            try:
                grant = consent(
                    request.user, resource, requested, data["space_id"]
                )
            except ValueError as exc:
                return Response({"detail": str(exc)}, status=400)
        return finish(origin, query, requested, grant)


@method_decorator(never_cache, name="dispatch")
class IntegrationView(APIView):
    def get(self, request):
        try:
            origin = public_origin(request)
        except Http404:
            return Response({"data": {"enabled": False}})
        resource = resource_url(origin)
        grant = current_grant(request.user, resource)
        now = timezone.now()
        direct_connections = (
            McpGrant.objects.filter(
                Q(expires_at__gt=now)
                | Q(expires_at__isnull=True)
                | Q(Exists(McpToken.objects.filter(grant_id=OuterRef("pk")))),
                resource=resource,
                user=request.user,
                kind__in=DIRECT_KINDS,
                revoked_at__isnull=True,
            )
            .select_related("mcpconnectioncode")
            .order_by("-id")
        )
        connections = []
        for item in direct_connections:
            code = getattr(item, "mcpconnectioncode", None)
            pending = code is not None and code.used_at is None
            if pending and code.expires_at <= now:
                continue
            expired = item.expires_at is not None and item.expires_at <= now
            state = "pending" if pending else "unverified"
            if expired:
                state = "expired"
            elif item.verified_at:
                state = "connected"
            days = (
                round((item.expires_at - item.created_at) / timedelta(days=1))
                if item.expires_at is not None
                else 0
            )
            connections.append(
                {
                    "id": item.pk,
                    "client_name": item.get_kind_display(),
                    "expires_at": item.expires_at,
                    "days": days if days in VALIDITY_DAYS else 30,
                    "spaces": spaces_data(granted_spaces(item)),
                    "scopes": item.scopes,
                    "state": state,
                }
            )
        oauth_expires_at = (
            grant.mcptoken_set.filter(rotated_at__isnull=True)
            .order_by("-refresh_expires_at")
            .values_list("refresh_expires_at", flat=True)
            .first()
            if grant else None
        )
        return Response(
            {
                "data": {
                    "enabled": True,
                    "skill_url": url(origin, "agent-skill"),
                    "setup_url": distribution_url(
                        origin, "agent-setup", "SETUP.md"
                    ),
                    "setup_skill_url": distribution_url(
                        origin, "agent-skill", "SKILL.md"
                    ),
                    "mcp_url": resource,
                    "exchange_url": url(origin, "agent-connection-exchange"),
                    "workbuddy_url": (
                        url(origin, "agent-workbuddy")
                        if origin.startswith("https://")
                        else None
                    ),
                    "client_id": CLIENT_ID,
                    "personal_space": next(
                        iter(spaces_data(personal_spaces(request.user.pk))),
                        None,
                    ),
                    "connections": connections,
                    "grant": (
                        None
                        if grant is None
                        else {
                            "id": grant.pk,
                            "client_name": "Codex",
                            "spaces": spaces_data(granted_spaces(grant)),
                            "scopes": grant.scopes,
                            "expires_at": oauth_expires_at,
                            "state": (
                                "oauth_expired"
                                if oauth_expires_at and oauth_expires_at <= now
                                else "oauth"
                            ),
                        }
                    ),
                }
            }
        )


class GrantView(APIView):
    def delete(self, request, grant_id):
        origin = public_origin(request)
        count = McpGrant.objects.filter(
            pk=grant_id,
            user=request.user,
            resource=resource_url(origin),
            revoked_at__isnull=True,
        ).update(revoked_at=timezone.now())
        if not count:
            raise Http404
        return Response(status=204)


@require_GET
def skill(request):
    public_origin(request)
    return HttpResponse(
        SKILL_FILE.read_text(encoding="utf-8"),
        content_type="text/markdown; charset=utf-8",
    )
