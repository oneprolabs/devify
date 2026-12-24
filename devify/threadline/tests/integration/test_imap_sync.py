"""Issue #217: no reuse of interrupted wire streams or lost UID progress."""

import imaplib
import io
import re
import socketserver
import threading
import time
from unittest.mock import Mock, patch

import pytest
from billiard.exceptions import SoftTimeLimitExceeded
from django.contrib.auth.models import User
from django.core.cache import cache
from django.utils import timezone

from threadline.models import EmailMailbox, EmailMessage, IMAPSyncReceipt
from threadline.services.imap_sync import _scope, sync_mailbox
from threadline.tasks.email_fetch import (
    _record_mailbox_failure,
    _record_mailbox_partial,
    fetchable_mailboxes,
    imap_email_fetch,
)
from threadline.utils.email.clients.imap import (
    IMAPClient,
    IMAPConnectionLost,
    IMAPSyncError,
)
from threadline.utils.email.parsers.enhanced import EmailFlankerParser
from threadline.utils.email.service import EmailSaveService


@pytest.fixture
def mailbox(db):
    user = User.objects.create_user(username="imap-sync-qa")
    return EmailMailbox.objects.create(
        user=user,
        imap_host="imap.example.invalid",
        username="qa@example.invalid",
        password="test-only",
    )


def message(uid):
    return {
        "message_id": f"qa-{uid}",
        "raw_message_id": f"<qa-{uid}>",
        "subject": "test",
        "sender": "sender@example.invalid",
        "recipients": "qa@example.invalid",
        "received_at": timezone.now(),
        "text_content": "fake",
        "html_content": "",
        "attachments": [],
    }


def processor_for(uids, validity=1):
    p = Mock()
    p.filter_config = {}
    p.imap_client.imap_config = {}
    p.imap_client.SOCKET_TIMEOUT = 20
    p.imap_client.uidvalidity.return_value = validity
    p.imap_client.search_uids.return_value = list(uids)
    p.imap_client.fetch_uid.side_effect = lambda uid, header=False: str(
        uid
    ).encode()
    p.email_parser.header_identity.side_effect = lambda raw: (
        f"qa-{int(raw)}",
        f"<qa-{int(raw)}>",
    )
    p.email_parser.parse_from_bytes.side_effect = lambda raw: message(int(raw))
    p._wanted.return_value = True
    return p


def run(mailbox, processor, queue=None, save=None):
    return sync_mailbox(
        mailbox,
        mailbox.user_id,
        processor,
        save or EmailSaveService(),
        queue or Mock(),
    )


def receipt_query(mailbox, processor, uid):
    scope = _scope(mailbox, processor, processor.imap_client.uidvalidity())
    return IMAPSyncReceipt.objects.filter(
        mailbox=mailbox, scope=scope, uid=uid
    )


def receipt_for(mailbox, processor, uid):
    return receipt_query(mailbox, processor, uid).values().first()


def make_due(mailbox, processor, uid):
    receipt_query(mailbox, processor, uid).update(retry_at=time.time() - 1)


def test_soft_limit_on_real_imap_parser_aborts_connection():
    # Exact simulated wire format: interrupted read of an RFC822 literal.
    stream = io.BytesIO(
        b"* 402 FETCH (UID 402 BODY[] {1000}\r\n"
        b"QUJDREVGRw==\r\nQUJDREVGRw==\r\n"
    )
    wire = imaplib.IMAP4.__new__(imaplib.IMAP4)
    wire._mode_ascii()
    wire.state = "SELECTED"
    wire.literal = None
    wire.debug = 0
    wire.tagpre = b"QA"
    wire.tagnum = 0
    wire.tagre = re.compile(rb"(?P<tag>QA\d+) (?P<type>[A-Z]+) (?P<data>.*)")
    wire.tagged_commands = {}
    wire.untagged_responses = {}
    wire._log = Mock()
    wire.send = Mock()
    wire._get_line = lambda: stream.readline().rstrip(b"\r\n")
    wire.shutdown = Mock()
    wire.logout = Mock()

    def interrupted(n):
        stream.read(2)
        raise SoftTimeLimitExceeded()

    wire.read = interrupted
    client = IMAPClient({}, {})
    client._imap_client = wire
    with pytest.raises(SoftTimeLimitExceeded):
        client.fetch_uid(402)
    assert wire.send.call_count == 1
    wire.shutdown.assert_called_once()
    wire.logout.assert_not_called()
    assert client._imap_client is None


