import hashlib
import json
from pathlib import Path
from unittest.mock import patch

import pytest
from celery.app.task import Task
from django.contrib.auth.models import User
from django.core.files.uploadedfile import SimpleUploadedFile
from django_celery_beat.models import CrontabSchedule, PeriodicTask
from rest_framework.test import APIClient

from chat_analysis.models import AnalysisJob
from chat_domain.models import (
    Conversation,
    ConversationAvatar,
    ConversationIdentity,
    Message,
    MessageOrigin,
    MessagePart,
    SenderAvatar,
)
from chat_ingestion.models import UploadBatch, UploadItem
from chat_ingestion.tests.archives import (
    DEFAULT_CONVERSATIONS,
    DEFAULT_PARTS,
    build_archive,
    default_manifest,
)
from spaces.models import Space, SpaceMembership

pytestmark = [pytest.mark.django_db, pytest.mark.integration]


@pytest.fixture(autouse=True)
def archive_storage(settings, tmp_path):
    settings.CHAT_UPLOAD_ARCHIVE_DIR = str(tmp_path / "chat_archives")
    settings.CHAT_AVATAR_DIR = str(tmp_path / "chat_avatars")


def make_team(owner, slug="parse-team"):
    space = Space.objects.create(
        name="Parse Team",
        slug=slug,
        kind=Space.Kind.TEAM,
        owner=owner,
    )
    SpaceMembership.objects.create(
        space=space, user=owner, role=SpaceMembership.Role.OWNER
    )
    return space


def auth_client(user):
    client = APIClient()
    client.force_authenticate(user=user)
    return client


def start_upload(client, space, key, content):
    created = client.post(
        f"/api/v1/spaces/{space.pk}/chat/uploads",
        {"source_type": "wechat", "idempotency_key": key},
        format="json",
    )
    assert created.status_code == 201
    batch = UploadBatch.objects.get(pk=created.data["data"]["id"])
    uploaded = client.put(
        f"/api/v1/chat/uploads/{batch.pk}/archive",
        {
            "archive": SimpleUploadedFile(
                "package.zip", content, content_type="application/zip"
            )
        },
        format="multipart",
    )
    assert uploaded.status_code == 200
    return batch


def complete(client, batch):
    return client.post(f"/api/v1/chat/uploads/{batch.pk}/complete")


@pytest.mark.parametrize("enabled", [True, False])
def test_completed_batch_does_not_start_analysis_outside_schedule(
    enabled, django_capture_on_commit_callbacks
):
    cron = CrontabSchedule.objects.create(minute="0")
    PeriodicTask.objects.update_or_create(
        name="chat-analysis-run-due-scheduled-analysis",
        defaults={
            "task": "chat_analysis.tasks.run_due_scheduled_analysis_task",
            "crontab": cron,
            "interval": None,
            "enabled": enabled,
        },
    )
    owner = User.objects.create_user(username="parse-analysis-wake")
    space = make_team(owner, "parse-analysis-wake")
    client = auth_client(owner)
    batch = start_upload(client, space, "wake", build_archive())
    sent = []

    def deliver(task, args=None, kwargs=None, **options):
        sent.append(task.name)

    with patch.object(Task, "apply_async", deliver):
        with django_capture_on_commit_callbacks(execute=True):
            assert complete(client, batch).status_code == 200
            batch.refresh_from_db()
            assert batch.status == UploadBatch.Status.COMPLETED
            assert sent == []
        with django_capture_on_commit_callbacks(execute=True):
            complete(client, batch)
    assert sent == []
    assert not AnalysisJob.objects.filter(space=space).exists()


def test_batch_refreshes_conversation_counters_once(monkeypatch):
    import chat_domain.services as services
    calls = []
    original = services.refresh_conversation_counters

    def record(conversation):
        calls.append(conversation.pk)
        return original(conversation)

    monkeypatch.setattr(services, "refresh_conversation_counters", record)
    owner = User.objects.create_user(username="batch-counter-owner")
    space = make_team(owner, "batch-counter")
    batch = start_upload(
        auth_client(owner), space, "batch-counter", build_archive()
    )
    assert complete(auth_client(owner), batch).status_code == 200
    assert len(calls) == len(set(calls)) == 1
    assert Conversation.objects.get(space=space).message_count == 2


