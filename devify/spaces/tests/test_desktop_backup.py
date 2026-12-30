import copy

import pytest
from django.contrib.auth.models import User
from rest_framework.test import APIClient

from accounts.models import DesktopDevice
from spaces.models import DesktopBackupConfig, DesktopConfigReceipt
from spaces.services import SpaceBootstrapService

pytestmark = pytest.mark.django_db


@pytest.fixture
def fixture():
    user = User.objects.create_user(username="desktop-config-owner")
    space = SpaceBootstrapService.ensure_personal_space(user)
    DesktopDevice.objects.create(
        user=user, device_id="desktop", status="active"
    )
    client = APIClient()
    client.force_authenticate(user=user)
    payload = dict(
        schema_version=1,
        device_id="desktop",
        mutation_id="mutation-1",
        local_revision=1,
        target=dict(platform="wechat", source_account_id="local-source"),
        payload=dict(
            setup_state="completed",
            enabled=True,
            usernames=["chat"],
            initial_ranges={"chat": dict(since=100, until=None)},
            sync_interval_seconds=1800,
            backup=dict(
                mode="interval",
                times=["18:00"],
                window_enabled=False,
                window_mode="deny",
                window_start="23:00",
                window_end="07:00",
                days=[0, 1, 2, 3, 4, 5, 6],
                wifi_only=True,
                attachments="text",
            ),
        ),
    )
    return client, space, payload


def test_save_and_lost_response_retry_do_not_reapply_old_settings(fixture):
    client, space, payload = fixture
    url = f"/api/v1/spaces/{space.pk}/desktop/sync-config"
    first = client.put(url, payload, format="json")
    assert first.status_code == 200, first.data
    newer = copy.deepcopy(payload)
    newer.update(mutation_id="mutation-2", local_revision=2)
    newer["payload"]["enabled"] = False
    assert client.put(url, newer, format="json").status_code == 200
    assert client.put(url, payload, format="json").data == first.data
    assert DesktopBackupConfig.objects.get().completed["enabled"] is False
    assert DesktopConfigReceipt.objects.count() == 2


def test_draft_keeps_completed_config_and_other_target(fixture):
    client, space, payload = fixture
    url = f"/api/v1/spaces/{space.pk}/desktop/sync-config"
    assert client.put(url, payload, format="json").status_code == 200
    draft = copy.deepcopy(payload)
    draft["mutation_id"] = "draft"
    draft["payload"]["setup_state"] = "draft"
    draft["payload"]["usernames"] = []
    draft["payload"]["initial_ranges"] = {}
    assert client.put(url, draft, format="json").status_code == 200
    row = DesktopBackupConfig.objects.get()
    assert row.completed["usernames"] == ["chat"]
    assert row.draft["usernames"] == []
    other = copy.deepcopy(payload)
    other["mutation_id"] = "whatsapp"
    other["target"]["platform"] = "whatsapp"
    assert client.put(url, other, format="json").status_code == 200
    assert DesktopBackupConfig.objects.count() == 2


def test_secrets_unknown_fields_and_key_reuse_rejected(fixture):
    client, space, payload = fixture
    url = f"/api/v1/spaces/{space.pk}/desktop/sync-config"
    for field in ["enc_key", "key_ref", "path"]:
        bad = copy.deepcopy(payload)
        bad["payload"][field] = "secret"
        assert client.put(url, bad, format="json").status_code == 400
    assert client.put(url, payload, format="json").status_code == 200
    changed = copy.deepcopy(payload)
    changed["payload"]["enabled"] = False
    assert client.put(url, changed, format="json").status_code == 409
    assert DesktopBackupConfig.objects.get().completed["enabled"] is True


def test_scope_and_device_authorization(fixture):
    client, space, payload = fixture
    url = f"/api/v1/spaces/{space.pk}/desktop/sync-config"
    payload["device_id"] = "someone-else"
    assert client.put(url, payload, format="json").status_code == 403
    outsider = User.objects.create_user(username="desktop-config-outsider")
    client.force_authenticate(user=outsider)
    assert client.put(url, payload, format="json").status_code == 404
    assert DesktopBackupConfig.objects.count() == 0