def test_uid_protocol_rejects_wrong_message_and_never_reuses_wire():
    client = IMAPClient({}, {})
    first = Mock()
    first.uid.return_value = ("OK", [(b"5 (UID 99 BODY[] {4}", b"fake")])
    client._imap_client = first
    with pytest.raises(IMAPConnectionLost):
        client.fetch_uid(5)
    first.shutdown.assert_called_once()
    assert client._imap_client is None


def test_uid_search_filter_rejected_no_all_fallback():
    client = IMAPClient({}, {"filters": ["unread"]})
    wire = Mock()
    wire.uid.return_value = ("NO", [b"unsupported"])
    client._imap_client = wire
    with pytest.raises(IMAPSyncError):
        client.search_uids()
    wire.uid.assert_called_once_with("SEARCH", "UNSEEN")


def test_uid_after_literal_is_matched():
    client = IMAPClient({}, {})
    wire = Mock()
    wire.uid.return_value = ("OK", [(b"1 (BODY[] {4}", b"fake"), b" UID 42)"])
    client._imap_client = wire
    assert client.fetch_uid(42) == b"fake"


@pytest.mark.django_db
def test_timeout_recovery_preserves_saved_uid_and_retries_pending(mailbox):
    p = processor_for([1, 2, 3])
    p.imap_client.fetch_uid.side_effect = lambda uid, header=False: (
        (_ for _ in ()).throw(SoftTimeLimitExceeded())
        if uid == 2 and not header
        else str(uid).encode()
    )
    q = Mock()
    with pytest.raises(SoftTimeLimitExceeded):
        run(mailbox, p, q)
    assert EmailMessage.objects.filter(mailbox=mailbox).count() == 1
    assert receipt_for(mailbox, p, 1)["completed"]
    assert not receipt_for(mailbox, p, 2)["completed"]
    p.imap_client.disconnect.assert_called_once_with(abort=True)
    p2 = processor_for([1, 2, 3])
    result = run(mailbox, p2, q)
    assert result["status"] == "completed"
    assert result["emails_processed"] == 2
    assert all(c.args[0] != 1 for c in p2.imap_client.fetch_uid.call_args_list)
    assert q.call_count == 3
    assert EmailMessage.objects.filter(mailbox=mailbox).count() == 3
    p3 = processor_for([1, 2, 3])
    assert run(mailbox, p3)["emails_processed"] == 0
    p3.imap_client.fetch_uid.assert_not_called()


@pytest.mark.django_db
def test_transient_disconnect_reconnects_once_and_retries_uid(mailbox):
    p = processor_for([1, 2])
    p.imap_client.fetch_uid.side_effect = [
        b"1",
        IMAPConnectionLost("disconnect"),
        b"1",
        b"2",
        b"2",
    ]
    result = run(mailbox, p)
    assert result["status"] == "completed"
    assert result["emails_processed"] == 2
    assert p.imap_client.select_mailbox.call_count == 2


@pytest.mark.django_db
def test_new_uid_epoch_does_not_skip_reused_uid(mailbox):
    assert run(mailbox, processor_for([1]))["emails_processed"] == 1
    p = processor_for([1], validity=2)
    p.email_parser.header_identity.side_effect = None
    p.email_parser.header_identity.return_value = ("qa-99", "<qa-99>")
    p.email_parser.parse_from_bytes.return_value = message(99)
    p.email_parser.parse_from_bytes.side_effect = None
    assert run(mailbox, p)["emails_processed"] == 1
    assert EmailMessage.objects.filter(mailbox=mailbox).count() == 2


