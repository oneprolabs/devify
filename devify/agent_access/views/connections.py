"""Issue direct MCP credentials and serve the local Markdown setup guide."""

import json

from django.http import HttpResponse, JsonResponse
from django.utils.decorators import method_decorator
from django.views.decorators.cache import never_cache
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.debug import sensitive_variables
from django.views.decorators.http import require_GET, require_POST
from rest_framework import serializers
from rest_framework.response import Response
from rest_framework.views import APIView

from agent_access.models import McpGrant
from agent_access.services import connections
from agent_access.views.oauth import SKILL_FILE, public_origin, resource_url


class IssueConnection(serializers.Serializer):
    direct_token = serializers.BooleanField(default=False)
    space_id = serializers.UUIDField()
    scopes = serializers.ListField(
        child=serializers.ChoiceField(connections.DIRECT_SCOPES),
        allow_empty=False,
        max_length=len(connections.DIRECT_SCOPES),
    )
    days = serializers.ChoiceField(connections.VALIDITY_DAYS)
    client = serializers.ChoiceField(
        connections.DIRECT_KINDS, default=McpGrant.Kind.NATIVE
    )


@method_decorator(never_cache, name="dispatch")
class ConnectionsView(APIView):
    @sensitive_variables("result")
    def post(self, request):
        resource = resource_url(public_origin(request))
        serializer = IssueConnection(data=request.data)
        serializer.is_valid(raise_exception=True)
        args = serializer.validated_data
        result = connections.issue(
            request.user,
            resource,
            space_id=args["space_id"],
            scopes=list(dict.fromkeys(args["scopes"])),
            days=args["days"],
            kind=args["client"],
            direct_token=args["direct_token"],
        )
        if result is None:
            return Response(
                {"detail": "Personal space unavailable."}, status=400
            )
        return Response({"data": result}, status=201)


@csrf_exempt
@never_cache
@require_POST
@sensitive_variables()
def exchange(request):
    resource = resource_url(public_origin(request))
    error = {"error": "invalid_connection_code"}
    if request.GET or request.content_type != "application/json":
        return JsonResponse(error, status=400)
    body = request.read(1025)
    if len(body) > 1024:
        return JsonResponse(error, status=400)
    try:
        data = json.loads(body)
    except (ValueError, UnicodeError):
        return JsonResponse(error, status=400)
    if not isinstance(data, dict) or set(data) != {"code"}:
        return JsonResponse(error, status=400)
    result = connections.exchange(resource, data["code"])
    if result is None:
        return JsonResponse(error, status=400)
    return JsonResponse({"data": result})


@require_GET
def setup(request):
    public_origin(request)
    return HttpResponse(
        SKILL_FILE.with_name("SETUP.md").read_bytes(),
        content_type="text/plain; charset=utf-8",
        headers={"X-Content-Type-Options": "nosniff"},
    )
