"""HTTP contract and persistence tests for explicit WeChat share imports."""

import hashlib
import io
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from threading import Barrier
from unittest.mock import patch

import pytest
from django.core.files.uploadedfile import SimpleUploadedFile
from django.db import close_old_connections, connection
from django.utils import timezone
from PIL import Image
from rest_framework.test import APIClient

from threadline.models import EmailAttachment, EmailMessage
from threadline.services.processing_control import set_processing_paused
from threadline.utils.email.service import EmailSaveService

pytestmark = [pytest.mark.integration, pytest.mark.django_db(transaction=True)]
BODY = "任务\n\n保留原文换行 [图片]\n编号见图"
QUEUE = "threadline.tasks.email_merge.process_email_merge.apply_async"


def image_bytes(color="red"):
    data = io.BytesIO()
    Image.new("RGB", (64, 40), color).save(data, format="PNG")
    return data.getvalue()


def fingerprint(body, *images):
    raw = body.encode("utf-8")
    digest = hashlib.sha256(b"aimychats-wechat-share-v1\0")
    digest.update(len(raw).to_bytes(8, "big"))
    digest.update(raw)
    for item in sorted(hashlib.sha256(i).digest() for i in images):
        digest.update(item)
    return digest.hexdigest()


def submit(user, body=BODY, images=(), key=None, **extra):
    client = APIClient()
    client.force_authenticate(user)
    data = {
        "text_content": body,
        "idempotency_key": key or fingerprint(body, *images),
        **extra,
    }
    if images:
        data["images"] = [
            SimpleUploadedFile(f"{i}.jpg", raw, "image/jpeg")
            for i, raw in enumerate(images)
        ]
    return client.post(
        "/api/v1/threadlines/wechat-share", data, format="multipart"
    )


@pytest.fixture
def owner(django_user_model, settings, tmp_path):
    settings.EMAIL_ATTACHMENT_DIR = str(tmp_path / "attachments")
    return django_user_model.objects.create_user("share-owner", password="x")


def test_complete_record_and_files_are_committed_before_queue(owner):
    picture = image_bytes()

    def dispatch(*, args, **kwargs):
        assert not connection.in_atomic_block
        email = EmailMessage.objects.get(pk=int(args[0]))
        assert email.text_content == BODY
        assert email.space.personal_owner_id == owner.pk
        assert email.attachments.count() == 1
        attachment = email.attachments.get()
        assert attachment.content_type == "image/png"
        assert attachment.filename == "0.jpg"
        assert attachment.safe_filename.endswith(".png")
        assert Path(attachment.file_path).read_bytes() == picture
        with Image.open(attachment.file_path) as decoded:
            decoded.load()
            assert decoded.size == (64, 40)

    with patch(QUEUE, side_effect=dispatch) as queue:
        response = submit(owner, images=(picture,), user_id=999)
        assert response.status_code == 201, response.data
        data = response.data["data"]
        assert data["user_id"] == owner.pk
        assert data["source"] == "wechat_share"
        assert data["attachment_count"] == 1
        assert data["content_fingerprint"] == fingerprint(BODY, picture)
        assert data["status"] == "processing"
        repeated = submit(owner, images=(picture,))
        assert repeated.status_code == 200
        assert repeated.data["data"]["uuid"] == data["uuid"]
        queue.assert_called_once()
    assert EmailMessage.objects.filter(user=owner).count() == 1