@pytest.mark.django_db
def test_failed_save_is_not_acknowledged_and_later_mail_progresses(mailbox):
    p = processor_for([1, 2, 3])
    save = Mock(wraps=EmailSaveService())
    real_save = EmailSaveService().save_email

    def save_one(user, data, **kwargs):
        if data["message_id"] == "qa-2":
            raise ValueError("synthetic save error")
        return real_save(user, data, **kwargs)

    save.save_email.side_effect = save_one
    result = run(mailbox, p, save=save)
    assert result["status"] == "partial_failure"
    assert result["pending"] == 1
    assert result["emails_processed"] == 2
    retry = receipt_for(mailbox, p, 2)
    assert not retry["completed"]
    assert retry["attempts"] == 1
    make_due(mailbox, p, 2)
    new = processor_for([1, 2, 3, 4])
    assert run(mailbox, new)["emails_processed"] == 2
    assert EmailMessage.objects.filter(mailbox=mailbox).count() == 4


@pytest.mark.django_db
def test_initial_legacy_header_match_skips_body_without_deleting(mailbox):
    EmailSaveService().save_email(mailbox.user_id, message(1), mailbox=mailbox)
    p = processor_for([1])
    p.email_parser.header_identity.side_effect = None
    p.email_parser.header_identity.return_value = ("qa-1", "<qa-1>")
    p.imap_client.imap_config = {"delete_after_fetch": True}
    assert run(mailbox, p)["emails_processed"] == 0
    p.imap_client.fetch_uid.assert_called_once_with(1, header=True)
    p.imap_client.delete_uid.assert_not_called()
    assert receipt_for(mailbox, p, 1)["completed"]


@pytest.mark.django_db
def test_filtered_mail_not_deleted_and_scope_change_rechecks_it(mailbox):
    p = processor_for([1, 2])
    p.filter_config = {"subject_any": ["invoice"]}
    p._wanted.side_effect = [False, True]
    p.imap_client.imap_config = {"delete_after_fetch": True}
    assert run(mailbox, p)["emails_processed"] == 1
    p.imap_client.delete_uid.assert_called_once_with(2)
    p2 = processor_for([1, 2])
    assert run(mailbox, p2)["emails_processed"] == 1
    assert EmailMessage.objects.filter(mailbox=mailbox).count() == 2


@pytest.mark.django_db
def test_thousand_mail_backlog_bounded_and_no_repeat_fetch(
    mailbox, monkeypatch
):
    monkeypatch.setattr(
        "threadline.services.imap_sync.MAILBOX_BUDGET_SECONDS", 3600
    )
    queue = Mock()
    uids = range(1, 1001)
    for index in range(10):
        p = processor_for(uids)
        result = run(mailbox, p, queue)
        assert result["emails_processed"] == 100
        assert result["pending"] == 1000 - (index + 1) * 100
        assert result["status"] == ("partial" if index < 9 else "completed")
        assert len(p.imap_client.fetch_uid.call_args_list) == 200
        assert min(
            c.args[0] for c in p.imap_client.fetch_uid.call_args_list
        ) == (index * 100 + 1)
    assert queue.call_count == 1000
    assert EmailMessage.objects.filter(mailbox=mailbox).count() == 1000
    p = processor_for(uids)
    assert run(mailbox, p, queue)["status"] == "completed"
    p.imap_client.fetch_uid.assert_not_called()


@pytest.mark.django_db
def test_partial_does_not_clear_prior_failure_or_mark_success(mailbox):
    _record_mailbox_failure(mailbox, "IMAP task timed out")
    _record_mailbox_partial(mailbox)
    mailbox.refresh_from_db()
    assert mailbox.last_success_at is None
    assert mailbox.last_error == "IMAP task timed out"
    assert mailbox.consecutive_failures == 1


