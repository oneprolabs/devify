"""Synthetic DRF endpoint regression; never sends HTTP to local 18080."""
import hashlib
from pathlib import Path

import pytest
from django.contrib.auth.models import User
from django.core.files.uploadedfile import SimpleUploadedFile
from rest_framework.test import APIClient

import spaces
from chat_domain.models import Message, MessagePart
from chat_domain.tests.test_media import make_team
from chat_ingestion.models import UploadBatch
from chat_ingestion.tests.archives import (
    DEFAULT_CONVERSATIONS,
    DEFAULT_MESSAGES,
    build_archive,
    default_manifest,
)


def upload(client, space, platform, key, content):
    created = client.post(
        f"/api/v1/spaces/{space.pk}/chat/uploads",
        {
            "source_type": platform,
            "idempotency_key": key,
            "archive_sha256": hashlib.sha256(content).hexdigest(),
            "archive_size": len(content),
        },
        format="json",
    )
    assert created.status_code == 201, created.data
    batch = UploadBatch.objects.get(pk=created.data["data"]["id"])
    base = f"/api/v1/chat/uploads/{batch.pk}"
    received = client.put(
        f"{base}/archive",
        {
            "archive": SimpleUploadedFile(
                "archive.zip", content, "application/zip",
            ),
        },
        format="multipart",
    )
    assert received.status_code == 200, received.data
    completed = client.post(f"{base}/complete")
    assert completed.status_code == 200, completed.data
    batch.refresh_from_db()
    assert batch.status == UploadBatch.Status.COMPLETED, completed.data
    return batch