def test_opaque_conversation_keys_are_not_transformed(fixture):
    client, space, payload = fixture
    payload["payload"]["usernames"] = ["wxid_Test_123", "44987027346@chatroom"]
    payload["payload"]["initial_ranges"] = {
        "wxid_Test_123": {"since": 100, "until": None}
    }
    response = client.put(
        f"/api/v1/spaces/{space.pk}/desktop/sync-config",
        payload,
        format="json",
    )
    assert response.status_code == 200, response.data
    assert (
        "wxid_Test_123"
        in DesktopBackupConfig.objects.get().completed["initial_ranges"]
    )


def test_precise_recovery_is_scoped_to_owner_device_and_source(fixture):
    from chat_ingestion.models import UploadBatch

    client, space, payload = fixture
    user = space.owner
    batch = UploadBatch.objects.create(
        space=space,
        uploaded_by=user,
        source_type="wechat",
        source_account_id="local-source",
        device_id="desktop",
        idempotency_key="original",
        status="uploading",
    )
    url = f"/api/v1/spaces/{space.pk}/chat/uploads/recovery"
    args = {
        "device_id": "desktop",
        "source_account_id": "local-source",
        "idempotency_key": "original",
    }
    response = client.get(url, args)
    assert response.status_code == 200, response.data
    assert response.data["data"]["batch"]["id"] == batch.pk
    args["source_account_id"] = "other-source"
    assert client.get(url, args).data["data"]["batch"] is None
    args["device_id"] = "foreign-device"
    assert client.get(url, args).status_code == 403


def test_existing_upload_retry_ignores_new_upload_quota(fixture):
    from unittest.mock import patch

    client, space, data = fixture
    url = f"/api/v1/spaces/{space.pk}/chat/uploads"
    payload = {
        "source_type": "wechat",
        "source_account_id": "local-source",
        "device_id": "desktop",
        "idempotency_key": "original",
        "archive_sha256": "a" * 64,
        "archive_size": 123,
    }
    first = client.post(url, payload, format="json")
    assert first.status_code == 201, first.data
    with patch(
        "chat_ingestion.views.batches.check_storage_quota", return_value="full"
    ):
        retry = client.post(url, payload, format="json")
        assert retry.status_code == 200, retry.data
        assert retry.data["data"]["id"] == first.data["data"]["id"]
        payload["idempotency_key"] = "new"
        assert client.post(url, payload, format="json").status_code == 413


def test_batch_key_lookup_preserves_namespace_and_bounds(fixture):
    from django.utils import timezone

    from chat_domain.models import Conversation, Message

    client, space, _ = fixture
    c = Conversation.objects.create(
        space=space,
        platform="wechat",
        source_namespace="local-source",
        source_conversation_id="chat",
        identity_key="wechat:chat",
    )
    Message.objects.create(
        conversation=c,
        message_key="src:1",
        ingest_seq=1,
        occurred_at=timezone.now(),
    )
    url = f"/api/v1/spaces/{space.pk}/desktop/message-keys"
    payload = {
        "source_account_id": "local-source",
        "queries": [{"username": "chat", "keys": ["src:1", "src:2"]}],
    }
    response = client.post(url, payload, format="json")
    assert response.status_code == 200, response.data
    assert [
        row["message_key"] for row in response.data["data"]["list"][0]["keys"]
    ] == ["src:1"]
    payload["source_account_id"] = "another-account"
    assert (
        client.post(url, payload, format="json").data["data"]["list"][0][
            "keys"
        ]
        == []
    )
    payload["queries"][0]["keys"] = ["k"] * 1001
    assert client.post(url, payload, format="json").status_code == 400


def test_whatsapp_lookup_uses_conversation_keys_and_scoped_aliases(fixture):
    from django.utils import timezone

    from chat_domain.models import Conversation, Message, MessageAlias

    client, space, _ = fixture
    for platform, key in [
        ("whatsapp", "srv:correct"),
        ("wechat", "srv:wechat"),
    ]:
        conversation = Conversation.objects.create(
            space=space,
            platform=platform,
            source_namespace="first-account",
            source_conversation_id="test-chat",
            identity_key=f"{platform}:test-chat",
        )
        message = Message.objects.create(
            conversation=conversation,
            message_key=key,
            ingest_seq=1,
            occurred_at=timezone.now(),
        )
        if platform == "whatsapp":
            for account, alias in [
                ("local-source", "local:own"),
                ("other-source", "local:other"),
            ]:
                MessageAlias.objects.create(
                    conversation=conversation,
                    message=message,
                    source_namespace=account,
                    alias_key=alias,
                )
    response = client.post(
        f"/api/v1/spaces/{space.pk}/desktop/message-keys",
        {
            "platform": "whatsapp",
            "source_account_id": "local-source",
            "queries": [
                {
                    "username": "test-chat",
                    "keys": [
                        "srv:correct",
                        "srv:wechat",
                        "local:own",
                        "local:other",
                    ],
                }
            ],
        },
        format="json",
    )
    assert response.status_code == 200, response.data
    rows = response.data["data"]["list"][0]["keys"]
    assert {row["message_key"] for row in rows} == {"srv:correct", "local:own"}