def test_batch_allocates_message_sequence_once_per_conversation():
    from django.db import connection
    from django.test.utils import CaptureQueriesContext
    owner = User.objects.create_user(username="batch-sequence-owner")
    space = make_team(owner, "batch-sequence")
    client = auth_client(owner)
    batch = start_upload(client, space, "batch-sequence", build_archive())
    with CaptureQueriesContext(connection) as queries:
        assert complete(client, batch).status_code == 200
    scans = [
        q for q in queries.captured_queries
        if q["sql"].upper().startswith("SELECT MAX(")
        and "ingest_seq" in q["sql"].lower()
    ]
    assert len(scans) == 1
    assert list(Message.objects.filter(conversation__space=space).order_by(
        "ingest_seq"
    ).values_list("ingest_seq", flat=True)) == [1, 2]


def test_batch_sequence_handles_duplicates_between_new_messages():
    owner = User.objects.create_user(username="sequence-duplicate-owner")
    space = make_team(owner, "sequence-duplicate")
    client = auth_client(owner)
    records = [
        {"conversation_id": "group-a", "message_key": key}
        for key in ("first", "first", "second")
    ]
    batch = start_upload(
        client, space, "sequence-duplicate",
        build_archive(messages=records, parts=[], media={}),
    )
    assert complete(client, batch).status_code == 200
    batch.refresh_from_db()
    assert (batch.message_count, batch.duplicate_count) == (2, 1)
    assert list(Message.objects.filter(conversation__space=space).order_by(
        "ingest_seq"
    ).values_list("ingest_seq", flat=True)) == [1, 2]


def test_parse_error_rolls_back_before_recording_failure(monkeypatch):
    from django.db import transaction

    from chat_ingestion import parsing
    owner = User.objects.create_user(username="broken-transaction-owner")
    space = make_team(owner, "broken-transaction")
    batch = start_upload(
        auth_client(owner), space, "broken-transaction", build_archive()
    )
    batch.status = UploadBatch.Status.PROCESSING
    batch.save(update_fields=("status",))

    def fail(_batch):
        transaction.set_rollback(True)
        raise parsing.ArchiveParseError("invalid archive")

    monkeypatch.setattr(parsing, "_parse_locked", fail)
    parsing.parse_archive(batch)
    batch.refresh_from_db()
    assert batch.status == UploadBatch.Status.FAILED
    assert batch.error_message == "invalid archive"


def test_database_error_marks_batch_failed_after_rollback(monkeypatch):
    from django.db import OperationalError, transaction

    from chat_ingestion import parsing
    owner = User.objects.create_user(username="database-error-owner")
    space = make_team(owner, "database-error")
    batch = start_upload(
        auth_client(owner), space, "database-error", build_archive()
    )
    batch.status = UploadBatch.Status.PROCESSING
    batch.save(update_fields=("status",))

    def fail(_batch):
        transaction.set_rollback(True)
        raise OperationalError("database error")

    monkeypatch.setattr(parsing, "_parse_locked", fail)
    parsing.parse_archive(batch, retry_transient=True)
    batch.refresh_from_db()
    assert batch.status == UploadBatch.Status.FAILED


def test_complete_parses_archive_into_conversations_messages_and_parts():
    owner = User.objects.create_user(username="parse-owner")
    space = make_team(owner)
    client = auth_client(owner)
    batch = start_upload(client, space, "parse-batch", build_archive())

    response = complete(client, batch)

    assert response.status_code == 200
    data = response.data["data"]
    assert data["status"] == UploadBatch.Status.COMPLETED
    assert data["message_count"] == 2
    assert data["duplicate_count"] == 0
    assert {item["path"] for item in data["items"]} >= {
        "manifest.json",
        "conversations.jsonl",
        "messages.jsonl",
        "message_parts.jsonl",
        "media/photo.png",
    }

    conversation = Conversation.objects.get(space=space)
    assert conversation.platform == Conversation.Platform.WECHAT
    assert conversation.source_namespace == "account:local-account-1"
    assert conversation.source_conversation_id == "group-a"
    assert conversation.title == "项目群"
    assert conversation.kind == Conversation.Kind.GROUP
    assert conversation.message_count == 2
    assert Message.objects.filter(conversation=conversation).count() == 2

    text_part = MessagePart.objects.get(
        message__message_key="srv:1", part_key="p0"
    )
    assert text_part.kind == MessagePart.Kind.TEXT
    assert text_part.text == "早上好"
    image_part = MessagePart.objects.get(
        message__message_key="srv:2", part_key="p0"
    )
    assert image_part.kind == MessagePart.Kind.IMAGE
    assert image_part.upload_item.path == "media/photo.png"
    assert image_part.binding_state == MessagePart.BindingState.AVAILABLE

    origins = MessageOrigin.objects.filter(message__conversation=conversation)
    assert origins.count() == 2
    assert {origin.parser_version for origin in origins} == {"wechat.v1"}
    assert not AnalysisJob.objects.filter(conversation=conversation).exists()