@pytest.mark.django_db
def test_portable_upload_and_protected_media(settings, tmp_path):
    settings.CHAT_UPLOAD_ARCHIVE_DIR = str(tmp_path / "archives")
    settings.CHAT_MEDIA_DIR = str(tmp_path / "media")
    settings.CHAT_AVATAR_DIR = str(tmp_path / "avatars")
    settings.CHAT_UPLOAD_PARSE_INLINE = True
    settings.CHAT_UPLOAD_ANALYSIS_INLINE = True
    settings.CHAT_ANALYSIS_LLM_ENABLED = False
    owner = User.objects.create_user(username="synthetic-212-owner")
    outsider = User.objects.create_user(username="synthetic-212-outsider")
    space = make_team(owner, "synthetic-212-space")
    other_space = make_team(outsider, "synthetic-212-other")
    client = APIClient()
    client.force_authenticate(owner)
    outsider_client = APIClient()
    outsider_client.force_authenticate(outsider)

    platform = "signal"
    schema = "chat.v1"
    payloads = {
        "image": ("photo.png", b"\x89PNG\r\n\x1a\nsynthetic"),
        "audio": ("voice.wav", b"RIFF\x04\x00\x00\x00WAVE"),
        "video": ("clip.mp4", b"\x00\x00\x00\x18ftypisom"),
        "file": ("document.pdf", b"%PDF-1.4\nsynthetic"),
    }
    messages, parts, media = [], [], {}
    for number, kind in enumerate(("text", *payloads), 1):
        key = f"synthetic:{number}"
        messages.append(dict(
            DEFAULT_MESSAGES[0], message_key=key,
            source_message_id=str(number), source_order=number,
            direction="outgoing" if kind == "audio" else "incoming",
            sender_key="wx-self" if kind == "audio" else "source-sender",
        ))
        part = dict(
            conversation_id="group-a", message_key=key, part_key="p0",
            kind=kind, ordinal=0,
        )
        if kind == "text":
            part["text"] = "Synthetic normalized proof"
        else:
            file, blob = payloads[kind]
            path = f"media/{file}"
            media[path] = blob
            part["upload_item_path"] = path
        parts.append(part)
    archive = build_archive(
        manifest=default_manifest(
            1, len(messages), platform=platform, schema_version=schema,
            source_namespace="synthetic-connector-account",
        ),
        conversations=DEFAULT_CONVERSATIONS, messages=messages, parts=parts,
        media=media,
    )
    historical_text = build_archive(
        manifest=default_manifest(
            1, 1, platform=platform, schema_version=schema,
            source_namespace="synthetic-connector-account",
        ),
        conversations=DEFAULT_CONVERSATIONS, messages=messages[:1],
        parts=parts[:1], media={},
    )
    upload(client, space, platform, "historical-text", historical_text)
    historical_part = MessagePart.objects.get(
        message__conversation__space=space, kind="text",
    )
    historical_media = build_archive(
        manifest=default_manifest(
            1, 1, platform=platform, schema_version=schema,
            source_namespace="synthetic-connector-account",
        ),
        conversations=DEFAULT_CONVERSATIONS, messages=messages[1:2],
        parts=[{
            "conversation_id": "group-a", "message_key": "synthetic:2",
            "part_key": "text-0", "kind": "text", "ordinal": 0,
            "text": "[图片]",
        }], media={},
    )
    upload(client, space, platform, "historical-media", historical_media)
    original = Message.objects.get(
        conversation__space=space, source_message_id="2",
    )
    upload(client, space, platform, "synthetic-v1", archive)
    assert Message.objects.get(
        conversation__space=space, source_message_id="2",
    ).pk == original.pk
    saved = {
        part.kind: part for part in MessagePart.objects.filter(
            message__conversation__space=space, part_key='p0',
        )
    }
    assert set(saved) == {"text", *payloads}
    assert saved["audio"].message.direction == "outgoing"
    assert saved["text"].message.direction == "incoming"
    assert saved["text"].pk == historical_part.pk
    assert saved["text"].text == "Synthetic normalized proof"
    assert MessagePart.objects.filter(
        message__conversation__space=space,
    ).count() == 6
    conversation = saved["text"].message.conversation_id
    listing = client.get(
        f"/api/v1/spaces/{space.pk}/conversations/{conversation}/messages"
    )
    assert listing.status_code == 200
    rows = listing.data["data"]["list"]
    addresses = {
        m["media_url"]
        for row in rows for m in row["media"]
    }
    assert len(addresses) == 4
    assert all("/chat-media/" in address for address in addresses)
    for kind, (_name, blob) in payloads.items():
        part = saved[kind]
        assert part.media_sha256 == hashlib.sha256(blob).hexdigest(), kind
        path = f"/api/v1/spaces/{space.pk}/chat-media/{part.media_sha256}"
        response = client.get(path)
        assert response.status_code == 200, kind
        assert b"".join(response.streaming_content) == blob
        assert APIClient().get(path).status_code in (401, 403)
        assert outsider_client.get(path).status_code in (403, 404)
        false_scope = path.replace(str(space.pk), str(other_space.pk), 1)
        assert outsider_client.get(false_scope).status_code == 404

    missing_image = build_archive(
        manifest=default_manifest(
            1, 1, platform=platform, schema_version=schema,
            source_namespace="synthetic-connector-account",
        ),
        conversations=DEFAULT_CONVERSATIONS, messages=messages[1:2],
        parts=[{
            **{k: v for k, v in parts[1].items() if k != "upload_item_path"},
            "binding_state": "missing",
        }], media={},
    )
    upload(client, space, platform, "cached-file-purged", missing_image)
    saved["image"].refresh_from_db()
    assert saved["image"].binding_state == "available"

    fixture = (
        Path(spaces.__file__).parent
        / "tests/fixtures/desktop-runtime/whatsapp.zip"
    )
    whatsapp = fixture.read_bytes()
    upload(client, space, "whatsapp", "synthetic-legacy-wa", whatsapp)
    legacy = MessagePart.objects.filter(
        message__conversation__space=space,
        message__conversation__platform="whatsapp",
    )
    first = set(legacy.values_list("pk", flat=True))
    assert first
    upload(client, space, "whatsapp", "synthetic-legacy-wa-reimport", whatsapp)
    assert set(legacy.values_list("pk", flat=True)) == first