def _wire(value):
    import json

    return json.dumps(
        value, ensure_ascii=False, separators=(",", ":"), sort_keys=True
    )


def _staged(
    fixture, sessions, *, mutation="staged", base=0, revision=1, chunk=10000
):
    import hashlib

    _, space, initial = fixture
    header = copy.deepcopy(initial)
    header.update(mutation_id=mutation, local_revision=revision)
    header["payload"].pop("usernames")
    header["payload"].pop("initial_ranges")
    header_wire = _wire(header)
    digest = hashlib.sha256((header_wire + "\n").encode())
    parts = []
    for start in range(0, len(sessions), chunk):
        entries = sessions[start : start + chunk]
        part_hash = hashlib.sha256(_wire(entries).encode()).hexdigest()
        digest.update(part_hash.encode())
        parts.append(_wire({"sessions": entries, "sha256": part_hash}))
    query = "?device_id=desktop&platform=wechat&source_account_id=local-source"
    url = f"/api/v1/spaces/{space.pk}/desktop/sync-config"
    upload_path = f"{url}/uploads/{mutation}"
    manifest = dict(
        header_json=header_wire,
        base_revision=base,
        parts=len(parts),
        sha256=digest.hexdigest(),
    )
    return upload_path, query, manifest, parts


def _ok(response):
    assert response.status_code == 200, response.data
    return response.data["data"]


def _part(client, path, query, index, body):
    return client.put(
        f"{path}/parts/{index}{query}",
        body.encode(),
        content_type="application/json",
    )


@pytest.mark.parametrize("count", [999, 1000, 1001, 5000, 10000])
def test_negotiated_inline_selections(fixture, count):
    client, space, payload = fixture
    url = f"/api/v1/spaces/{space.pk}/desktop/sync-config"
    query = dict(device_id="desktop", **payload["target"])
    caps = _ok(client.get(url + "/capabilities", query))
    assert caps["config_revision"] == 0 and caps["unlimited_usernames"]
    assert caps["requires_revision"] is False
    assert caps["staging_bytes"] == 64 * 1024 * 1024
    assert caps["max_parts"] == 1024
    assert caps["max_uploads"] == 4
    assert caps["ttl_seconds"] == 86400
    payload["base_revision"] = caps["config_revision"]
    payload["payload"]["usernames"] = [f"chat-{i}" for i in range(count)]
    payload["payload"]["initial_ranges"] = {}
    receipt = _ok(client.put(url, payload, format="json"))
    assert receipt["config_revision"] == 1
    assert DesktopBackupConfig.objects.get().completed == payload["payload"]