def test_reimport_dedupes_messages_and_records_new_origins():
    owner = User.objects.create_user(username="parse-reimport-owner")
    space = make_team(owner, slug="parse-reimport-team")
    client = auth_client(owner)
    content = build_archive()

    first = start_upload(client, space, "parse-first", content)
    assert complete(client, first).status_code == 200
    second = start_upload(client, space, "parse-second", content)
    response = complete(client, second)

    assert response.status_code == 200
    second.refresh_from_db()
    assert second.message_count == 0
    assert second.duplicate_count == 2
    assert Conversation.objects.count() == 1
    assert Message.objects.count() == 2
    # Both batches contribute an origin for each message; messages stay 2.
    assert MessageOrigin.objects.count() == 4
    item = UploadItem.objects.get(batch=second, path="messages.jsonl")
    assert item.status == UploadItem.Status.DUPLICATE


def test_complete_resumes_a_stuck_processing_batch():
    owner = User.objects.create_user(username="parse-resume-owner")
    space = make_team(owner, slug="parse-resume-team")
    client = auth_client(owner)
    batch = start_upload(client, space, "parse-resume", build_archive())
    batch.status = UploadBatch.Status.PROCESSING
    batch.save(update_fields=("status", "updated_at"))

    response = complete(client, batch)

    assert response.status_code == 200
    assert response.data["data"]["status"] == UploadBatch.Status.COMPLETED
    assert Message.objects.count() == 2


def test_manifest_count_mismatch_fails_the_whole_batch():
    owner = User.objects.create_user(username="parse-count-owner")
    space = make_team(owner, slug="parse-count-team")
    client = auth_client(owner)
    manifest = default_manifest(1, 3)
    batch = start_upload(
        client,
        space,
        "parse-count",
        build_archive(manifest=manifest),
    )

    response = complete(client, batch)

    assert response.status_code == 422
    assert "manifest counts 3 messages" in response.data["detail"]
    batch.refresh_from_db()
    assert batch.status == UploadBatch.Status.FAILED
    assert batch.error_message
    assert Conversation.objects.count() == 0
    assert Message.objects.count() == 0
    assert UploadItem.objects.filter(batch=batch).count() == 0


def test_unsafe_archive_path_is_rejected():
    owner = User.objects.create_user(username="parse-path-owner")
    space = make_team(owner, slug="parse-path-team")
    client = auth_client(owner)
    batch = start_upload(
        client,
        space,
        "parse-path",
        build_archive(media={"../escape.txt": b"nope"}),
    )

    response = complete(client, batch)

    assert response.status_code == 422
    assert "Unsafe archive member path" in response.data["detail"]
    assert UploadBatch.objects.get(pk=batch.pk).status == (
        UploadBatch.Status.FAILED
    )
    assert Conversation.objects.count() == 0


def test_conversation_outside_declared_scope_is_rejected():
    owner = User.objects.create_user(username="parse-scope-owner")
    space = make_team(owner, slug="parse-scope-team")
    client = auth_client(owner)
    manifest = default_manifest(1, 2)
    manifest["scope"] = {"conversation_ids": ["group-b"]}
    batch = start_upload(
        client,
        space,
        "parse-scope",
        build_archive(manifest=manifest),
    )

    response = complete(client, batch)

    assert response.status_code == 422
    assert "outside the declared scope" in response.data["detail"]


def test_manifest_platform_must_match_batch():
    owner = User.objects.create_user(username="parse-platform-owner")
    space = make_team(owner, slug="parse-platform-team")
    client = auth_client(owner)
    manifest = default_manifest(
        1, 2, schema_version="line.v1", platform="line"
    )
    batch = start_upload(
        client,
        space,
        "parse-platform",
        build_archive(manifest=manifest),
    )

    response = complete(client, batch)

    assert response.status_code == 422
    assert "does not match the upload batch" in response.data["detail"]


