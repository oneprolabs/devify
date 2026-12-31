"""HTTP endpoints for desktop settings and backup lookups."""

import logging

from django.shortcuts import get_object_or_404
from rest_framework.exceptions import ParseError
from rest_framework.parsers import JSONParser
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from spaces.models import Space
from spaces.serializers.desktop_backup import SaveSerializer, ScopeSerializer
from spaces.services import SpacePermissionService
from spaces.services import desktop_config_staging as staging
from spaces.services.desktop_backup import (
    AmbiguousConversation,
    ConfigConflict,
    ConfigSpaceDenied,
    DeviceAuthorizationRequired,
    IdempotencyKeyReused,
    find_conversation,
    find_message_keys,
    save_backup_config,
)

logger = logging.getLogger(__name__)


def _config_response(operation):
    try:
        result = operation()
    except DeviceAuthorizationRequired:
        return Response(
            {"detail": "Device authorization is required."}, status=403
        )
    except ConfigSpaceDenied:
        return Response({"detail": "Space not found."}, status=404)
    except IdempotencyKeyReused:
        return Response({"detail": "IDEMPOTENCY_KEY_REUSED"}, status=409)
    except ConfigConflict as conflict:
        logger.info("desktop_config rejected category=%s", conflict.code)
        return Response(
            {"code": conflict.code, "detail": conflict.code}, status=409
        )
    except staging.UploadNotFound:
        return Response({"detail": "Upload not found."}, status=404)
    except staging.BodyLimit:
        return Response(
            {
                "code": "BODY_LIMIT",
                "detail": "Configuration exceeds 2 MiB.",
            },
            status=413,
        )
    except staging.ConfigTooLarge:
        return Response(
            {
                "code": "CONFIG_TOO_LARGE",
                "detail": "Configuration exceeds total staging limits.",
            },
            status=413,
        )
    except staging.UploadLimit:
        return Response(
            {
                "code": "UPLOAD_LIMIT",
                "detail": "Configuration staging is full.",
                "retry_after": staging.RETRY_AFTER_SECONDS,
            },
            status=429,
            headers={"Retry-After": str(staging.RETRY_AFTER_SECONDS)},
        )
    if result.get("code"):
        return Response(
            {"code": result["code"], "detail": result["code"]}, status=409
        )
    return Response({"data": result})


class DesktopBackupBaseAPIView(APIView):
    permission_classes = [IsAuthenticated]
    # Conversation IDs are opaque keys; never camel-case them.
    parser_classes = [JSONParser]

    @staticmethod
    def _space(request, space_id):
        space = get_object_or_404(Space, pk=space_id)
        if not SpacePermissionService.can_upload(request.user, space):
            raise ConfigSpaceDenied
        return space

    @staticmethod
    def _bound_device(request, device_id):
        bound = (
            request.auth.get("device_id") if request.auth is not None else None
        )
        if bound and bound != device_id:
            raise DeviceAuthorizationRequired

    @classmethod
    def _scope(cls, request, space_id):
        space = cls._space(request, space_id)
        if any(len(items) != 1 for _, items in request.query_params.lists()):
            raise ParseError("Duplicate configuration scope.")
        serializer = ScopeSerializer(data=request.query_params.dict())
        serializer.is_valid(raise_exception=True)
        scope = dict(serializer.validated_data)
        device_id = scope.pop("device_id")
        cls._bound_device(request, device_id)
        return request.user, space, device_id, scope

    @staticmethod
    def _body(request):
        # Check the declared length before buffering a large body and then
        # verify the actual bytes as well (e.g. for chunked input).
        length = request.META.get("CONTENT_LENGTH", "")
        try:
            if length and int(length) > staging.BODY_BYTES:
                raise staging.BodyLimit
        except ValueError:
            raise ParseError("Invalid content length.")
        body = request.body
        if len(body) > staging.BODY_BYTES:
            raise staging.BodyLimit
        logger.info("desktop_config request_body bytes=%s", len(body))
        return body

    @staticmethod
    def _json(body):
        try:
            return staging.strict_json(body.decode("utf-8"))
        except (ValueError, UnicodeError, RecursionError):
            raise ParseError("Invalid configuration JSON.")


class DesktopBackupConfigAPIView(DesktopBackupBaseAPIView):
    def put(self, request, space_id):
        def save():
            space = self._space(request, space_id)
            body = self._body(request)
            serializer = SaveSerializer(data=self._json(body))
            serializer.is_valid(raise_exception=True)
            self._bound_device(request, serializer.validated_data["device_id"])
            return save_backup_config(
                request.user, space, serializer.validated_data
            )

        return _config_response(save)


