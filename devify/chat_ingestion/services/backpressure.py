"""Bound scheduled upload admission without blocking existing work."""

from datetime import timedelta

from django.conf import settings
from django.db.models import Q
from django.utils import timezone

from chat_ingestion.models import UploadBatch

RETRY_AFTER_SECONDS = 30
# An abandoned pre-parse upload must not prevent a device from starting again.
ACTIVE_UPLOAD_WINDOW = timedelta(minutes=15)
DEFAULT_USER_LIMIT = 8
DEFAULT_SPACE_LIMIT = 32


def scheduled_upload_backlog_full(space, user):
    """Caller holds the existing SpaceQuota admission lock.

    Read at most the configured limit rather than counting an entire backlog.
    Processing rows remain active until their normal recovery/terminal path;
    old pre-parse reservations do not occupy a slot indefinitely.
    """
    user_limit = max(
        1,
        int(
            getattr(
                settings, "CHAT_UPLOAD_PENDING_PER_USER", DEFAULT_USER_LIMIT
            )
        ),
    )
    space_limit = max(
        1,
        int(
            getattr(
                settings, "CHAT_UPLOAD_PENDING_PER_SPACE", DEFAULT_SPACE_LIMIT
            )
        ),
    )
    pending = (
        UploadBatch.objects.filter(space=space)
        .filter(
            Q(status=UploadBatch.Status.PROCESSING)
            | Q(
                status__in=(
                    UploadBatch.Status.CREATED,
                    UploadBatch.Status.UPLOADING,
                ),
                updated_at__gte=timezone.now() - ACTIVE_UPLOAD_WINDOW,
            )
        )
        .order_by()
    )

    def at_limit(rows, limit):
        # The bounded selection uses the existing (space,status) index;
        # it avoids counting unrelated or completed uploads.
        return len(list(rows.values_list("pk", flat=True)[:limit])) >= limit

    return at_limit(pending.filter(uploaded_by=user), user_limit) or at_limit(
        pending, space_limit
    )