def test_staged_30000_exact_ranges_and_legacy_protection(fixture):
    from spaces.models import DesktopConfigPart, DesktopConfigUpload

    client, space, payload = fixture
    url = f"/api/v1/spaces/{space.pk}/desktop/sync-config"
    previous = _ok(client.put(url, payload, format="json"))
    sessions = [
        dict(
            username=f"chat-{i:05d}-" + '引"\\' * 15,
            range=dict(since=i, until=i + 100),
        )
        for i in range(30000)
    ]
    path, query, manifest, parts = _staged(
        fixture, sessions, base=1, revision=2, chunk=12000
    )
    assert sum(len(p.encode()) for p in parts) > 2 * 1024 * 1024
    assert all(len(p.encode()) < 2 * 1024 * 1024 for p in parts)
    assert max(len(p.encode()) for p in parts) > 1024 * 1024
    oversized = copy.deepcopy(payload)
    oversized.update(
        mutation_id="too-large", local_revision=2, base_revision=1
    )
    oversized["payload"]["usernames"] = [s["username"] for s in sessions]
    oversized["payload"]["initial_ranges"] = {
        s["username"]: s["range"] for s in sessions
    }
    assert client.put(url, oversized, format="json").status_code == 413
    assert (
        _ok(client.put(path + query, manifest, format="json"))["received"]
        == {}
    )
    for index in reversed(range(len(parts))):
        ack = _ok(_part(client, path, query, index, parts[index]))
        assert ack == _ok(_part(client, path, query, index, parts[index]))
        assert DesktopBackupConfig.objects.get().completed["usernames"] == [
            "chat"
        ]
    assert len(_ok(client.get(path + query))["received"]) == len(parts)
    receipt = _ok(
        client.post(
            path + "/commit" + query,
            {"sha256": manifest["sha256"]},
            format="json",
        )
    )
    assert receipt["config_revision"] == 2
    assert receipt["sha256"] == manifest["sha256"]
    row = DesktopBackupConfig.objects.get()
    assert row.completed["usernames"] == [s["username"] for s in sessions]
    assert (
        row.completed["initial_ranges"]
        == oversized["payload"]["initial_ranges"]
    )
    assert _ok(client.get(path + query)) == receipt
    assert (
        _ok(
            client.post(
                path + "/commit" + query,
                {"sha256": manifest["sha256"]},
                format="json",
            )
        )
        == receipt
    )
    assert (
        not DesktopConfigUpload.objects.exists()
        and not DesktopConfigPart.objects.exists()
    )
    legacy = copy.deepcopy(payload)
    legacy.update(mutation_id="legacy-high", local_revision=999)
    assert (
        client.put(url, legacy, format="json").data["code"]
        == "VERSION_CONFLICT"
    )
    payload["base_revision"] = 0
    assert _ok(client.put(url, payload, format="json")) == previous
    legacy.update(
        mutation_id="negotiated-shrink", local_revision=3, base_revision=2
    )
    assert _ok(client.put(url, legacy, format="json"))["config_revision"] == 3
    legacy.pop("base_revision")
    legacy.update(mutation_id="legacy-after-shrink", local_revision=999)
    assert (
        client.put(url, legacy, format="json").data["code"]
        == "VERSION_CONFLICT"
    )
    assert DesktopBackupConfig.objects.get().completed["usernames"] == ["chat"]
    assert DesktopConfigReceipt.objects.count() == 3


def test_stage_version_conflict_and_incomplete_parts(fixture):
    client, space, payload = fixture
    sessions = [
        {"username": "a", "range": None},
        {"username": "b", "range": None},
    ]
    path, query, manifest, parts = _staged(fixture, sessions, chunk=1)
    _ok(client.put(path + query, manifest, format="json"))
    _ok(_part(client, path, query, 1, parts[1]))
    digest = {"sha256": manifest["sha256"]}
    assert (
        client.post(path + "/commit" + query, digest, format="json").data[
            "code"
        ]
        == "PART_CONFLICT"
    )
    assert not DesktopBackupConfig.objects.exists()
    _ok(_part(client, path, query, 0, parts[0]))
    url = f"/api/v1/spaces/{space.pk}/desktop/sync-config"
    payload.update(base_revision=0)
    _ok(client.put(url, payload, format="json"))
    assert (
        client.post(path + "/commit" + query, digest, format="json").data[
            "code"
        ]
        == "VERSION_CONFLICT"
    )
    assert DesktopBackupConfig.objects.get().completed["usernames"] == ["chat"]