@pytest.mark.django_db
def test_missing_attachment_rolls_back_message_and_receipt(mailbox):
    p = processor_for([1])
    p.email_parser.parse_from_bytes.side_effect = None
    data = message(1)
    data["attachments"] = [
        {"filename": "missing.pdf", "file_path": "/missing/test-only.pdf"}
    ]
    p.email_parser.parse_from_bytes.return_value = data
    result = run(mailbox, p)
    assert result["status"] == "partial_failure"
    assert not EmailMessage.objects.filter(mailbox=mailbox).exists()
    assert not receipt_for(mailbox, p, 1)["completed"]


@pytest.mark.django_db
def test_delete_failure_retries_only_delete_not_body(mailbox):
    p = processor_for([1])
    p.imap_client.imap_config = {"delete_after_fetch": True}
    p.imap_client.delete_uid.side_effect = IMAPConnectionLost("test")
    queue = Mock()
    result = run(mailbox, p, queue)
    assert result["status"] == "partial_failure"
    receipt = receipt_for(mailbox, p, 1)
    assert receipt["completed"] and receipt["delete_pending"]
    make_due(mailbox, p, 1)
    p2 = processor_for([1])
    p2.imap_client.imap_config = {"delete_after_fetch": True}
    assert run(mailbox, p2, queue)["status"] == "completed"
    p2.imap_client.fetch_uid.assert_not_called()
    p2.imap_client.delete_uid.assert_called_once_with(1)
    assert queue.call_count == 1


@pytest.mark.django_db
def test_task_soft_timeout_stops_remaining_mailboxes(mailbox):
    second = EmailMailbox.objects.create(
        user=mailbox.user,
        imap_host="second.example.invalid",
        username="qa@example.invalid",
        password="test-only",
    )
    with (
        patch("threadline.tasks.email_fetch.TaskTracer") as tracer,
        patch(
            "threadline.tasks.email_fetch.fetch_user_imap_emails",
            side_effect=SoftTimeLimitExceeded(),
        ) as fetch,
        patch(
            "threadline.tasks.email_fetch.fetchable_mailboxes",
            return_value=[mailbox, second],
        ),
    ):
        with pytest.raises(SoftTimeLimitExceeded):
            imap_email_fetch()
    assert fetch.call_count == 1
    mailbox.refresh_from_db()
    second.refresh_from_db()
    assert mailbox.last_error == "IMAP task timed out"
    assert mailbox.last_success_at is None
    assert second.last_fetched_at is None
    tracer.return_value.fail_task.assert_called_once()


@pytest.mark.django_db
def test_task_partial_failure_does_not_block_healthy_mailbox(mailbox):
    second = EmailMailbox.objects.create(
        user=mailbox.user,
        imap_host="second.example.invalid",
        username="qa@example.invalid",
        password="test-only",
    )
    with (
        patch("threadline.tasks.email_fetch.TaskTracer") as tracer,
        patch(
            "threadline.tasks.email_fetch.fetch_user_imap_emails",
            side_effect=[
                {"status": "partial_failure", "errors": 1, "pending": 3},
                {"status": "completed", "emails_processed": 1},
            ],
        ) as fetch,
        patch(
            "threadline.tasks.email_fetch.fetchable_mailboxes",
            return_value=[mailbox, second],
        ),
    ):
        result = imap_email_fetch()
    assert fetch.call_count == 2
    assert result["status"] == "partial_failure"
    mailbox.refresh_from_db()
    second.refresh_from_db()
    assert mailbox.last_error
    assert mailbox.last_success_at is None
    assert second.last_success_at is not None
    tracer.return_value.fail_task.assert_called_once()