def test_image_analysis_uses_current_share_context(owner, tmp_path):
    picture = image_bytes()
    source = tmp_path / "source.png"
    source.write_bytes(picture)
    metadata = {
        "filename": source.name,
        "file_path": str(source),
        "content_type": "image/png",
        "file_size": len(picture),
    }

    def mail_attachment(message_id):
        email = EmailMessage.objects.create(
            user=owner, message_id=message_id, received_at=timezone.now()
        )
        return EmailSaveService().process_attachments(
            owner.pk, email, [metadata], strict=True
        )[0]

    mail = mail_attachment("first-mail")
    mail.llm_content = "Meaning in the original email"
    mail.ocr_content = "Original email OCR"
    mail.save()
    with patch(QUEUE):
        first = submit(owner, images=(picture,))
        assert first.status_code == 201
        attachment = EmailAttachment.objects.get(
            email_message__uuid=first.data["data"]["uuid"]
        )
        assert attachment.llm_content is None
        assert attachment.ocr_content is None
        attachment.llm_content = "Meaning in the first share"
        attachment.ocr_content = "First share OCR"
        attachment.save()

        second = submit(owner, "A different task", images=(picture,))
        assert second.status_code == 201
        attachment = EmailAttachment.objects.get(
            email_message__uuid=second.data["data"]["uuid"]
        )
        assert attachment.llm_content is None
        assert attachment.ocr_content is None
        assert Path(attachment.file_path).read_bytes() == picture

    later_mail = mail_attachment("later-mail")
    assert later_mail.llm_content == mail.llm_content
    assert later_mail.ocr_content == mail.ocr_content


def test_scope_is_user_and_same_key_different_content_is_conflict(
    owner, django_user_model
):
    second = django_user_model.objects.create_user("share-other", password="x")
    picture = image_bytes()
    key = fingerprint(BODY, picture)
    with patch(QUEUE) as queue:
        a = submit(owner, images=(picture,))
        b = submit(second, images=(picture,))
        assert a.status_code == b.status_code == 201
        assert a.data["data"]["uuid"] != b.data["data"]["uuid"]
        paths = list(
            EmailAttachment.objects.values_list("file_path", flat=True)
        )
        assert len(paths) == len(set(paths)) == 2
        assert submit(owner, "changed", (picture,), key).status_code == 409
        assert queue.call_count == 2


def test_image_order_and_duplicate_multiplicity(owner):
    a, b = image_bytes(), image_bytes("blue")
    with patch(QUEUE) as queue:
        first = submit(owner, images=(a, b, a))
        second = submit(owner, images=(b, a, a))
        assert first.status_code == 201
        assert second.status_code == 200
        assert second.data["data"]["uuid"] == first.data["data"]["uuid"]
        assert second.data["data"]["attachment_count"] == 3
        queue.assert_called_once()


def test_invalid_image_returns_error_without_record(owner):
    with patch(QUEUE) as queue:
        response = submit(owner, images=(b"\x89PNG\r\n\x1a\ninvalid",))
        assert response.status_code == 400
        assert response.data["error_code"] == "invalid_image"
        assert not EmailMessage.objects.filter(user=owner).exists()
        queue.assert_not_called()


def test_paused_import_is_complete_and_parked(owner):
    set_processing_paused(owner, True)
    with patch(QUEUE) as queue:
        response = submit(owner, images=(image_bytes(),))
        assert response.status_code == 201
        assert response.data["data"]["status"] == "fetched"
        assert response.data["data"]["attachment_count"] == 1
        queue.assert_not_called()


def test_enqueue_failure_keeps_receipt_and_existing_retry(owner):
    picture = image_bytes()
    with patch(QUEUE, side_effect=RuntimeError("fake broker unavailable")):
        response = submit(owner, images=(picture,))
    assert response.status_code == 201
    assert response.data["data"]["status"] == "failed"
    record = EmailMessage.objects.get(uuid=response.data["data"]["uuid"])
    assert Path(record.attachments.get().file_path).read_bytes() == picture
    with patch(QUEUE) as queue:
        repeated = submit(owner, images=(picture,))
        assert repeated.status_code == 200
        assert repeated.data["data"]["uuid"] == str(record.uuid)
        queue.assert_not_called()