def test_stage_scope_validation_digest_duplicates_expiry_and_cancel(fixture):
    from datetime import timedelta

    from django.utils import timezone

    from spaces.models import DesktopConfigUpload
    from spaces.services.desktop_config_staging import purge_expired_uploads

    client, space, _ = fixture
    path, query, manifest, parts = _staged(
        fixture, [{"username": "same", "range": None}] * 2, chunk=1
    )
    _ok(client.put(path + query, manifest, format="json"))
    assert (
        client.get(path + query.replace("local-source", "foreign")).status_code
        == 404
    )
    assert (
        client.get(path + query.replace("desktop", "foreign")).status_code
        == 403
    )
    bad = parts[0].replace("same", "bad")
    assert _part(client, path, query, 0, bad).data["code"] == "PART_CONFLICT"
    _ok(_part(client, path, query, 1, parts[1]))
    _ok(_part(client, path, query, 0, parts[0]))
    digest = {"sha256": manifest["sha256"]}
    assert (
        client.post(path + "/commit" + query, digest, format="json").data[
            "code"
        ]
        == "PART_CONFLICT"
    )
    assert not DesktopBackupConfig.objects.exists()
    assert _ok(client.delete(path + query))["cancelled"]
    assert _ok(client.delete(path + query))["cancelled"]
    assert client.get(path + query).data["code"] == "UPLOAD_EXPIRED"
    assert (
        client.put(path + query, manifest, format="json").data["code"]
        == "UPLOAD_EXPIRED"
    )
    path, query, manifest, parts = _staged(
        fixture, [{"username": "a", "range": None}], mutation="expired"
    )
    _ok(client.put(path + query, manifest, format="json"))
    DesktopConfigUpload.objects.update(
        expires_at=timezone.now() - timedelta(seconds=1)
    )
    assert purge_expired_uploads() == 1
    assert client.get(path + query).data["code"] == "UPLOAD_EXPIRED"


def test_stage_reauthorizes_device_and_limits_abandoned_uploads(fixture):
    from unittest.mock import patch

    client, space, _ = fixture
    path, query, manifest, parts = _staged(
        fixture, [{"username": "a", "range": None}]
    )
    _ok(client.put(path + query, manifest, format="json"))
    _ok(_part(client, path, query, 0, parts[0]))
    with patch("spaces.services.desktop_config_staging.MAX_UPLOADS", 1):
        path2, query2, manifest2, _ = _staged(
            fixture, [{"username": "b", "range": None}], mutation="another"
        )
        limited = client.put(path2 + query2, manifest2, format="json")
        assert limited.status_code == 429
        assert limited.data["code"] == "UPLOAD_LIMIT"
        assert limited.data["retry_after"] == 30
        assert limited["Retry-After"] == "30"
        assert _ok(client.delete(path + query))["cancelled"] is True
        _ok(client.put(path2 + query2, manifest2, format="json"))
        path, query, manifest = path2, query2, manifest2
    DesktopDevice.objects.filter(user=space.owner, device_id="desktop").update(
        status="revoked"
    )
    assert (
        client.post(
            path + "/commit" + query,
            {"sha256": manifest["sha256"]},
            format="json",
        ).status_code
        == 403
    )
    assert not DesktopBackupConfig.objects.exists()


def test_preupgrade_receipt_recovers_without_reapplying(fixture):
    from spaces.serializers.desktop_backup import SaveSerializer
    from spaces.services.desktop_backup import payload_digest

    client, space, payload = fixture
    values = SaveSerializer(data=payload)
    values.is_valid(raise_exception=True)
    scope = dict(user=space.owner, space=space, device_id="desktop")
    old_receipt = dict(
        mutation_id=payload["mutation_id"],
        local_revision=1,
        target=payload["target"],
        saved=True,
    )
    DesktopConfigReceipt.objects.create(
        **scope,
        mutation_id=payload["mutation_id"],
        digest=payload_digest(values.validated_data),
        result=old_receipt,
    )
    DesktopBackupConfig.objects.create(
        **scope, target="wechat:local-source", completed=payload["payload"]
    )
    url = f"/api/v1/spaces/{space.pk}/desktop/sync-config"
    revised = copy.deepcopy(payload)
    revised.update(mutation_id="updated", base_revision=0, local_revision=2)
    revised["payload"]["enabled"] = False
    assert _ok(client.put(url, revised, format="json"))["config_revision"] == 1
    payload["base_revision"] = 0
    assert _ok(client.put(url, payload, format="json")) == old_receipt
    assert DesktopBackupConfig.objects.get().completed["enabled"] is False


def test_exact_body_limit_and_512_byte_identifier(fixture):
    client, space, _ = fixture
    maximum = "x" * 512
    path, query, manifest, parts = _staged(
        fixture, [{"username": maximum, "range": None}]
    )
    _ok(client.put(path + query, manifest, format="json"))
    body = parts[0] + " " * ((2 * 1024 * 1024) - len(parts[0].encode()))
    too_big = _part(client, path, query, 0, body + " ")
    assert too_big.status_code == 413
    assert too_big.data["code"] == "BODY_LIMIT"
    _ok(_part(client, path, query, 0, body))
    _ok(
        client.post(
            path + "/commit" + query,
            {"sha256": manifest["sha256"]},
            format="json",
        )
    )
    assert DesktopBackupConfig.objects.get().completed["usernames"] == [
        maximum
    ]


