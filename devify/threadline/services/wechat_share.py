"""Validate and durably receive a user-confirmed WeChat share."""

import hashlib
import hmac
import logging
import re
import shutil
import tempfile
import time
import warnings
from pathlib import Path
from uuid import uuid4

from django.conf import settings
from django.contrib.auth.models import User
from django.db import transaction
from django.utils import timezone
from PIL import Image

from billing.services.subscription_service import SubscriptionService
from threadline.models import EmailMessage, WeChatShareReceipt
from threadline.services.merge_workflow import enqueue_merge_workflow
from threadline.services.processing_control import is_processing_paused
from threadline.utils.email.service import EmailSaveService

logger = logging.getLogger(__name__)
SOURCE = "wechat_share"
SYNTHETIC_ADDRESS = "wechat-share@import.invalid"
MAX_TEXT = 1024 * 1024
MAX_IMAGE = 8 * 1024 * 1024
MAX_TOTAL = 32 * 1024 * 1024
MAX_IMAGES = 32
MAX_SIDE = 8192
MAX_PIXELS = 32 * 1024 * 1024
MAX_FRAMES = 64
FORMATS = {
    "PNG": ("image/png", "png"),
    "JPEG": ("image/jpeg", "jpg"),
    "GIF": ("image/gif", "gif"),
    "WEBP": ("image/webp", "webp"),
}


class ShareError(Exception):
    def __init__(self, code, message, status=400):
        super().__init__(message)
        self.code = code
        self.status = status


def _format(path):
    """Check actual image format and decode every bounded animation frame."""
    try:
        with warnings.catch_warnings():
            warnings.simplefilter("error", Image.DecompressionBombWarning)
            with Image.open(path) as image:
                kind = FORMATS.get(image.format)
                if not kind:
                    raise ValueError("Unsupported image format")
                image.verify()
            with Image.open(path) as image:
                width, height = image.size
                pixels = width * height
                frames = getattr(image, "n_frames", 1)
                if (
                    not 0 < width <= MAX_SIDE
                    or not 0 < height <= MAX_SIDE
                    or not 0 < frames <= MAX_FRAMES
                    or pixels * frames > MAX_PIXELS
                ):
                    raise ValueError("Image dimensions or frames exceed limit")
                for frame in range(frames):
                    image.seek(frame)
                    image.load()
                return kind
    except (
        OSError,
        ValueError,
        SyntaxError,
        EOFError,
        Image.DecompressionBombError,
        Image.DecompressionBombWarning,
    ):
        raise ShareError(
            "invalid_image",
            "An image is invalid, unsupported or exceeds image dimensions.",
        ) from None


def _prepare(text, key, files, temporary):
    if not isinstance(text, str):
        raise ShareError("invalid_share", "Text content is required.")
    try:
        raw = text.encode("utf-8")
    except UnicodeError:
        raise ShareError("invalid_share", "Invalid UTF-8 text.") from None
    if "\x00" in text:
        raise ShareError(
            "invalid_share", "Text contains an invalid character."
        )
    if not re.fullmatch(r"[a-f0-9]{64}", key or ""):
        raise ShareError("invalid_share", "Invalid idempotency key.")
    if len(raw) > MAX_TEXT or len(files) > MAX_IMAGES:
        raise ShareError(
            "invalid_share",
            "Text or image count exceeds the share limit.",
            413,
        )
    if not text.strip() and not files:
        raise ShareError("invalid_share", "The share has no content.")
    total = len(raw)
    attachments = []
    digests = []
    for index, upload in enumerate(files):
        path = Path(temporary) / str(index)
        digest = hashlib.sha256()
        size = 0
        with path.open("xb") as handle:
            for chunk in upload.chunks():
                size += len(chunk)
                total += len(chunk)
                if size > MAX_IMAGE or total > MAX_TOTAL:
                    raise ShareError(
                        "invalid_share",
                        "Image or total share size exceeds " "the limit.",
                        413,
                    )
                handle.write(chunk)
                digest.update(chunk)
        mime, suffix = _format(path)
        digests.append(digest.digest())
        # Filename is display-only; never use input as a filesystem path.
        label = "".join(
            ch for ch in str(upload.name or "") if ch.isprintable()
        )[:255]
        attachments.append(
            {
                "filename": label or f"image-{index + 1}.{suffix}",
                "safe_filename": f"{uuid4().hex}.{suffix}",
                "content_type": mime,
                "file_size": size,
                "file_path": str(path),
            }
        )

    canonical = hashlib.sha256(b"aimychats-wechat-share-v1\0")
    canonical.update(len(raw).to_bytes(8, "big"))
    canonical.update(raw)
    for digest in sorted(digests):
        canonical.update(digest)
    if not hmac.compare_digest(canonical.hexdigest(), key):
        raise ShareError(
            "idempotency_conflict",
            "Idempotency key does not match the submitted content.",
            409,
        )
    return attachments, digests, total


def _receipt_data(receipt):
    message = EmailMessage.objects.get(pk=receipt.email_message_id)
    return {
        "uuid": str(message.uuid),
        "status": message.status,
        "user_id": message.user_id,
        "message_id": message.message_id,
        "source": SOURCE,
        "content_fingerprint": receipt.fingerprint,
        "attachment_count": receipt.attachment_count,
    }