def test_storage_failure_rolls_back_and_retry_recovers(owner, settings):
    from threadline.utils.email.service import EmailSaveService

    original = EmailSaveService._materialize_attachment_file

    def fail_after_write(self, *args, **kwargs):
        original(self, *args, **kwargs)
        raise OSError("injected storage failure")

    with patch(QUEUE) as queue:
        with patch.object(
            EmailSaveService, "_materialize_attachment_file", fail_after_write
        ):
            response = submit(owner, images=(image_bytes(),))
        assert response.status_code == 503
        assert response.data["error_code"] == "storage_failed"
        assert not EmailMessage.objects.filter(user=owner).exists()
        assert not list(Path(settings.EMAIL_ATTACHMENT_DIR).rglob("*"))
        queue.assert_not_called()
        assert submit(owner, images=(image_bytes(),)).status_code == 201
        queue.assert_called_once()


def test_concurrent_import_is_one_record(owner):
    if connection.vendor == "sqlite":
        pytest.skip("Requires row-level locking on MariaDB or PostgreSQL")
    start = Barrier(2)

    def run():
        close_old_connections()
        try:
            start.wait(timeout=10)
            response = submit(owner, images=(image_bytes(),))
            return response.status_code, response.data["data"]["uuid"]
        finally:
            close_old_connections()

    with patch(QUEUE) as queue:
        with ThreadPoolExecutor(max_workers=2) as pool:
            first, second = list(pool.map(lambda _: run(), range(2)))
        assert sorted([first[0], second[0]]) == [200, 201]
        assert first[1] == second[1]
        queue.assert_called_once()


def test_unauthenticated_is_denied(owner):
    response = APIClient().post(
        "/api/v1/threadlines/wechat-share",
        {"text_content": BODY, "idempotency_key": fingerprint(BODY)},
        format="multipart",
    )
    assert response.status_code in (401, 403)
    assert not EmailMessage.objects.filter(user=owner).exists()


def test_legacy_text_import_exact_retry_is_not_duplicated(owner):
    from django.utils import timezone

    marker = f"wechat-share-{fingerprint(BODY)}@import.invalid"
    existing = EmailMessage.objects.create(
        user=owner,
        message_id=marker,
        subject="微信分享",
        sender="wechat-share@import.invalid",
        recipients="wechat-share@import.invalid",
        received_at=timezone.now(),
        text_content=BODY,
        status="success",
    )
    with patch(QUEUE) as queue:
        response = submit(owner)
        assert response.status_code == 200
        assert response.data["data"]["uuid"] == str(existing.uuid)
        queue.assert_not_called()


def test_image_plan_limit_keeps_existing_quota(owner):
    from types import SimpleNamespace

    subscription = SimpleNamespace(
        plan=SimpleNamespace(metadata={"max_attachment_count": 0})
    )
    with (
        patch(
            "threadline.services.wechat_share.SubscriptionService"
            ".get_active_subscription",
            return_value=subscription,
        ),
        patch(QUEUE) as queue,
    ):
        response = submit(owner, images=(image_bytes(),))
        assert response.status_code == 403
        assert response.data["error_code"] == "quota"
        assert not EmailMessage.objects.filter(user=owner).exists()
        queue.assert_not_called()


def test_oversize_image_and_text_and_count_rejected(owner, monkeypatch):
    from threadline.services import wechat_share

    with patch(QUEUE) as queue:
        monkeypatch.setattr(wechat_share, "MAX_IMAGE", 4)
        assert submit(owner, images=(image_bytes(),)).status_code == 413
        monkeypatch.setattr(wechat_share, "MAX_TEXT", 4)
        assert submit(owner).status_code == 413
        monkeypatch.setattr(wechat_share, "MAX_TEXT", 1024)
        monkeypatch.setattr(wechat_share, "MAX_IMAGES", 1)
        assert (
            submit(owner, images=(image_bytes(), image_bytes())).status_code
            == 413
        )
        assert not EmailMessage.objects.filter(user=owner).exists()
        queue.assert_not_called()


def test_http_total_limit_rejects_before_parsing(owner, monkeypatch):
    from threadline.views import wechat_share

    monkeypatch.setattr(wechat_share, "MAX_HTTP_BODY", 32)
    with patch(QUEUE) as queue:
        result = submit(owner, images=(image_bytes(),))
        assert result.status_code == 413
        assert result.data["error_code"] == "invalid_share"
        assert not EmailMessage.objects.filter(user=owner).exists()
        queue.assert_not_called()