@pytest.mark.django_db(transaction=True)
def test_concurrent_staged_commits_of_same_base_only_one_wins(fixture):
    from concurrent.futures import ThreadPoolExecutor
    from threading import Barrier

    from django.db import close_old_connections

    client, space, _ = fixture
    tasks = []
    for mutation in ("first", "second"):
        path, query, manifest, parts = _staged(
            fixture, [{"username": mutation, "range": None}], mutation=mutation
        )
        _ok(client.put(path + query, manifest, format="json"))
        _ok(_part(client, path, query, 0, parts[0]))
        tasks.append(
            (path + "/commit" + query, {"sha256": manifest["sha256"]})
        )
    barrier = Barrier(2)

    def commit(task):
        close_old_connections()
        try:
            concurrent_client = APIClient()
            concurrent_client.force_authenticate(user=space.owner)
            barrier.wait(timeout=10)
            return concurrent_client.post(*task, format="json")
        finally:
            close_old_connections()

    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(commit, tasks))
    assert sorted(result.status_code for result in results) == [200, 409]
    assert (
        next(r for r in results if r.status_code == 409).data["code"]
        == "VERSION_CONFLICT"
    )
    assert DesktopBackupConfig.objects.get().config_revision == 1
    assert DesktopConfigReceipt.objects.count() == 1


def test_staging_cross_space_platform_and_user_do_not_leak(fixture):
    from spaces.models import Space, SpaceMembership

    client, space, _ = fixture
    path, query, manifest, parts = _staged(
        fixture, [{"username": "a", "range": None}]
    )
    _ok(client.put(path + query, manifest, format="json"))
    _ok(_part(client, path, query, 0, parts[0]))
    other_space = Space.objects.create(
        owner=space.owner,
        kind=Space.Kind.TEAM,
        slug="isolation-other",
        name="Isolation other",
    )
    SpaceMembership.objects.create(
        space=other_space, user=space.owner, role=SpaceMembership.Role.OWNER
    )
    wrong_space = path.replace(str(space.pk), str(other_space.pk))
    assert client.get(wrong_space + query).status_code == 404
    assert _part(client, wrong_space, query, 0, parts[0]).status_code == 404
    assert (
        client.get(path + query.replace("wechat", "whatsapp")).status_code
        == 404
    )
    other_user = User.objects.create_user(username="other-staging-user")
    DesktopDevice.objects.create(
        user=other_user, device_id="desktop", status="active"
    )
    SpaceMembership.objects.create(
        space=other_space, user=other_user, role=SpaceMembership.Role.USER
    )
    other_client = APIClient()
    other_client.force_authenticate(user=other_user)
    assert other_client.get(path + query).status_code == 404
    assert other_client.get(wrong_space + query).status_code == 404
    assert not DesktopBackupConfig.objects.exists()
    receipt = _ok(
        client.post(
            path + "/commit" + query,
            {"sha256": manifest["sha256"]},
            format="json",
        )
    )
    assert receipt["config_revision"] == 1
    assert DesktopBackupConfig.objects.get().completed["usernames"] == ["a"]


def test_negotiated_empty_selection_stays_empty(fixture):
    client, space, payload = fixture
    url = f"/api/v1/spaces/{space.pk}/desktop/sync-config"
    payload["base_revision"] = 0
    payload["payload"]["usernames"] = []
    payload["payload"]["initial_ranges"] = {}
    assert _ok(client.put(url, payload, format="json"))["config_revision"] == 1
    row = DesktopBackupConfig.objects.get()
    assert row.completed["usernames"] == []
    assert row.completed["initial_ranges"] == {}


