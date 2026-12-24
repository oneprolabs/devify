"""Bounded, resumable IMAP synchronization for a configured mailbox."""

import hashlib
import imaplib
import json
import logging
import signal
import threading
import time

from billiard.exceptions import SoftTimeLimitExceeded
from django.db import transaction

from threadline.models import EmailMessage, IMAPSyncReceipt
from threadline.utils.email.clients.imap import (
    IMAPConnectionLost,
    IMAPSyncError,
)

logger = logging.getLogger(__name__)

BATCH_SIZE = 100
MAILBOX_BUDGET_SECONDS = 45


class MailboxBudgetExceeded(SoftTimeLimitExceeded):
    """Local mailbox deadline, distinct from Celery's task deadline."""


def _budget_alarm(signum, frame):
    raise MailboxBudgetExceeded()


def _start_budget(seconds):
    # Production Celery uses Linux prefork workers. Preserve any timer
    # owned by another component; stage checks remain a fallback.
    if not hasattr(signal, "setitimer"):
        return None
    if threading.current_thread() is not threading.main_thread():
        return None
    if signal.getitimer(signal.ITIMER_REAL) != (0.0, 0.0):
        return None
    previous = signal.signal(signal.SIGALRM, _budget_alarm)
    signal.setitimer(signal.ITIMER_REAL, max(seconds, 0.001))
    return previous


def _stop_budget(previous):
    if previous is not None:
        signal.setitimer(signal.ITIMER_REAL, 0)
        signal.signal(signal.SIGALRM, previous)


def _epoch(mailbox, uidvalidity):
    return hashlib.sha256(
        f"{mailbox.source_key}:{uidvalidity}".encode()
    ).hexdigest()


def _scope(mailbox, processor, uidvalidity):
    # Re-evaluate filters, including past UIDs that only now match.
    return hashlib.sha256(
        json.dumps(
            [_epoch(mailbox, uidvalidity), processor.filter_config],
            sort_keys=True,
            ensure_ascii=False,
        ).encode()
    ).hexdigest()


def _load(mailbox, scope, uids):
    """Remember every discovered UID before fetching any body.

    Pending UIDs remain eligible even when a rolling date or unread
    search no longer matches them. An explicitly changed filter has a
    different scope, so it does not silently broaden the new selection.
    """
    records = IMAPSyncReceipt.objects.filter(mailbox=mailbox, scope=scope)
    receipts = {receipt.uid: receipt for receipt in records}
    missing = [
        IMAPSyncReceipt(mailbox=mailbox, scope=scope, uid=uid)
        for uid in uids if uid not in receipts
    ]
    if missing:
        IMAPSyncReceipt.objects.bulk_create(
            missing, batch_size=1000, ignore_conflicts=True
        )
        receipts = {receipt.uid: receipt for receipt in records.all()}

    # An existing receipt is not proof that the local email still exists.
    relevant = set(uids) | {
        uid for uid, receipt in receipts.items() if receipt.delete_pending
    }
    saved = [
        r for uid, r in receipts.items()
        if uid in relevant and r.completed and r.message_pk
    ]
    for start in range(0, len(saved), 1000):
        chunk = saved[start:start + 1000]
        existing = set(
            EmailMessage.objects.filter(
                mailbox=mailbox, pk__in=[r.message_pk for r in chunk]
            ).values_list("pk", flat=True)
        )
        for receipt in chunk:
            if receipt.message_pk not in existing:
                receipt.completed = False
                receipt.message_pk = None
                receipt.delete_pending = False
                receipt.retry_at = 0
                receipt.save(update_fields=[
                    "completed", "message_pk", "delete_pending", "retry_at"
                ])
    return receipts


def _store(receipt):
    receipt.save(update_fields=[
        "completed", "message_pk", "delete_pending", "attempts", "retry_at"
    ])


def _retry(receipt):
    # Reload committed state so a failed transaction cannot acknowledge
    # a body or deletion which was rolled back.
    receipt.refresh_from_db()
    receipt.attempts += 1
    seconds = min(3600, 60 * 2 ** min(receipt.attempts - 1, 6))
    receipt.retry_at = time.time() + seconds
    _store(receipt)


def _fallback_message_id(mailbox, validity, uid):
    # A missing or invalid Date used to yield a different hash every run.
    # Use the UID epoch only for messages whose usual header identity fails.
    value = f"imap:{_epoch(mailbox, validity)}:{uid}"
    return "email_" + hashlib.sha256(value.encode()).hexdigest()[:16]


