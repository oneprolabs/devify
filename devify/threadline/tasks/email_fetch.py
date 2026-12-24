"""
Email Fetch Tasks

Provides unified email fetching tasks for both IMAP and Haraka email sources.

File: devify/threadline/tasks/email_fetch.py
"""

import logging
import time

from agentcore_task.adapters.django import prevent_duplicate_task
from billiard.exceptions import SoftTimeLimitExceeded
from celery import shared_task
from django.conf import settings
from django.db.models import F, Q
from django.utils import timezone

from threadline.models import EmailMailbox, EmailMessage
from threadline.services.imap_sync import MAILBOX_BUDGET_SECONDS, sync_mailbox
from threadline.services.processing_control import is_processing_paused
from threadline.services.space_email import email_ai_allowed
from threadline.tasks.email_merge import process_email_merge
from threadline.utils.email import (
    EmailProcessor,
    EmailSaveService,
)
from threadline.utils.email.clients.imap import IMAPSyncError
from threadline.utils.task_tracer import TaskTracer

logger = logging.getLogger(__name__)


def fetchable_mailboxes():
    """Mailboxes the scheduler may poll.

    Personal sources still need an active credential holder. Team sources
    belong to the space, so they keep being fetched even when the creator was
    deactivated or removed.
    """
    return (
        EmailMailbox.objects.filter(enabled=True)
        .filter(Q(user__is_active=True) | Q(space__kind="team"))
        .select_related("user", "space", "created_by")
        .order_by(F("last_fetched_at").asc(nulls_first=True), "id")
    )


def resolve_mailbox_owner(mailbox):
    """Return the user that owns messages received from this source."""
    if mailbox.user_id:
        return mailbox.user
    if mailbox.created_by_id:
        return mailbox.created_by
    space = mailbox.space
    if space is None:
        return None
    if space.owner_id:
        return space.owner
    if space.personal_owner_id:
        return space.personal_owner
    if space.created_by_id:
        return space.created_by
    membership = (
        space.memberships.filter(
            status="active", role__in=("owner", "maintainer")
        )
        .select_related("user")
        .first()
    )
    return membership.user if membership else None


def _queue_merge_for_saved_email(email_msg: EmailMessage) -> None:
    """
    Queue merge coordination only for real EmailMessage instances.
    """
    if not isinstance(email_msg, EmailMessage):
        logger.debug(
            "Skipping merge queue for non-model email record: %r", email_msg
        )
        return

    if not email_ai_allowed(email_msg):
        logger.info("Skipping merge/AI for team-space email %s", email_msg.id)
        return

    if is_processing_paused(email_msg.user_id):
        # The mail is kept; only the workflow waits. It resumes from
        # FETCHED once the user lifts the pause.
        logger.info(
            "Processing paused for user %s, email %s parked",
            email_msg.user_id,
            email_msg.id,
        )
        return

    process_email_merge.delay(str(email_msg.id))


def _record_mailbox_success(mailbox) -> None:
    mailbox.last_fetched_at = timezone.now()
    mailbox.last_success_at = mailbox.last_fetched_at
    mailbox.last_error = ""
    mailbox.consecutive_failures = 0
    mailbox.save(
        update_fields=[
            "last_fetched_at",
            "last_success_at",
            "last_error",
            "consecutive_failures",
            "updated_at",
        ]
    )


def _record_mailbox_failure(mailbox, exc) -> None:
    """
    Keep the failure on the mailbox that caused it.

    With several mailboxes connected, an account-level error message would
    leave the user guessing which one needs attention.
    """
    mailbox.last_fetched_at = timezone.now()
    mailbox.last_error = (
        str(exc)[:2000]
        if isinstance(exc, (str, IMAPSyncError))
        else type(exc).__name__
    )
    mailbox.consecutive_failures = (mailbox.consecutive_failures or 0) + 1
    mailbox.save(
        update_fields=[
            "last_fetched_at",
            "last_error",
            "consecutive_failures",
            "updated_at",
        ]
    )


def _record_mailbox_partial(mailbox):
    # A bounded batch made progress, but has not completed the search.
    mailbox.last_fetched_at = timezone.now()
    mailbox.save(update_fields=["last_fetched_at", "updated_at"])