def test_part_cannot_reference_an_unknown_message():
    owner = User.objects.create_user(username="parse-part-owner")
    space = make_team(owner, slug="parse-part-team")
    client = auth_client(owner)
    parts = [
        {
            "conversation_id": "group-a",
            "message_key": "srv:missing",
            "part_key": "p0",
            "kind": "text",
            "text": "orphan",
        }
    ]
    batch = start_upload(
        client,
        space,
        "parse-part",
        build_archive(parts=parts),
    )

    response = complete(client, batch)

    assert response.status_code == 422
    assert "unknown message" in response.data["detail"]


def test_missing_media_is_kept_as_an_explicit_gap():
    owner = User.objects.create_user(username="parse-media-owner")
    space = make_team(owner, slug="parse-media-team")
    client = auth_client(owner)
    batch = start_upload(
        client,
        space,
        "parse-media",
        build_archive(media={}),
    )

    response = complete(client, batch)

    assert response.status_code == 200
    image_part = MessagePart.objects.get(
        message__message_key="srv:2", part_key="p0"
    )
    assert image_part.upload_item is None
    assert image_part.binding_state == MessagePart.BindingState.MISSING


def test_manifest_cannot_choose_space_or_uploader():
    owner = User.objects.create_user(username="parse-space-owner")
    other = User.objects.create_user(username="parse-space-other")
    space = make_team(owner, slug="parse-space-team")
    other_space = make_team(other, slug="parse-space-other-team")
    client = auth_client(owner)
    manifest = default_manifest(
        1,
        2,
        space_id=str(other_space.pk),
        uploaded_by_id=other.pk,
    )
    batch = start_upload(
        client,
        space,
        "parse-space",
        build_archive(manifest=manifest),
    )

    response = complete(client, batch)

    assert response.status_code == 200
    conversation = Conversation.objects.get()
    assert conversation.space_id == space.pk
    batch.refresh_from_db()
    assert batch.space_id == space.pk
    assert batch.uploaded_by_id == owner.pk
    assert not Conversation.objects.filter(space=other_space).exists()


def test_failed_import_can_be_retried_with_a_corrected_archive():
    owner = User.objects.create_user(username="parse-retry-owner")
    space = make_team(owner, slug="parse-retry-team")
    client = auth_client(owner)
    batch = start_upload(
        client,
        space,
        "parse-retry",
        build_archive(manifest=default_manifest(1, 3)),
    )

    failed = complete(client, batch)
    assert failed.status_code == 422

    corrected = client.put(
        f"/api/v1/chat/uploads/{batch.pk}/archive",
        {
            "archive": SimpleUploadedFile(
                "package.zip", build_archive(), content_type="application/zip"
            )
        },
        format="multipart",
    )
    assert corrected.status_code == 200

    retried = complete(client, batch)

    assert retried.status_code == 200
    batch.refresh_from_db()
    assert batch.status == UploadBatch.Status.COMPLETED
    assert batch.error_message == ""
    assert batch.message_count == 2
    assert Message.objects.count() == 2


def test_origin_file_records_a_second_source_for_the_same_message():
    owner = User.objects.create_user(username="parse-origin-owner")
    space = make_team(owner, slug="parse-origin-team")
    client = auth_client(owner)
    origins = [
        {
            "conversation_id": "group-a",
            "message_key": "srv:1",
            "locator_key": "offset:42",
            "parser_version": "wechat.v1",
            "upload_item_path": "raw/export.json",
            "record_locator": {"offset": 42},
        }
    ]
    batch = start_upload(
        client,
        space,
        "parse-origin",
        build_archive(
            origins=origins,
            extra={"raw/export.json": b"{}"},
            media={},
        ),
    )

    response = complete(client, batch)

    assert response.status_code == 200
    origin = MessageOrigin.objects.get(locator_key="offset:42")
    assert origin.upload_item.path == "raw/export.json"
    assert origin.record_locator == {"offset": 42}
    assert (
        MessageOrigin.objects.filter(message__message_key="srv:1").count() == 2
    )