@pytest.mark.django_db
def test_oldest_mailbox_is_prioritized(mailbox):
    mailbox.last_fetched_at = timezone.now()
    mailbox.save(update_fields=["last_fetched_at"])
    second = EmailMailbox.objects.create(
        user=mailbox.user,
        imap_host="another.example.invalid",
        username="qa@example.invalid",
        password="test-only",
    )
    ids = list(fetchable_mailboxes().values_list("pk", flat=True))
    assert ids.index(second.pk) < ids.index(mailbox.pk)


def test_legacy_header_identity_matches_real_flanker_parser(tmp_path):
    parser = EmailFlankerParser(str(tmp_path))
    header = (
        b"Subject: QA test\r\nFrom: sender@example.invalid\r\n"
        b"To: qa@example.invalid\r\n"
        b"Date: Thu, 24 Dec 2026 06:30:00 +0000\r\n"
        b"Message-ID: <qa-header-identity@example.invalid>\r\n\r\n"
    )
    parsed = parser.parse_from_bytes(header + b"fake body")
    assert parser.header_identity(header) == (
        parsed["message_id"],
        parsed["raw_message_id"],
    )


@pytest.mark.django_db
def test_disabling_delete_cancels_pending_without_retrieval(mailbox):
    p = processor_for([1])
    p.imap_client.imap_config = {"delete_after_fetch": True}
    p.imap_client.delete_uid.side_effect = IMAPConnectionLost("test")
    assert run(mailbox, p)["status"] == "partial_failure"
    p2 = processor_for([1])
    assert run(mailbox, p2)["status"] == "completed"
    p2.imap_client.fetch_uid.assert_not_called()
    p2.imap_client.delete_uid.assert_not_called()
    assert not receipt_for(mailbox, p2, 1)["delete_pending"]


@pytest.mark.django_db
def test_cache_loss_preserves_durable_progress_and_history(mailbox):
    first = processor_for([1, 2])
    q = Mock()
    assert run(mailbox, first, q)["emails_processed"] == 2
    before = list(EmailMessage.objects.filter(mailbox=mailbox).values())
    cache.clear()
    second = processor_for([1, 2, 3])
    result = run(mailbox, second, q)
    assert result["emails_processed"] == 1
    assert q.call_count == 3
    for uid in (1, 2):
        assert [
            c.kwargs.get("header")
            for c in second.imap_client.fetch_uid.call_args_list
            if c.args[0] == uid
        ] == []
    assert (
        list(
            EmailMessage.objects.filter(
                pk__in=[item["id"] for item in before]
            ).values()
        )
        == before
    )


@pytest.mark.django_db
def test_malformed_header_has_stable_identity_without_receipt(mailbox):
    first = processor_for([1])
    first.email_parser.header_identity.side_effect = None
    first.email_parser.header_identity.return_value = None
    assert run(mailbox, first)["emails_processed"] == 1
    saved = EmailMessage.objects.get(mailbox=mailbox)
    receipt_query(mailbox, first, 1).delete()
    second = processor_for([1])
    second.email_parser.header_identity.side_effect = None
    second.email_parser.header_identity.return_value = None
    assert run(mailbox, second)["emails_processed"] == 0
    second.imap_client.fetch_uid.assert_called_once_with(1, header=True)
    assert EmailMessage.objects.get(mailbox=mailbox).pk == saved.pk


@pytest.mark.django_db
def test_stale_receipt_cannot_skip_missing_db_message(mailbox):
    first = processor_for([1])
    assert run(mailbox, first)["emails_processed"] == 1
    EmailMessage.objects.filter(mailbox=mailbox).delete()
    second = processor_for([1])
    assert run(mailbox, second)["emails_processed"] == 1
    assert EmailMessage.objects.filter(mailbox=mailbox).count() == 1