def _fetch(client, uid, validity, deadline, header=False):
    try:
        return client.fetch_uid(uid, header=header)
    except IMAPConnectionLost:
        if time.monotonic() + client.SOCKET_TIMEOUT >= deadline:
            raise
        # One fresh connection, never a retry on an interrupted stream.
        try:
            client.select_mailbox()
            if client.uidvalidity() != validity:
                raise IMAPConnectionLost("IMAP UIDVALIDITY changed")
        except SoftTimeLimitExceeded:
            raise
        except Exception:
            raise IMAPConnectionLost("IMAP reconnect failed") from None
        return client.fetch_uid(uid, header=header)


def _collision_id(stable_id, raw_id):
    value = json.dumps([stable_id, raw_id], ensure_ascii=False)
    return "email_" + hashlib.sha256(value.encode()).hexdigest()[:16]


def _existing(mailbox, identity, fallback_id):
    if identity:
        stable_id, raw_id = identity
        ids = [stable_id]
        if raw_id:
            ids.append(_collision_id(stable_id, raw_id))
        query = EmailMessage.objects.filter(
            mailbox=mailbox, message_id__in=ids
        )
        if raw_id:
            query = query.filter(raw_message_id=raw_id)
    else:
        query = EmailMessage.objects.filter(
            mailbox=mailbox, message_id=fallback_id
        )
    return query.values_list("pk", flat=True).first()


