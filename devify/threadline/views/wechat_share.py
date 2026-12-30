"""Authenticated multipart import without changing the legacy JSON contract."""

from django.core.files.uploadhandler import TemporaryFileUploadHandler
from drf_spectacular.utils import extend_schema, inline_serializer
from rest_framework import serializers
from rest_framework.parsers import MultiPartParser
from rest_framework.response import Response

from threadline.services.wechat_share import (
    MAX_TOTAL,
    ShareError,
    receive_share,
)

from .base import BaseAPIView

MAX_HTTP_BODY = MAX_TOTAL + 1024 * 1024


class WeChatShareAPIView(BaseAPIView):
    parser_classes = [MultiPartParser]

    @extend_schema(
        operation_id="threadlines_wechat_share",
        summary="Import an explicit personal WeChat share",
        request=inline_serializer(
            "WeChatShareRequest",
            fields={
                "text_content": serializers.CharField(allow_blank=True),
                "idempotency_key": serializers.CharField(max_length=64),
                "images": serializers.ListField(
                    child=serializers.FileField(), required=False
                ),
            },
        ),
        responses={
            201: inline_serializer(
                "WeChatShareResponse",
                fields={
                    "code": serializers.IntegerField(),
                    "message": serializers.CharField(),
                    "data": inline_serializer(
                        "WeChatShareReceipt",
                        fields={
                            "uuid": serializers.UUIDField(),
                            "status": serializers.CharField(),
                            "user_id": serializers.IntegerField(),
                            "message_id": serializers.CharField(),
                            "source": serializers.CharField(),
                            "content_fingerprint": serializers.CharField(),
                            "attachment_count": serializers.IntegerField(),
                        },
                    ),
                },
            ),
        },
    )
    def post(self, request):
        try:
            # Bound multipart overhead before Django parses or spools uploads.
            try:
                length = int(request.META.get("CONTENT_LENGTH") or 0)
            except (TypeError, ValueError):
                length = 0
            if length <= 0:
                raise ShareError("invalid_share", "Content-Length required.")
            if length > MAX_HTTP_BODY:
                raise ShareError(
                    "invalid_share",
                    "Share request exceeds the size limit.",
                    413,
                )
            # This import is bounded but can contain several large images.
            # Spool files rather than using the global 100 MiB memory handler.
            request._request.upload_handlers = [
                TemporaryFileUploadHandler(request._request)
            ]
            # request.data combines text fields and uploaded parts. Reject
            # unsupported file sections rather than accepting a partial share.
            fields = request.data
            if (
                len(fields.getlist("text_content")) != 1
                or len(fields.getlist("idempotency_key")) != 1
                or set(request.FILES) - {"images"}
                or len(fields.getlist("images"))
                != len(request.FILES.getlist("images"))
            ):
                raise ShareError("invalid_share", "Invalid share fields.")
            data, created = receive_share(
                request.user,
                fields.get("text_content"),
                fields.get("idempotency_key"),
                request.FILES.getlist("images"),
            )
        except ShareError as exc:
            return Response(
                {
                    "code": exc.status,
                    "message": str(exc),
                    "error_code": exc.code,
                    "data": None,
                },
                status=exc.status,
            )
        code = 201 if created else 200
        return Response(
            {"code": code, "message": "WeChat share accepted", "data": data},
            status=code,
        )