@shared_task
@prevent_duplicate_task(
    "imap_email_fetch", timeout=settings.TASK_TIMEOUT_MINUTES * 60
)
def imap_email_fetch():
    """
    IMAP email fetch task

    Responsibilities:
    1. Traverse all active users' IMAP configurations
    2. Process emails for each user independently
    3. Update task execution records in agentcore
    4. Use unified email save service
    5. Independent error handling and monitoring
    """
    tracer = TaskTracer("IMAP_EMAIL_FETCH")
    context = tracer.context_summary()

    processed_count = 0
    error_count = 0
    emails_processed = 0
    partial_count = 0
    email_ids = []

    try:
        task_id = getattr(imap_email_fetch.request, "id", "") or ""
        tracer.set_task_id(task_id)
        tracer.create_task([])
        context = tracer.context_summary()

        logger.info(f"{context} Starting IMAP email fetch task")
        tracer.append_task("INIT", "IMAP email fetch task started")

        # Every enabled mailbox is polled, whatever else the user has
        # configured. Mailboxes and the virtual address are parallel
        # channels now, not alternatives.
        mailboxes = list(fetchable_mailboxes())
        soft_limit = settings.CELERY_TASK_ANNOTATIONS[
            "threadline.tasks.email_fetch.imap_email_fetch"
        ]["soft_time_limit"]
        deadline = time.monotonic() + max(
            1, soft_limit - MAILBOX_BUDGET_SECONDS - 5
        )

        for index, mailbox in enumerate(mailboxes):
            if time.monotonic() >= deadline:
                partial_count += len(mailboxes) - index
                break
            owner = resolve_mailbox_owner(mailbox)
            if owner is None:
                logger.warning(
                    "Skipping mailbox %s: no user or space manager to own "
                    "the messages",
                    mailbox.pk,
                )
                error_count += 1
                continue
            user = owner
            user_display = (
                f"{user.username} (ID: {user.id}) " f"[{mailbox.display_name}]"
            )
            try:
                logger.info(f"{context} Processing mailbox {user_display}")
                tracer.append_task(
                    "USER_PROCESS", f"Starting to process {user_display}"
                )

                result = fetch_user_imap_emails(
                    user.id,
                    mailbox.to_email_config(),
                    user_display=user_display,
                    mailbox=mailbox,
                )
                processed_count += 1
                emails_processed += result.get("emails_processed", 0)
                email_ids.extend(result.get("email_ids", []))

                status = result.get("status")
                if status == "completed":
                    _record_mailbox_success(mailbox)
                    tracer.append_task(
                        "USER_SUCCESS",
                        f"{user_display} processing completed: {result}",
                    )
                elif status == "partial_failure":
                    partial_count += 1
                    error_count += 1
                    _record_mailbox_failure(
                        mailbox, "IMAP messages pending retry"
                    )
                    tracer.append_task(
                        "USER_PARTIAL", "IMAP messages pending retry", result
                    )
                    logger.warning("IMAP mailbox has messages pending retry")
                else:
                    partial_count += 1
                    _record_mailbox_partial(mailbox)
                    tracer.append_task(
                        "USER_PARTIAL", "IMAP sync pending", result
                    )

            except SoftTimeLimitExceeded:
                _record_mailbox_failure(mailbox, "IMAP task timed out")
                raise
            except Exception as exc:
                error_count += 1
                _record_mailbox_failure(mailbox, exc)
                tracer.append_task(
                    "USER_ERROR",
                    f"Mailbox sync failed: {type(exc).__name__}",
                    {"level": "ERROR"},
                )
                logger.warning(
                    "IMAP mailbox sync failed: %s", type(exc).__name__
                )

        status = (
            "partial_failure"
            if error_count
            else ("partial" if partial_count else "completed")
        )
        message = (
            f"IMAP email fetch {status}: {processed_count} users, "
            f"{error_count} errors"
        )
        tracer.append_task(
            "COMPLETE",
            message,
            {
                "processed_users": processed_count,
                "emails_processed": emails_processed,
                "error_count": error_count,
            },
        )
        details = {
            "processed_users": processed_count,
            "emails_processed": emails_processed,
            "error_count": error_count,
            "status": status,
            "partial_count": partial_count,
        }
        if error_count:
            tracer.fail_task(details, "IMAP mailbox synchronization failed")
        else:
            tracer.complete_task(details)
        logger.info(f"{context} {message}")

        return {
            "processed_users": processed_count,
            "emails_processed": emails_processed,
            "email_ids": email_ids,
            "error_count": error_count,
            "status": status,
            "partial_count": partial_count,
        }

    except Exception as exc:
        tracer.fail_task(
            {
                "processed_users": processed_count,
                "emails_processed": emails_processed,
                "error_count": error_count,
                "status": "failed",
            },
            type(exc).__name__,
        )
        raise