@pytest.mark.django_db
def test_cache_eviction_does_not_starve_new_messages(
    mailbox, monkeypatch
):
    monkeypatch.setattr("threadline.services.imap_sync.BATCH_SIZE", 2)
    first = processor_for([1, 2, 3, 4])
    assert run(mailbox, first)["emails_processed"] == 2
    cache.clear()
    second = processor_for([1, 2, 3, 4])
    assert run(mailbox, second)["emails_processed"] == 2
    assert set(
        c.args[0] for c in second.imap_client.fetch_uid.call_args_list
    ) == {3, 4}
    third = processor_for([1, 2, 3, 4])
    assert run(mailbox, third)["status"] == "completed"
    third.imap_client.fetch_uid.assert_not_called()
    assert EmailMessage.objects.filter(mailbox=mailbox).count() == 4


@pytest.mark.django_db
def test_interrupted_scan_recovers_uids_no_longer_matching_search(mailbox):
    first = processor_for([1, 2, 3])
    first.imap_client.fetch_uid.side_effect = SoftTimeLimitExceeded()
    with pytest.raises(SoftTimeLimitExceeded):
        run(mailbox, first)
    second = processor_for([])
    result = run(mailbox, second)
    assert result["status"] == "completed"
    assert result["emails_processed"] == 3
    assert EmailMessage.objects.filter(mailbox=mailbox).count() == 3


@pytest.mark.django_db
def test_delete_retry_survives_progress_cache_loss(mailbox):
    first = processor_for([1])
    first.imap_client.imap_config = {"delete_after_fetch": True}
    first.imap_client.delete_uid.side_effect = IMAPConnectionLost("test")
    assert run(mailbox, first)["status"] == "partial_failure"
    make_due(mailbox, first, 1)
    cache.clear()
    second = processor_for([])
    second.imap_client.imap_config = {"delete_after_fetch": True}
    assert run(mailbox, second)["status"] == "completed"
    second.imap_client.delete_uid.assert_called_once_with(1)
    second.imap_client.fetch_uid.assert_not_called()


def test_strict_parser_rejects_body_extraction_error(tmp_path):
    parser = EmailFlankerParser(str(tmp_path))
    parser.strict_fetch = True
    part = Mock()
    part.body = b"example"
    part.content_type.params.get.side_effect = RuntimeError("bad body")
    with pytest.raises(RuntimeError, match="bad body"):
        parser._get_part_content(part)



@pytest.mark.django_db
def test_slow_body_is_interrupted_by_mailbox_budget(mailbox, monkeypatch):
    monkeypatch.setattr(
        "threadline.services.imap_sync.MAILBOX_BUDGET_SECONDS", 0.2
    )
    processor = processor_for([1, 2])

    def slow_fetch(uid, header=False):
        if not header:
            time.sleep(2)
        return str(uid).encode()

    processor.imap_client.fetch_uid.side_effect = slow_fetch
    started = time.monotonic()
    result = run(mailbox, processor)
    assert time.monotonic() - started < 1.5
    assert result["status"] == "partial_failure"
    assert result["pending"] == 2
    processor.imap_client.disconnect.assert_called_once_with(abort=True)
    assert EmailMessage.objects.filter(mailbox=mailbox).count() == 0
    assert IMAPSyncReceipt.objects.filter(mailbox=mailbox).count() == 2


@pytest.mark.django_db
def test_slow_uid_does_not_starve_later_messages(mailbox, monkeypatch):
    monkeypatch.setattr(
        "threadline.services.imap_sync.MAILBOX_BUDGET_SECONDS", 0.2
    )
    first = processor_for([1, 2])

    def slow_fetch(uid, header=False):
        if uid == 1 and not header:
            time.sleep(2)
        return str(uid).encode()

    first.imap_client.fetch_uid.side_effect = slow_fetch
    run(mailbox, first)
    second = processor_for([1, 2])
    second.imap_client.fetch_uid.side_effect = slow_fetch
    assert run(mailbox, second)["emails_processed"] == 1
    assert EmailMessage.objects.get(mailbox=mailbox).message_id == "qa-2"