class DesktopBackupCapabilitiesAPIView(DesktopBackupBaseAPIView):
    def get(self, request, space_id):
        return _config_response(
            lambda: staging.capabilities(*self._scope(request, space_id))
        )


class DesktopBackupUploadAPIView(DesktopBackupBaseAPIView):
    def get(self, request, space_id, mutation_id):
        return _config_response(
            lambda: staging.status(
                *self._scope(request, space_id), mutation_id
            )
        )

    def put(self, request, space_id, mutation_id):
        def start():
            scope = self._scope(request, space_id)
            body = self._body(request)
            return staging.start(
                *scope, mutation_id, self._json(body), len(body)
            )

        return _config_response(start)

    def delete(self, request, space_id, mutation_id):
        return _config_response(
            lambda: staging.cancel(
                *self._scope(request, space_id), mutation_id
            )
        )


class DesktopBackupPartAPIView(DesktopBackupBaseAPIView):
    def put(self, request, space_id, mutation_id, index):
        def put_part():
            scope = self._scope(request, space_id)
            return staging.put_part(
                *scope, mutation_id, index, self._body(request)
            )

        return _config_response(put_part)


class DesktopBackupCommitAPIView(DesktopBackupBaseAPIView):
    def post(self, request, space_id, mutation_id):
        def commit():
            scope = self._scope(request, space_id)
            data = self._json(self._body(request))
            if not isinstance(data, dict) or set(data) != {"sha256"}:
                raise ParseError("Invalid configuration commit.")
            return staging.commit(*scope, mutation_id, data["sha256"])

        return _config_response(commit)


class DesktopMessageKeysAPIView(APIView):
    """Only resolve keys in the bounded batch; never download chat history."""

    permission_classes = [IsAuthenticated]
    parser_classes = [JSONParser]

    def post(self, request, space_id):
        if len(request.body) > 256 * 1024:
            return Response({"detail": "Key query is too large."}, status=413)
        space = get_object_or_404(Space, pk=space_id)
        if not SpacePermissionService.can_upload(request.user, space):
            return Response({"detail": "Space not found."}, status=404)
        data = request.data
        required = {"source_account_id", "queries"}
        if not isinstance(data, dict) or set(data) - {"platform"} != required:
            return Response({"detail": "Invalid key query."}, status=400)
        platform = data.get("platform", "wechat")
        if platform not in ("wechat", "whatsapp"):
            return Response({"detail": "Invalid key platform."}, status=400)
        account = data["source_account_id"]
        queries = data["queries"]
        if (
            not isinstance(account, str)
            or not account
            or len(account) > 255
            or not isinstance(queries, list)
            or len(queries) > 8
        ):
            return Response({"detail": "Invalid key scope."}, status=400)
        result = []
        total = 0
        for query in queries:
            if not isinstance(query, dict) or set(query) != {
                "username",
                "keys",
            }:
                return Response({"detail": "Invalid key query."}, status=400)
            name, keys = query["username"], query["keys"]
            if (
                not isinstance(name, str)
                or not isinstance(keys, list)
                or any(not isinstance(k, str) or len(k) > 255 for k in keys)
            ):
                return Response(
                    {"detail": "Invalid message keys."}, status=400
                )
            total += len(keys)
            if total > 1000:
                return Response(
                    {"detail": "Too many message keys."}, status=400
                )
            try:
                found = find_message_keys(
                    space, account, name, keys, platform=platform
                )
            except AmbiguousConversation:
                return Response(
                    {"detail": "Ambiguous conversation."}, status=409
                )
            result.append({"username": name, "keys": found})
        return Response({"data": {"list": result}})


class DesktopConversationLookupAPIView(APIView):
    """Look up a backup when the opened local records are missing."""

    permission_classes = [IsAuthenticated]

    def get(self, request, space_id):
        space = get_object_or_404(Space, pk=space_id)
        if not SpacePermissionService.can_read(request.user, space):
            return Response({"detail": "Space not found."}, status=404)
        platform = request.query_params.get("platform")
        account = request.query_params.get("source_account_id", "")
        name = request.query_params.get("source_conversation_id", "")
        if (
            platform not in {"wechat", "whatsapp"}
            or not account
            or not name
            or len(account) > 255
            or len(name) > 255
        ):
            return Response({"detail": "Invalid source scope."}, status=400)
        try:
            row = find_conversation(space, platform, account, name)
        except AmbiguousConversation:
            return Response({"detail": "Ambiguous conversation."}, status=409)
        return Response(
            {
                "data": {
                    "conversation": (
                        {"id": row.pk, "title": row.title} if row else None
                    )
                }
            }
        )