def test_staging_distinguishes_single_config_and_combined_budget(fixture):
    from unittest.mock import patch

    from spaces.models import DesktopConfigUpload

    client, space, _ = fixture
    path, query, manifest, parts = _staged(
        fixture, [{"username": "a", "range": None}]
    )
    with patch("spaces.services.desktop_config_staging.MAX_PARTS", 0):
        result = client.put(path + query, manifest, format="json")
        assert result.status_code == 413
        assert result.data["code"] == "CONFIG_TOO_LARGE"
    _ok(client.put(path + query, manifest, format="json"))
    first = DesktopConfigUpload.objects.get()
    path2, query2, manifest2, parts2 = _staged(
        fixture, [{"username": "b", "range": None}], mutation="another"
    )
    _ok(client.put(path2 + query2, manifest2, format="json"))
    second = DesktopConfigUpload.objects.get(mutation_id="another")
    single_bytes = first.received_bytes + len(parts[0].encode())
    with patch(
        "spaces.services.desktop_config_staging.STAGING_BYTES",
        single_bytes - 1,
    ):
        result = _part(client, path, query, 0, parts[0])
        assert result.status_code == 413
        assert result.data["code"] == "CONFIG_TOO_LARGE"
    # Either stage fits on its own; the sum is temporarily full.
    budget = max(single_bytes, second.received_bytes + len(parts2[0].encode()))
    with patch("spaces.services.desktop_config_staging.STAGING_BYTES", budget):
        result = _part(client, path, query, 0, parts[0])
        assert result.status_code == 429
        assert result.data["code"] == "UPLOAD_LIMIT"
        assert result["Retry-After"] == "30"
        _ok(client.delete(path2 + query2))
        _ok(_part(client, path, query, 0, parts[0]))
        # Replaying a stored part remains idempotent when at the quota.
        _ok(_part(client, path, query, 0, parts[0]))


def test_old_database_writer_cannot_overwrite_protected_config(fixture):
    from django.db import DatabaseError, connection, transaction
    from django.db.migrations.loader import MigrationLoader
    from django.utils import timezone

    # Use the exact old migration-state model: its INSERT and UPDATE cannot
    # mention the new columns, even when they exist in the physical schema.
    old_apps = (
        MigrationLoader(connection)
        .project_state(
            [("spaces", "0003_desktopbackupconfig_desktopconfigreceipt")]
        )
        .apps
    )
    legacy_model = old_apps.get_model("spaces", "DesktopBackupConfig")
    client, space, payload = fixture
    legacy, created = legacy_model.objects.get_or_create(
        user_id=space.owner_id,
        space_id=space.pk,
        device_id="desktop",
        target="wechat:local-source",
    )
    assert created
    current = DesktopBackupConfig.objects.get(pk=legacy.pk)
    assert current.config_revision == 0
    assert current.requires_revision is False
    legacy.completed = payload["payload"]
    legacy.save(update_fields=("completed", "draft", "updated_at"))
    current.refresh_from_db()
    assert current.config_revision == 1
    assert current.last_local_revision is None
    url = f"/api/v1/spaces/{space.pk}/desktop/sync-config"
    payload.update(base_revision=0)
    assert (
        client.put(url, payload, format="json").data["code"]
        == "VERSION_CONFLICT"
    )
    payload.update(base_revision=1)
    payload["payload"]["usernames"] = [f"chat-{i}" for i in range(1001)]
    payload["payload"]["initial_ranges"] = {}
    assert _ok(client.put(url, payload, format="json"))["config_revision"] == 2
    caps = _ok(
        client.get(
            url + "/capabilities",
            dict(device_id="desktop", **payload["target"]),
        )
    )
    assert caps["requires_revision"] is True
    legacy.refresh_from_db()
    legacy.completed = {"usernames": ["one"]}
    with pytest.raises(DatabaseError, match="requires revision"):
        with transaction.atomic():
            legacy.save(update_fields=("completed", "draft", "updated_at"))
    current.refresh_from_db()
    assert current.completed == payload["payload"]
    assert current.config_revision == 2
    assert current.requires_revision is True
    # Even after a legitimate reduction, the old rollback writer stays blocked.
    payload.update(base_revision=2, local_revision=2, mutation_id="shrink")
    payload["payload"]["usernames"] = ["one"]
    assert _ok(client.put(url, payload, format="json"))["config_revision"] == 3
    with pytest.raises(DatabaseError, match="requires revision"):
        with transaction.atomic():
            legacy_model.objects.filter(pk=current.pk).update(
                completed={"usernames": []}, updated_at=timezone.now()
            )
    current.refresh_from_db()
    assert current.completed["usernames"] == ["one"]
    assert current.config_revision == 3