@pytest.mark.django_db
def test_distinct_message_ids_with_same_header_hash_are_not_lost(mailbox):
    first = processor_for([1])
    assert run(mailbox, first)["emails_processed"] == 1
    second = processor_for([2])
    second.imap_client.imap_config = {"delete_after_fetch": True}
    second.email_parser.header_identity.side_effect = None
    second.email_parser.header_identity.return_value = ("qa-1", "<qa-2>")
    second.email_parser.parse_from_bytes.side_effect = None
    data = message(2)
    data["message_id"] = "qa-1"
    second.email_parser.parse_from_bytes.return_value = data
    assert run(mailbox, second)["emails_processed"] == 1
    assert EmailMessage.objects.filter(mailbox=mailbox).count() == 2
    second.imap_client.delete_uid.assert_called_once_with(2)



@pytest.mark.django_db
def test_actual_imap_socket_slow_literal_allows_next_uid(
    mailbox, monkeypatch
):
    """A loopback IMAP server stalls during a literal, not a mocked FETCH."""
    seen = []

    class Wire(socketserver.StreamRequestHandler):
        def handle(self):
            self.wfile.write(b"* OK QA IMAP ready\r\n")
            for line in self.rfile:
                tag, _, command = line.rstrip().partition(b" ")
                seen.append(command)
                if command.startswith(b"CAPABILITY"):
                    self.wfile.write(b"* CAPABILITY IMAP4rev1\r\n")
                elif command.startswith(b"EXAMINE"):
                    self.wfile.write(
                        b"* 2 EXISTS\r\n"
                        b"* OK [UIDVALIDITY 1] current epoch\r\n"
                    )
                elif command.startswith(b"UID SEARCH"):
                    self.wfile.write(b"* SEARCH 1 2\r\n")
                elif command.startswith(b"UID FETCH"):
                    uid = command.split()[2]
                    if uid == b"1" and b"BODY.PEEK[]" in command:
                        self.wfile.write(
                            b"* 1 FETCH (UID 1 BODY[] {1000}\r\n1"
                        )
                        self.wfile.flush()
                        time.sleep(2)
                        return
                    section = (
                        b"HEADER" if b"HEADER" in command else b""
                    )
                    self.wfile.write(
                        b"* " + uid + b" FETCH (UID " + uid
                        + b" BODY[" + section + b"] {1}\r\n"
                        + uid + b")\r\n"
                    )
                elif command.startswith(b"LOGOUT"):
                    self.wfile.write(b"* BYE QA close\r\n")
                    self.wfile.write(tag + b" OK logout\r\n")
                    return
                self.wfile.write(tag + b" OK QA success\r\n")

    with socketserver.ThreadingTCPServer(("127.0.0.1", 0), Wire) as server:
        server.daemon_threads = True
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        config = {
            "imap_host": "127.0.0.1",
            "imap_port": server.server_address[1],
            "imap_ssl_port": server.server_address[1],
            "use_ssl": False,
            "username": "synthetic",
            "password": "test-only",
        }
        monkeypatch.setattr(
            "threadline.services.imap_sync.MAILBOX_BUDGET_SECONDS", 0.8
        )
        try:
            first = processor_for([1, 2])
            first.imap_client = IMAPClient(config, {})
            started = time.monotonic()
            assert run(mailbox, first)["status"] == "partial_failure"
            assert time.monotonic() - started < 1.8
            assert first.imap_client._imap_client is None
            assert not any(cmd.startswith(b"LOGOUT") for cmd in seen)
            assert not any(cmd.startswith(b"UID FETCH 2") for cmd in seen)

            second = processor_for([1, 2])
            second.imap_client = IMAPClient(config, {})
            assert run(mailbox, second)["emails_processed"] == 1
            assert EmailMessage.objects.get(mailbox=mailbox).message_id == (
                "qa-2"
            )
        finally:
            server.shutdown()
            thread.join(timeout=2)
