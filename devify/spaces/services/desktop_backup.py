"""Persist desktop settings and resolve bounded backup lookups."""

import hashlib
import json
import logging

from django.db import transaction

from accounts.models import DesktopDevice
from chat_domain.models import Conversation, Message, MessageAlias
from spaces.models import (
    DesktopBackupConfig,
    DesktopConfigReceipt,
    DesktopConfigUpload,
    Space,
)
from spaces.services.permissions import SpacePermissionService

logger = logging.getLogger(__name__)


class DeviceAuthorizationRequired(Exception):
    """The desktop device is not active for the requesting user."""


class IdempotencyKeyReused(Exception):
    """A mutation key was previously saved with a different payload."""


class AmbiguousConversation(Exception):
    """More than one conversation matches the supplied source scope."""


class ConfigConflict(Exception):
    def __init__(self, code="VERSION_CONFLICT"):
        self.code = code


class ConfigSpaceDenied(Exception):
    """The space is no longer writable."""


def target_key(target):
    return target["platform"] + ":" + target["source_account_id"]


def lock_scope(user, space, device_id):
    device = (
        DesktopDevice.objects.select_for_update()
        .filter(
            user=user,
            device_id=device_id,
            status=DesktopDevice.Status.ACTIVE,
        )
        .first()
    )
    if device is None or device.device_id != device_id:
        raise DeviceAuthorizationRequired
    # The view checks this before parsing; recheck on the write/commit path.
    live_space = Space.objects.filter(pk=space.pk).first()
    if live_space is None or not SpacePermissionService.can_upload(
        user, live_space
    ):
        raise ConfigSpaceDenied
    return dict(user=user, space=space, device_id=device.device_id)


def config_for(scope, target):
    config = (
        DesktopBackupConfig.objects.filter(**scope, target=target_key(target))
        .defer("completed", "draft")
        .first()
    )
    if config is not None and config.target != target_key(target):
        raise ConfigConflict()
    return config


def receipt_for(scope, mutation_id):
    receipt = DesktopConfigReceipt.objects.filter(
        **scope, mutation_id=mutation_id
    ).first()
    if receipt and receipt.mutation_id != mutation_id:
        raise IdempotencyKeyReused
    return receipt


def payload_digest(values):
    # base_revision is a precondition, not part of the user's mutation.
    # Legacy mutations can therefore recover their exact receipts.
    content = {
        key: value for key, value in values.items() if key != "base_revision"
    }
    return hashlib.sha256(
        json.dumps(content, sort_keys=True, separators=(",", ":")).encode()
    ).hexdigest()


def previous_local_revision(scope, config, target):
    if config is None:
        return None
    if config.last_local_revision is not None:
        return config.last_local_revision
    # Rows upgraded from the old schema have no recorded revision. The old
    # receipts already contain the revision and exact scope; consult them once.
    return max(
        (
            result["local_revision"]
            for result in DesktopConfigReceipt.objects.filter(**scope)
            .values_list("result", flat=True)
            .iterator()
            if result.get("saved") is True
            and result.get("target") == target
            and isinstance(result.get("local_revision"), int)
        ),
        default=None,
    )


def check_version(scope, config, values, *, staged=False):
    current = config.config_revision if config else 0
    expected = values.get("base_revision")
    protected = bool(config and config.requires_revision)
    large = len(values["payload"]["usernames"]) > 1000
    if expected is None and (protected or large or staged):
        raise ConfigConflict()
    if expected is not None and expected != current:
        raise ConfigConflict()
    previous = previous_local_revision(scope, config, values["target"])
    # Equal revisions have historically been used for distinct v1 draft saves.
    # The staged/v2 precondition handles equal revisions, too.
    if previous is not None and values["local_revision"] < previous:
        raise ConfigConflict()


def persist_config(scope, config, values, digest, *, staged=False):
    check_version(scope, config, values, staged=staged)
    new = config is None
    if new:
        config = DesktopBackupConfig(
            **scope, target=target_key(values["target"])
        )
    payload = values["payload"]
    if payload["setup_state"] == "completed":
        config.completed = payload
        config.draft = {}
    else:
        config.draft = payload
    config.config_revision += 1
    config.last_local_revision = values["local_revision"]
    # A legacy binary may no longer replace a formerly large target even
    # after the newer client reduces its selection to <= 1000 conversations.
    config.requires_revision |= staged or len(payload["usernames"]) > 1000
    fields = [
        "draft",
        "config_revision",
        "last_local_revision",
        "requires_revision",
        "updated_at",
    ]
    if payload["setup_state"] == "completed":
        fields.append("completed")
    config.save(update_fields=None if new else fields)
    result = {
        "mutation_id": values["mutation_id"],
        "local_revision": values["local_revision"],
        "target": values["target"],
        "saved": True,
        "config_revision": config.config_revision,
    }
    if staged:
        result["sha256"] = digest
    DesktopConfigReceipt.objects.create(
        **scope,
        mutation_id=values["mutation_id"],
        digest=digest,
        result=result,
    )
    return result


@transaction.atomic
def save_backup_config(user, space, values):
    """Save the validated complete configuration, never a staged fragment."""
    scope = lock_scope(user, space, values["device_id"])
    digest = payload_digest(values)
    receipt = receipt_for(scope, values["mutation_id"])
    if receipt:
        if receipt.digest != digest or not receipt.result.get("saved"):
            raise IdempotencyKeyReused
        logger.info("desktop_config inline receipt_replay")
        return receipt.result
    if DesktopConfigUpload.objects.filter(
        **scope, mutation_id=values["mutation_id"]
    ).exists():
        raise IdempotencyKeyReused
    config = config_for(scope, values["target"])
    return persist_config(scope, config, values, digest)


def find_message_keys(space, account, name, keys, *, platform="wechat"):
    """Resolve only the requested keys within the existing source scope."""
    conversations = list(
        Conversation.objects.filter(
            space=space, platform=platform, source_conversation_id=name
        )[:2]
    )
    if len(conversations) > 1:
        raise AmbiguousConversation
    found = []
    if conversations:
        c = conversations[0]
        # Canonical keys may belong to another source account.
        # Namespace aliases identify local src IDs after consolidation.
        aliases = MessageAlias.objects.filter(
            conversation=c,
            source_namespace=account,
            alias_key__in=keys,
        ).select_related("message")
        found.extend(
            {
                "message_key": a.alias_key,
                "occurred_at": a.message.occurred_at,
            }
            for a in aliases
        )
        alias_keys = {item["message_key"] for item in found}
        # WhatsApp ingestion deduplicates canonical keys per conversation,
        # including when another account uploaded the same group message.
        if platform == "whatsapp" or c.source_namespace == account:
            rows = Message.objects.filter(
                conversation=c, message_key__in=set(keys) - alias_keys
            )
            found.extend(
                {
                    "message_key": m.message_key,
                    "occurred_at": m.occurred_at,
                }
                for m in rows
            )
    return found


def find_conversation(space, platform, account, name):
    """Find a conversation using the existing backup lookup rules."""
    rows = list(
        Conversation.objects.filter(
            space=space, platform=platform, source_conversation_id=name
        )[:2]
    )
    if len(rows) > 1:
        raise AmbiguousConversation
    row = rows[0] if rows else None
    if (
        row
        and row.source_namespace != account
        and account not in row.metadata.get("source_namespaces", [])
    ):
        row = None
    return row
