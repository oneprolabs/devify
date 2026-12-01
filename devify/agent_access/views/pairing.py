"""HTTP entry points; secrets travel in request bodies, never URLs."""

import json

from django.http import HttpResponse, JsonResponse
from django.utils import timezone
from django.utils.decorators import method_decorator
from django.views.decorators.cache import never_cache
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.debug import sensitive_variables
from django.views.decorators.http import require_GET, require_POST
from rest_framework import serializers
from rest_framework.response import Response
from rest_framework.views import APIView

from agent_access.models import McpGrant
from agent_access.services import pairing
from agent_access.services.oauth import authenticate_access, granted_spaces
from agent_access.views.oauth import SKILL_FILE, public_origin, resource_url


class IssueConnection(serializers.Serializer):
    space_id = serializers.UUIDField()
    scopes = serializers.ListField(
        child=serializers.ChoiceField(pairing.PAIRING_SCOPES),
        allow_empty=False,
        max_length=len(pairing.PAIRING_SCOPES),
    )
    days = serializers.ChoiceField(pairing.VALIDITY_DAYS)


@method_decorator(never_cache, name="dispatch")
class ConnectionsView(APIView):
    @sensitive_variables("result", "code")
    def post(self, request):
        resource = resource_url(public_origin(request))
        serializer = IssueConnection(data=request.data)
        serializer.is_valid(raise_exception=True)
        args = serializer.validated_data
        args["scopes"] = list(dict.fromkeys(args["scopes"]))
        result = pairing.issue(request.user, resource, **args)
        if result is None:
            return Response(
                {"detail": "Personal space unavailable."}, status=400
            )
        grant, record, code = result
        return Response(
            {
                "data": {
                    "id": grant.pk,
                    "code": code,
                    "code_expires_at": record.expires_at,
                    "expires_at": grant.expires_at,
                }
            },
            status=201,
        )


@csrf_exempt
@never_cache
@require_POST
@sensitive_variables()
def exchange_connection(request):
    resource = resource_url(public_origin(request))
    failure = {
        "error": "invalid_connection_code",
        "detail": (
            "The code expired, was used or was revoked. "
            "Generate a new code in Devify."
        ),
    }
    if request.GET or request.content_type != "application/json":
        return JsonResponse(failure, status=400)
    payload = request.read(1025)
    if len(payload) > 1024:
        return JsonResponse(failure, status=400)
    try:
        data = json.loads(payload)
    except (ValueError, UnicodeError):
        return JsonResponse(failure, status=400)
    if not isinstance(data, dict) or set(data) != {"code"}:
        return JsonResponse(failure, status=400)
    result = pairing.redeem(resource, data["code"])
    if result is None:
        return JsonResponse(failure, status=400)
    grant, access = result
    return JsonResponse(
        {
            "data": {
                "access_token": access,
                "expires_at": grant.expires_at,
            }
        }
    )


@csrf_exempt
@never_cache
@require_POST
@sensitive_variables()
def verify_connection(request):
    resource = resource_url(public_origin(request))
    scheme, _, credential = request.headers.get("Authorization", "").partition(
        " "
    )
    token = (
        authenticate_access(credential, resource)
        if scheme.lower() == "bearer"
        else None
    )
    if (
        not token
        or token.grant.kind != McpGrant.Kind.PAIRED
        or not granted_spaces(token.grant).exists()
    ):
        return HttpResponse(status=401)
    count = McpGrant.objects.filter(
        pk=token.grant_id, revoked_at__isnull=True
    ).update(verified_at=timezone.now())
    return HttpResponse(status=204 if count else 401)


@require_GET
def installer(request):
    public_origin(request)
    return HttpResponse(
        SKILL_FILE.with_name("install.py").read_bytes(),
        content_type="text/plain; charset=utf-8",
        headers={"X-Content-Type-Options": "nosniff"},
    )