@shared_task
@prevent_duplicate_task(
    "haraka_email_fetch", timeout=settings.TASK_TIMEOUT_MINUTES * 60
)
def haraka_email_fetch():
    """
    Haraka email fetch task

    Responsibilities:
    1. Fetch all Haraka emails
    2. Filter and assign emails to users based on content
    3. Use unified email save service
    4. Independent error handling and monitoring
    """
    tracer = TaskTracer("HARAKA_EMAIL_FETCH")
    context = tracer.context_summary()
    processed_count = 0
    error_count = 0
    email_ids = []

    try:
        task_id = getattr(haraka_email_fetch.request, "id", "") or ""
        tracer.set_task_id(task_id)
        tracer.create_task([])
        context = tracer.context_summary()

        logger.info(f"{context} Starting Haraka email fetch task")
        tracer.append_task("INIT", "Haraka email fetch task started")

        # Create email save service and pre-load user mappings for performance
        save_service = EmailSaveService()
        save_service.load_user_mappings()  # Load all users and aliases once

        # Use existing EmailProcessor to process Haraka emails
        processor = EmailProcessor(source="file", parser_type="flanker")

        for email_data in processor.process_emails():
            try:
                user = save_service.find_user_by_recipient(email_data)
                if not user:
                    logger.warning(
                        f"{context} No user found for recipients: "
                        f"{email_data.get('recipients')}"
                    )
                    tracer.append_task(
                        "EMAIL_SKIP",
                        (
                            "No user found for recipients: "
                            f"{email_data.get('recipients')}"
                        ),
                        {"level": "WARNING"},
                    )
                    continue

                email_msg = save_service.save_email(user.id, email_data)

                if email_msg is None:
                    logger.info(
                        f"{context} Duplicate email skipped for user "
                        f"{user.username}({user.id}): "
                        f"{email_data['message_id']}"
                    )
                    continue

                processed_count += 1
                email_ids.append(email_msg.id)
                _queue_merge_for_saved_email(email_msg)

                tracer.append_task(
                    "EMAIL_SUCCESS",
                    f"Email saved: {email_msg.id} for user {user.id}",
                )
                logger.info(
                    f"{context} Haraka email saved: email_id={email_msg.id} "
                    f"for user {user.username}({user.id})"
                )

            except Exception as exc:
                error_count += 1
                tracer.append_task(
                    "EMAIL_ERROR",
                    f"Failed to process email: {str(exc)}",
                    {"level": "ERROR"},
                )
                logger.error(f"{context} Failed to process email: {exc}")

        message = (
            f"Haraka email fetch completed: {processed_count} emails, "
            f"{error_count} errors"
        )
        tracer.append_task(
            "COMPLETE",
            message,
            {"emails_processed": processed_count, "error_count": error_count},
        )
        tracer.complete_task(
            {
                "emails_processed": processed_count,
                "error_count": error_count,
                "status": "completed",
            }
        )
        logger.info(f"{context} {message}")

        return {
            "emails_processed": processed_count,
            "email_ids": email_ids,
            "errors": error_count,
            "status": "completed",
        }

    except Exception as exc:
        logger.error(f"{context} Haraka email fetch failed: {exc}")
        tracer.fail_task(
            {
                "emails_processed": processed_count,
                "error_count": error_count,
                "status": "failed",
            },
            str(exc),
        )
        raise


@shared_task
@prevent_duplicate_task(
    "fetch_user_imap_emails",
    lock_param="user_id",
    timeout=settings.TASK_TIMEOUT_MINUTES * 60,
)
def fetch_user_imap_emails(
    user_id: int, email_config: dict, user_display: str = None, mailbox=None
):
    """
    Fetch IMAP emails for specific user

    Args:
        user_id: User ID
        email_config: Pre-fetched email configuration for optimization.
        user_display: User display string for logging (optional, e.g.
                      "admin (ID: 1)")
        mailbox: The EmailMailbox row being fetched. Its space becomes the
            message's primary space and its id is the dedup key.
    """
    if not user_display:
        user_display = f"User ID: {user_id}"
    context = f"[IMAP_FETCH | user_id={user_id}]"

    try:
        if not email_config or "imap_config" not in email_config:
            logger.warning(f"{context} User {user_display} has no IMAP config")
            return {"status": "skipped", "reason": "no_imap_config"}

        imap_config = email_config.get("imap_config", {})
        imap_host = imap_config.get("imap_host", "unknown")
        use_ssl = imap_config.get("use_ssl", True)
        imap_port = imap_config.get(
            "imap_ssl_port",
            imap_config.get("imap_port", 993 if use_ssl else 143),
        )
        folder = imap_config.get("folder", "INBOX")

        logger.info(
            f"{context} Starting IMAP fetch for {user_display} from "
            f"{imap_host}:{imap_port} (SSL: {use_ssl}), folder: {folder}"
        )

        processor = EmailProcessor(
            source="imap",
            parser_type="flanker",
            email_config=email_config,
            user_context=user_display,
        )

        save_service = EmailSaveService()
        if mailbox is not None:
            return sync_mailbox(
                mailbox,
                user_id,
                processor,
                save_service,
                _queue_merge_for_saved_email,
            )

        processed_count = 0
        error_count = 0
        email_ids = []

        for email_data in processor.process_emails():
            try:
                email_msg = save_service.save_email(
                    user_id, email_data, mailbox=mailbox
                )

                if email_msg is None:
                    logger.info(
                        f"{context} Duplicate email skipped for "
                        f"{user_display}: {email_data['message_id']}"
                    )
                    continue

                processed_count += 1
                email_ids.append(email_msg.id)
                _queue_merge_for_saved_email(email_msg)
            except SoftTimeLimitExceeded:
                raise
            except Exception as exc:
                error_count += 1
                logger.error(
                    f"{context} Failed to save email for {user_display}: {exc}"
                )

        result = {
            "emails_processed": processed_count,
            "email_ids": email_ids,
            "errors": error_count,
            "status": "completed",
        }

        logger.info(
            f"{context} IMAP fetch completed for {user_display} from "
            f"{imap_host}:{imap_port}: {processed_count} emails, "
            f"{error_count} errors"
        )
        return result

    except SoftTimeLimitExceeded:
        raise
    except Exception:
        # Report once at the mailbox task boundary, without protocol data.
        raise