def sync_mailbox(mailbox, user_id, processor, save_service, queue_saved):
    """Persist discovered UIDs and acknowledge only committed data."""
    client = processor.imap_client
    parser = processor.email_parser
    parser.strict_fetch = True
    deadline = time.monotonic() + MAILBOX_BUDGET_SECONDS
    abort = True
    timer = _start_budget(MAILBOX_BUDGET_SECONDS)
    timings = {}
    result = {
        "emails_processed": 0,
        "email_ids": [],
        "errors": 0,
        "pending": 0,
        "status": "completed",
        "timing_ms": timings,
        "matched": 0,
        "attempted": 0,
        "already_saved": 0,
        "filtered": 0,
    }

    def measured(stage, fn, *args, **kwargs):
        started = time.monotonic()
        if started >= deadline:
            raise MailboxBudgetExceeded()
        try:
            return fn(*args, **kwargs)
        finally:
            timings[stage] = timings.get(stage, 0) + round(
                (time.monotonic() - started) * 1000
            )

    delete_enabled = bool(client.imap_config.get("delete_after_fetch"))
    try:
        measured("connect_select", client.select_mailbox)
        validity = client.uidvalidity()
        uids = measured("search", client.search_uids)
        result["matched"] = len(uids)
        scope = _scope(mailbox, processor, validity)
        receipts = _load(mailbox, scope, uids)
        if not delete_enabled:
            # Cancel pending deletes when the configured option is disabled.
            for uid, receipt in receipts.items():
                if receipt.delete_pending:
                    receipt.delete_pending = False
                    receipt.retry_at = 0
                    receipt.attempts = 0
                    _store(receipt)
        pending = [
            uid
            for uid, receipt in receipts.items()
            if not receipt.completed
            or (delete_enabled and receipt.delete_pending)
        ]
        result["pending"] = len(pending)
        now = time.time()
        ready = [
            uid
            for uid in pending
            if not receipts[uid].retry_at
            or receipts[uid].retry_at <= now
        ]
        retries = sorted(
            (
                uid
                for uid in ready
                if uid in receipts and receipts[uid].attempts
            ),
            key=lambda uid: (receipts[uid].retry_at, uid),
        )
        retry_uids = set(retries)
        fresh = [uid for uid in ready if uid not in retry_uids]
        fresh.sort()
        # Reserve a few slots for due retries even during continuous input;
        # the rest go to fresh messages so poison mail cannot block a batch.
        retry_slots = min(len(retries), max(1, BATCH_SIZE // 5))
        selected = (
            retries[:retry_slots]
            + fresh[: BATCH_SIZE - retry_slots]
            + retries[retry_slots:]
        )[:BATCH_SIZE]
        for uid in selected:
            if time.monotonic() >= deadline:
                break
            result["attempted"] += 1
            receipt = receipts[uid]
            try:
                if not receipt.completed:
                    header = measured(
                        "header",
                        _fetch,
                        client,
                        uid,
                        validity,
                        deadline,
                        header=True,
                    )
                    identity = parser.header_identity(header)
                    fallback_id = _fallback_message_id(mailbox, validity, uid)
                    already_saved = _existing(mailbox, identity, fallback_id)
                    if not already_saved:
                        if time.monotonic() >= deadline:
                            break
                        raw = measured(
                            "body", _fetch, client, uid, validity, deadline
                        )
                        data = measured("parse", parser.parse_from_bytes, raw)
                        if not data:
                            raise ValueError("Email parse failed")
                        wanted = processor._wanted(data)
                        if not identity:
                            # Preserve the existing ID if a full parse matches
                            # a stored historical message, otherwise ensure
                            # an incomplete header cannot generate new IDs
                            # across retries or Redis restarts.
                            existing = (
                                EmailMessage.objects.filter(
                                    mailbox=mailbox,
                                    message_id=data["message_id"],
                                )
                                .values_list("pk", flat=True)
                                .first()
                            )
                            if existing:
                                already_saved = existing
                                data = None
                            else:
                                data["message_id"] = fallback_id
                        if identity and data is not None and wanted:
                            stable_id, raw_id = identity
                            if raw_id and EmailMessage.objects.filter(
                                mailbox=mailbox, message_id=stable_id
                            ).exclude(raw_message_id=raw_id).exists():
                                # Two messages can share subject, sender,
                                # recipients and second-level Date. Do not
                                # acknowledge or delete the second as a
                                # duplicate of the first.
                                data["message_id"] = _collision_id(
                                    stable_id, raw_id
                                )
                        if not wanted:
                            result["filtered"] += 1
                    else:
                        result["already_saved"] += 1
                        data, wanted = None, True

                    email_msg = None
                    with transaction.atomic():
                        if data is not None and wanted:
                            email_msg = measured(
                                "save",
                                save_service.save_email,
                                user_id,
                                data,
                                mailbox=mailbox,
                                strict=True,
                            )
                            receipt.message_pk = (
                                email_msg.pk
                                if email_msg is not None
                                else EmailMessage.objects.filter(
                                    mailbox=mailbox,
                                    message_id=data["message_id"],
                                )
                                .values_list("pk", flat=True)
                                .first()
                            )
                            if not receipt.message_pk:
                                raise ValueError("Email save not confirmed")
                        elif already_saved:
                            receipt.message_pk = already_saved
                        receipt.completed = True
                        receipt.delete_pending = (
                            delete_enabled and email_msg is not None
                        )
                        receipt.attempts = 0
                        receipt.retry_at = 0
                        _store(receipt)
                    if email_msg is not None:
                        result["emails_processed"] += 1
                        result["email_ids"].append(email_msg.id)
                        queue_saved(email_msg)
                if receipt.delete_pending and delete_enabled:
                    measured("delete", client.delete_uid, uid)
                    receipt.delete_pending = False
                    receipt.attempts = 0
                    receipt.retry_at = 0
                    _store(receipt)
                result["pending"] -= 1
            except MailboxBudgetExceeded:
                # Back off the slow UID so subsequent batches can advance.
                _retry(receipt)
                result["errors"] += 1
                raise
            except SoftTimeLimitExceeded:
                # The worker deadline applies to the entire task, not a
                # single email. Do not issue any further IMAP commands.
                raise
            except (IMAPConnectionLost, imaplib.IMAP4.abort, OSError):
                _retry(receipt)
                result["errors"] += 1
                result["status"] = "partial_failure"
                # Earlier durable results are included; discard this stream.
                return result
            except IMAPSyncError:
                # A server-rejected individual command may be retried later.
                _retry(receipt)
                result["errors"] += 1
            except imaplib.IMAP4.error:
                _retry(receipt)
                result["errors"] += 1
                result["status"] = "partial_failure"
                return result
            except Exception:
                _retry(receipt)
                result["errors"] += 1

        if result["errors"]:
            result["status"] = "partial_failure"
        elif result["pending"]:
            result["status"] = "partial"
        abort = False
        return result
    except MailboxBudgetExceeded:
        result["status"] = (
            "partial_failure" if result["errors"] else "partial"
        )
        return result
    except SoftTimeLimitExceeded:
        raise
    except IMAPSyncError:
        raise
    except (imaplib.IMAP4.error, OSError, ValueError):
        raise IMAPConnectionLost("IMAP synchronization interrupted") from None
    finally:
        try:
            client.disconnect(abort=abort)
        except MailboxBudgetExceeded:
            # The normal LOGOUT was interrupted; disconnect already
            # disposed of the socket. The recorded delivery is durable.
            pass
        finally:
            _stop_budget(timer)
        # Stage totals are useful even when a soft timeout stops the task.
        logger.info(
            "IMAP mailbox sync stats: matched=%s attempted=%s "
            "saved=%s pending=%s errors=%s timing_ms=%s",
            result["matched"],
            result["attempted"],
            result["emails_processed"],
            result["pending"],
            result["errors"],
            timings,
        )