def test_messages_without_ids_dedupe_by_locator_and_file_hash():
    owner = User.objects.create_user(username="parse-no-id-owner")
    space = make_team(owner, slug="parse-no-id-team")
    client = auth_client(owner)
    messages = [
        {
            "conversation_id": "group-a",
            "sender_key": "wx-a",
            "occurred_at": "2026-10-20T09:00:00+08:00",
        },
        {
            "conversation_id": "group-a",
            "sender_key": "wx-self",
            "occurred_at": "2026-10-20T09:05:00+08:00",
        },
    ]
    content = build_archive(messages=messages, parts=[], media={})

    first = start_upload(client, space, "parse-no-id-1", content)
    assert complete(client, first).status_code == 200
    second = start_upload(client, space, "parse-no-id-2", content)
    response = complete(client, second)

    assert response.status_code == 200
    keys = set(Message.objects.values_list("message_key", flat=True))
    assert len(keys) == 2
    assert all(key.startswith("loc:") for key in keys)
    second.refresh_from_db()
    assert second.message_count == 0
    assert second.duplicate_count == 2


def test_repeated_complete_on_a_completed_batch_is_idempotent():
    owner = User.objects.create_user(username="parse-idempotent-owner")
    space = make_team(owner, slug="parse-idempotent-team")
    client = auth_client(owner)
    batch = start_upload(client, space, "parse-idempotent", build_archive())

    first = complete(client, batch)
    second = complete(client, batch)

    assert first.status_code == 200
    assert second.status_code == 200
    assert second.data["data"]["status"] == UploadBatch.Status.COMPLETED
    assert second.data["data"]["message_count"] == 2
    assert Message.objects.count() == 2
    assert Conversation.objects.count() == 1
    assert MessageOrigin.objects.count() == 2


def test_duplicate_message_key_inside_one_package_is_counted_as_duplicate():
    owner = User.objects.create_user(username="parse-dup-key-owner")
    space = make_team(owner, slug="parse-dup-key-team")
    client = auth_client(owner)
    duplicated = [
        {
            "conversation_id": "group-a",
            "message_key": "srv:1",
            "sender_key": "wx-a",
            "occurred_at": "2026-10-20T09:00:00+08:00",
        },
        {
            "conversation_id": "group-a",
            "message_key": "srv:1",
            "sender_key": "wx-a",
            "occurred_at": "2026-10-20T09:00:00+08:00",
        },
    ]
    batch = start_upload(
        client,
        space,
        "parse-dup-key",
        build_archive(messages=duplicated, parts=[], media={}),
    )

    response = complete(client, batch)

    assert response.status_code == 200
    batch.refresh_from_db()
    assert Message.objects.count() == 1
    assert batch.message_count == 1
    assert batch.duplicate_count == 1


def test_duplicate_conversation_record_in_one_package_is_rejected():
    owner = User.objects.create_user(username="parse-dup-conv-owner")
    space = make_team(owner, slug="parse-dup-conv-team")
    client = auth_client(owner)
    conversations = [
        {"conversation_id": "group-a", "title": "项目群"},
        {"conversation_id": "group-a", "title": "项目群（重复）"},
    ]
    batch = start_upload(
        client,
        space,
        "parse-dup-conv",
        build_archive(
            conversations=conversations, messages=[], parts=[], media={}
        ),
    )

    response = complete(client, batch)

    assert response.status_code == 422
    assert "duplicate conversation" in response.data["detail"]
    assert Conversation.objects.count() == 0


def test_same_conversation_id_in_another_namespace_merges_into_one():
    owner = User.objects.create_user(username="parse-namespace-owner")
    member = User.objects.create_user(username="parse-namespace-member")
    space = make_team(owner, slug="parse-namespace-team")
    SpaceMembership.objects.create(
        space=space, user=member, role=SpaceMembership.Role.USER,
    )
    client = auth_client(owner)

    first = start_upload(client, space, "parse-ns-1", build_archive())
    assert complete(client, first).status_code == 200
    other_manifest = default_manifest(1, 2, source_namespace="account:other")
    other_conversations = [
        {**DEFAULT_CONVERSATIONS[0], "self_sender_key": "wx-other"},
    ]
    other_client = auth_client(member)
    second = start_upload(
        other_client,
        space,
        "parse-ns-2",
        build_archive(
            manifest=other_manifest, conversations=other_conversations,
        ),
    )
    response = complete(other_client, second)

    assert response.status_code == 200
    # The account is not part of the conversation identity any more, so the
    # second export lands on the same group and its messages are duplicates.
    conversation = Conversation.objects.get(space=space)
    assert set(ConversationIdentity.objects.filter(
        conversation=conversation,
    ).values_list("user_id", "sender_key")) == {
        (owner.pk, "wx-self"), (member.pk, "wx-other"),
    }
    assert conversation.messages.count() == 2
    second.refresh_from_db()
    assert second.message_count == 0
    assert second.duplicate_count == 2