def _assert_complete(receipt, text, digests):
    message = receipt.email_message
    if (
        message.user_id != receipt.user_id
        or not message.space_id
        or message.space.personal_owner_id != receipt.user_id
        or message.text_content != text
        or receipt.attachment_count != len(digests)
    ):
        raise ShareError(
            "idempotency_conflict",
            "The existing share no longer matches this submission.",
            409,
        )
    # A receipt confirms the complete original payload, not just an email row.
    stored = list(message.attachments.all())
    if len(stored) != receipt.attachment_count:
        raise ShareError(
            "storage_failed", "The saved share is incomplete.", 503
        )
    try:
        actual = []
        for item in stored:
            with open(item.file_path, "rb") as handle:
                actual.append(hashlib.file_digest(handle, "sha256").digest())
        if sorted(actual) != sorted(digests):
            raise OSError("Stored share content mismatch")
    except OSError:
        raise ShareError(
            "storage_failed", "The saved share is unavailable.", 503
        ) from None


def _legacy_text_import(user, message_id, text, digests):
    """Recognize exact text-only imports made before the new route existed."""
    candidates = EmailMessage.objects.filter(
        user=user,
        mailbox__isnull=True,
        message_id=message_id,
        sender=SYNTHETIC_ADDRESS,
        space__personal_owner=user,
    ).order_by("pk")
    for candidate in candidates:
        if (
            not digests
            and candidate.text_content == text
            and not candidate.attachments.exists()
        ):
            return candidate
        raise ShareError(
            "idempotency_conflict",
            "An existing share does not contain the complete content.",
            409,
        )
    return None


def receive_share(user, text, key, files):
    """Return (receipt payload, created) after commit, or a safe error.

    The user-row lock serializes the lookup, file persistence and unique
    receipt creation for this account across API workers and devices.
    """
    started = time.monotonic()
    storage_dir = None
    committed = False

    def mark_committed():
        nonlocal committed
        committed = True

    try:
        with tempfile.TemporaryDirectory(prefix="wechat-share-") as tmp:
            attachments, digests, size = _prepare(text, key, files, tmp)
            with transaction.atomic(durable=True):
                User.objects.select_for_update().get(pk=user.pk)
                receipt = (
                    WeChatShareReceipt.objects.filter(
                        user=user, fingerprint=key
                    )
                    .select_related("email_message__space")
                    .first()
                )
                if receipt:
                    _assert_complete(receipt, text, digests)
                    return _receipt_data(receipt), False

                message_id = f"wechat-share-{key}@import.invalid"
                legacy = _legacy_text_import(user, message_id, text, digests)
                if legacy:
                    receipt = WeChatShareReceipt.objects.create(
                        user=user,
                        fingerprint=key,
                        email_message=legacy,
                        attachment_count=0,
                    )
                    return _receipt_data(receipt), False

                subscription = SubscriptionService.get_active_subscription(
                    user.pk
                )
                if subscription and subscription.plan:
                    limit = (subscription.plan.metadata or {}).get(
                        "max_attachment_count"
                    )
                    if isinstance(limit, int) and len(attachments) > limit:
                        raise ShareError(
                            "quota",
                            "Image count exceeds your plan limit.",
                            403,
                        )

                message = EmailMessage.objects.create(
                    user=user,
                    message_id=message_id,
                    subject="微信分享 / WeChat share",
                    sender=SYNTHETIC_ADDRESS,
                    recipients=SYNTHETIC_ADDRESS,
                    received_at=timezone.now(),
                    text_content=text,
                )
                if attachments:
                    # UUID per message (not content key): avoids overwriting
                    # a different user's original attachments.
                    name = str(message.uuid)
                    storage_dir = Path(settings.EMAIL_ATTACHMENT_DIR) / name
                    EmailSaveService().process_attachments(
                        user.pk,
                        message,
                        attachments,
                        strict=True,
                        attachment_dir_name=name,
                        # Image interpretation uses this share's chat context.
                        reuse_analysis=False,
                    )
                receipt = WeChatShareReceipt.objects.create(
                    user=user,
                    fingerprint=key,
                    email_message=message,
                    attachment_count=len(attachments),
                )
                _assert_complete(receipt, text, digests)
                transaction.on_commit(mark_committed)
                if not is_processing_paused(user.pk):
                    # Reserve existing workflow in the same transaction;
                    # dispatch only after complete persisted content commits.
                    enqueue_merge_workflow(message, trigger_source=SOURCE)
            logger.info(
                "WeChat share accepted uuid=%s attachments=%d bytes=%d "
                "elapsed_ms=%d",
                message.uuid,
                len(attachments),
                size,
                int((time.monotonic() - started) * 1000),
            )
            return _receipt_data(receipt), True

    except ShareError:
        if storage_dir is not None and not committed:
            shutil.rmtree(storage_dir, ignore_errors=True)
        raise
    except Exception:
        if committed:
            # The existing dispatcher records FAILED if the broker rejects
            # the reservation. Content is already accepted and retryable
            # using standard Threadline detail retry.
            logger.warning(
                "WeChat share workflow dispatch failed after commit "
                "uuid=%s",
                message.uuid,
            )
            return _receipt_data(receipt), True
        if storage_dir is not None:
            shutil.rmtree(storage_dir, ignore_errors=True)
        logger.warning("WeChat share persistence failed")
        raise ShareError(
            "storage_failed",
            "Unable to save the complete share. Retry.",
            503,
        ) from None