def test_detail_provenance_is_server_owned_and_private(
    owner, django_user_model
):
    other = django_user_model.objects.create_user("share-detail-other")
    with patch(QUEUE):
        result = submit(owner)
    uuid = result.data["data"]["uuid"]
    client = APIClient()
    client.force_authenticate(owner)
    detail = client.get(f"/api/v1/threadlines/{uuid}")
    assert detail.status_code == 200
    assert detail.data["data"]["source"] == "wechat_share"
    client.force_authenticate(other)
    assert client.get(f"/api/v1/threadlines/{uuid}").status_code == 404

    # An email sender or subject can imitate the compatibility placeholder;
    # only the durable import receipt establishes the true origin.
    from django.utils import timezone

    email = EmailMessage.objects.create(
        user=owner,
        message_id="ordinary-message@example.invalid",
        sender="wechat-share@import.invalid",
        recipients="qa@example.invalid",
        subject="微信分享 / WeChat share",
        text_content=BODY,
        received_at=timezone.now(),
    )
    client.force_authenticate(owner)
    detail = client.get(f"/api/v1/threadlines/{email.uuid}")
    assert detail.status_code == 200
    assert detail.data["data"]["source"] == "email"


def test_share_replay_delivers_once_to_each_configured_mock_target(owner):
    from types import SimpleNamespace
    from unittest.mock import Mock

    from relay.models import RelayDelivery, RelayEvent, RelaySubscription
    from relay.services.dispatcher import RelayDispatcher
    from relay.services.publisher import RelayEventPublisher

    image = image_bytes()
    with patch(QUEUE) as queue:
        first = submit(owner, images=(image,))
        replay = submit(owner, images=(image,))
        assert first.status_code == 201 and replay.status_code == 200
        assert first.data["data"]["uuid"] == replay.data["data"]["uuid"]
        queue.assert_called_once()
    message = EmailMessage.objects.get(uuid=first.data["data"]["uuid"])
    adapters = {}
    for target in ("github_issue", "jira", "feishu_bitable"):
        RelaySubscription.objects.create(
            user=owner,
            name=f"QA {target}",
            target_type=target,
            enabled=True,
        )
        adapter = Mock()
        adapter.deliver.return_value = SimpleNamespace(
            external_id=f"mock-{target}",
            external_url=f"https://example.invalid/{target}",
            metadata={},
        )
        adapters[target] = adapter

    state = {
        "id": message.pk,
        "user_id": owner.pk,
        "summary_title": "Synthetic WeChat image review",
        "summary_content": "Review the attached image.",
        "todos": [{"content": "Review image", "owner": ""}],
        "attachments": [{"filename": message.attachments.get().filename}],
        "trigger_source": "wechat_share",
    }
    # The real relay publisher and dispatcher are exercised. Only broker
    # dispatch and the three external adapters are simulated.
    with (
        patch("relay.tasks.process_relay_event.delay") as enqueue,
        patch(
            "relay.services.adapters.RelayAdapterRegistry.get_adapter",
            side_effect=lambda target: adapters[target],
        ),
    ):
        event = RelayEventPublisher.publish_workflow_completed(
            email=message,
            state=state,
        )
        assert RelayDispatcher.dispatch_event(event)["success"] == 3
        same_event = RelayEventPublisher.publish_workflow_completed(
            email=message,
            state={**state, "trigger_source": "api_retry"},
        )
        assert same_event.pk == event.pk
        assert RelayDispatcher.dispatch_event(same_event)["skipped"] == 3
        enqueue.assert_called_once()
    assert RelayEvent.objects.filter(email_message=message).count() == 1
    assert (
        RelayDelivery.objects.filter(event=event, status="success").count()
        == 3
    )
    for adapter in adapters.values():
        adapter.deliver.assert_called_once()