@pytest.mark.parametrize(
    "overrides, message",
    [
        (
            {"messages": [{"conversation_id": "group-a", "message_key": 5}]},
            "must be a string",
        ),
        (
            {
                "messages": [
                    {
                        "conversation_id": "group-a",
                        "message_key": "k",
                        "occurred_at": 123,
                    }
                ]
            },
            "ISO-8601",
        ),
        (
            {
                "messages": [
                    {
                        "conversation_id": "group-a",
                        "message_key": "k",
                        "source_order": True,
                    }
                ]
            },
            "must be an integer",
        ),
        (
            {
                "messages": [
                    {
                        "conversation_id": "group-a",
                        "message_key": "k",
                        "direction": "sideways",
                    }
                ]
            },
            "unsupported value",
        ),
        (
            {"messages": [{"message_key": "k"}]},
            "'conversation_id' is required",
        ),
        (
            {
                "messages": [
                    {"conversation_id": "group-a", "message_key": "k" * 501}
                ]
            },
            "exceeds 500 characters",
        ),
    ],
)
def test_invalid_message_fields_fail_the_whole_batch(overrides, message):
    owner = User.objects.create_user(username="parse-fields-owner")
    space = make_team(owner, slug="parse-fields-team")
    client = auth_client(owner)
    payload = {"messages": overrides["messages"], "parts": [], "media": {}}
    batch = start_upload(
        client,
        space,
        "parse-fields-" + str(abs(hash(message))),
        build_archive(**payload),
    )

    response = complete(client, batch)

    assert response.status_code == 422
    assert message in response.data["detail"]
    assert Message.objects.count() == 0


@pytest.mark.parametrize("manifest_timezone", ["", "Asia/Shanghai"])
def test_naive_timestamp_is_rejected_whatever_the_manifest_says(
    manifest_timezone,
):
    """Timestamps must carry an offset; the manifest timezone is metadata.

    Interpreting a naive value in the manifest or server timezone would shift
    imported messages by hours, so the package is rejected instead.
    """

    owner = User.objects.create_user(username="parse-tz-owner")
    space = make_team(owner, slug="parse-tz-team")
    client = auth_client(owner)
    manifest = default_manifest(1, 1, timezone=manifest_timezone)
    messages = [
        {
            "conversation_id": "group-a",
            "message_key": "srv:1",
            "occurred_at": "2026-10-20T09:00:00",
        }
    ]
    batch = start_upload(
        client,
        space,
        "parse-tz-" + (manifest_timezone or "none"),
        build_archive(
            manifest=manifest, messages=messages, parts=[], media={}
        ),
    )

    response = complete(client, batch)

    assert response.status_code == 422
    assert "must include a timezone offset" in response.data["detail"]
    assert Message.objects.count() == 0


def test_part_parent_must_appear_before_its_child():
    owner = User.objects.create_user(username="parse-parent-owner")
    space = make_team(owner, slug="parse-parent-team")
    client = auth_client(owner)
    parts = [
        {
            "conversation_id": "group-a",
            "message_key": "srv:1",
            "part_key": "child",
            "parent_part_key": "parent",
            "kind": "text",
            "text": "child",
        },
        {
            "conversation_id": "group-a",
            "message_key": "srv:1",
            "part_key": "parent",
            "kind": "text",
            "text": "parent",
        },
    ]
    batch = start_upload(
        client,
        space,
        "parse-parent",
        build_archive(parts=parts, media={}),
    )

    response = complete(client, batch)

    assert response.status_code == 422
    assert "must appear before its child" in response.data["detail"]


def test_origin_must_reference_a_file_in_the_archive():
    owner = User.objects.create_user(username="parse-origin-missing-owner")
    space = make_team(owner, slug="parse-origin-missing-team")
    client = auth_client(owner)
    origins = [
        {
            "conversation_id": "group-a",
            "message_key": "srv:1",
            "locator_key": "offset:7",
            "upload_item_path": "raw/missing.json",
        }
    ]
    batch = start_upload(
        client,
        space,
        "parse-origin-missing",
        build_archive(origins=origins, media={}),
    )

    response = complete(client, batch)

    assert response.status_code == 422
    assert "origin file is not part of the archive" in response.data["detail"]


def test_complete_stores_conversation_and_sender_avatars(settings):
    owner = User.objects.create_user(username="parse-avatar-owner")
    space = make_team(owner, slug="parse-avatar-team")
    client = auth_client(owner)
    group_png = b"\x89PNG\r\n\x1a\n" + b"group-avatar"
    sender_jpeg = b"\xff\xd8\xff\xe0" + b"sender-avatar"
    avatars = [
        {
            "scope": "conversation",
            "conversation_id": "group-a",
            "upload_item_path": "media/avatars/group.png",
        },
        {
            "scope": "sender",
            "sender_key": "wx-a",
            "upload_item_path": "media/avatars/sender.jpg",
        },
    ]
    extra = {
        "avatars.jsonl": "".join(
            json.dumps(record, ensure_ascii=False) + "\n" for record in avatars
        ),
        "media/avatars/group.png": group_png,
        "media/avatars/sender.jpg": sender_jpeg,
    }
    batch = start_upload(
        client, space, "parse-avatars", build_archive(extra=extra)
    )

    response = complete(client, batch)

    assert response.status_code == 200
    conversation = Conversation.objects.get(
        space=space, source_conversation_id="group-a"
    )
    conversation_avatar = ConversationAvatar.objects.get(
        conversation=conversation
    )
    assert conversation_avatar.content_type == "image/png"
    assert conversation_avatar.sha256 == hashlib.sha256(group_png).hexdigest()
    sender_avatar = SenderAvatar.objects.get(space=space, sender_key="wx-a")
    assert sender_avatar.content_type == "image/jpeg"
    stored = Path(settings.CHAT_AVATAR_DIR) / conversation_avatar.sha256
    assert stored.read_bytes() == group_png


def test_avatar_that_is_not_an_image_fails_the_batch():
    owner = User.objects.create_user(username="parse-avatar-bad-owner")
    space = make_team(owner, slug="parse-avatar-bad-team")
    client = auth_client(owner)
    avatars = [
        {
            "scope": "conversation",
            "conversation_id": "group-a",
            "upload_item_path": "media/avatars/broken.png",
        }
    ]
    extra = {
        "avatars.jsonl": json.dumps(avatars[0], ensure_ascii=False) + "\n",
        "media/avatars/broken.png": b"not an image",
    }
    batch = start_upload(
        client, space, "parse-avatars-bad", build_archive(extra=extra)
    )

    response = complete(client, batch)

    assert response.status_code == 422
    assert "Unsupported avatar image" in response.data["detail"]
    assert not ConversationAvatar.objects.filter(
        conversation__space=space
    ).exists()


def test_voice_transcript_part_is_ingested_without_audio_upload():
    owner = User.objects.create_user(username="parse-voice-owner")
    space = make_team(owner, slug="parse-voice-team")
    client = auth_client(owner)
    parts = [
        {
            "conversation_id": "group-a",
            "message_key": "srv:1",
            "part_key": "voice-1",
            "kind": "audio",
            "ordinal": 0,
            "binding_state": "missing",
            "source_locator": {"source": "wechat_voice", "server_id": "42"},
        },
        {
            "conversation_id": "group-a",
            "message_key": "srv:1",
            "part_key": "voice-transcript-42",
            "kind": "text",
            "ordinal": 1,
            "text": "明天下午三点开会",
            "source_locator": {
                "source": "wechat_voice_transcript",
                "server_id": "42",
            },
            "source_header": {"engine": "whisper", "language": "zh"},
        },
        *DEFAULT_PARTS[1:],
    ]
    batch = start_upload(
        client, space, "parse-voice", build_archive(parts=parts)
    )

    response = complete(client, batch)

    assert response.status_code == 200
    message = Message.objects.get(message_key="srv:1")
    audio = MessagePart.objects.get(message=message, part_key="voice-1")
    transcript = MessagePart.objects.get(
        message=message, part_key="voice-transcript-42"
    )
    assert audio.kind == MessagePart.Kind.AUDIO
    assert audio.binding_state == MessagePart.BindingState.MISSING
    assert transcript.kind == MessagePart.Kind.TEXT
    assert transcript.text == "明天下午三点开会"
    assert transcript.source_header["engine"] == "whisper"
