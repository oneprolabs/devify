import hashlib
import json
from datetime import timedelta
from io import StringIO
from unittest.mock import patch

import pytest
from django.contrib.auth.models import User
from django.core.management import call_command
from django.core.management.base import CommandError
from django.utils import timezone

from chat_analysis.execution import (
    _apply_reduced_groups,
    _extract_events,
    _message_payload,
    _store_events,
    claim_analysis_job,
    publish_ready_event_batches,
)
from chat_analysis.followups import (
    reconcile_completion,
    reconsider_after_publication,
)
from chat_analysis.models import (
    AnalysisExecutionSlot,
    AnalysisJob,
    AnalysisJobMessage,
    Event,
    EventEvidence,
    EventSuggestion,
)
from chat_analysis.scheduled_dispatch import (
    _admit_scheduled_round,
    _promotable_history,
    freeze_scheduled_input,
    recent_messages,
    schedule_conversation,
    schedule_user,
)
from chat_analysis.services import create_note
from chat_analysis.suggestions import create_event_suggestion
from chat_analysis.tasks import execute_analysis_job_task
from chat_analysis.tests.test_e2e_chain import run_scheduled_analysis
from chat_analysis.tests.test_execution import (
    add_message,
    make_conversation,
    make_job,
    make_space,
)
from chat_analysis.tests.test_scheduled_dispatch import origin
from chat_domain.models import Conversation, Message
from chat_ingestion.services import archive_path
from chat_ingestion.tests.archives import (
    DEFAULT_MESSAGES,
    DEFAULT_PARTS,
    build_archive,
    default_manifest,
)
from chat_ingestion.tests.test_parsing import (
    auth_client,
    complete,
    make_team,
    start_upload,
)
from core.tracking import LLMTracker
from spaces.models import SpaceMembership

pytestmark = pytest.mark.django_db


def archive(index, text, *, reply=False, namespace="account:local-account-1"):
    record = {**DEFAULT_MESSAGES[index], "sender_key": "wx-a"}
    if reply:
        record.update(target_source_id="1", relation_kind="reply")
    part = {
        **DEFAULT_PARTS[0],
        "message_key": record["message_key"],
        "text": text,
    }
    return build_archive(
        manifest=default_manifest(1, 1, source_namespace=namespace),
        messages=[record], parts=[part], media={},
    )


@pytest.mark.parametrize("namespace, expected_status", [
    ("account:local-account-1", Event.Status.DONE),
    ("account:other-account", Event.Status.OPEN),
])
def test_completion_from_archive_attaches_only_to_its_source_namespace(
    namespace, expected_status, monkeypatch, settings, tmp_path,
):
    settings.CHAT_UPLOAD_PARSE_INLINE = True
    settings.CHAT_UPLOAD_ARCHIVE_DIR = str(tmp_path / "archives")
    settings.CHAT_ANALYSIS_LLM_ENABLED = True
    settings.CHAT_ANALYSIS_AUTO_CREATE_EVENTS = True
    owner = User.objects.create_user(username="out-of-order-archive")
    space = make_team(owner, "out-of-order-archive")
    client = auth_client(owner)

    def call(*, content, node_name, **_kwargs):
        if node_name == "chat_note_structuring":
            return {}, {}
        message, = json.loads(content)["messages"]
        completion = message["text"] == "我已经把项目邮件发给客户了"
        return {"events": [{
            "action": "defer" if completion else "create",
            "title": "发送项目邮件",
            "summary": message["text"],
            "status": "done" if completion else "open",
            "completion_quote": message["text"] if completion else "",
            "source_seqs": [message["seq"]],
            "participant_updates": [] if completion else [{
                "seq": message["seq"],
                "person_seq": message["seq"],
                "state": "open",
                "link": "commitment",
                "action": "给客户发项目邮件",
                "quote": message["text"],
            }],
        }]}, {}

    monkeypatch.setattr(LLMTracker, "call_and_track", call)
    batch = start_upload(
        client, space, "completion", archive(
            1, "我已经把项目邮件发给客户了", reply=True,
        ),
    )
    assert complete(client, batch).status_code == 200
    conversation = Conversation.objects.get(space=space, kind="group")
    first = run_scheduled_analysis(conversation)
    assert first.job.state == "ready", first.job.error
    assert publish_ready_event_batches(space_id=space.pk) == 0
    assert not Event.objects.filter(space=space).exists()
    assert EventSuggestion.objects.get(space=space).status == "deferred"

    original = start_upload(
        client, space, "assignment",
        archive(0, "我会给客户发项目邮件", namespace=namespace),
    )
    assert complete(client, original).status_code == 200
    second = run_scheduled_analysis(conversation)
    assert second.job.state == "ready", second.job.error
    assert publish_ready_event_batches(space_id=space.pk) == 1
    event = Event.objects.get(space=space)
    assert event.status == expected_status
    expected_sources = (
        {"1", "2"} if expected_status == Event.Status.DONE else {"1"}
    )
    assert set(event.evidence.values_list(
        "message__source_message_id", flat=True,
    )) == expected_sources
    if expected_status == Event.Status.DONE:
        assert event.content == "我已经把项目邮件发给客户了"
    else:
        assert EventSuggestion.objects.filter(
            space=space, status=EventSuggestion.Status.DEFERRED,
        ).count() == 1


@pytest.fixture
def followup_case():
    owner = User.objects.create_user(username="completion-collision")
    space = make_space(owner, "completion-collision")
    conversation = make_conversation(space)
    job = make_job(space, owner, conversation)
    note = create_note(
        actor=owner, space=space, note_key="completion-note",
        title="Status", content="Completion evidence", analysis_job=job,
    )
    return owner, space, conversation, job, note


def _feedback(case, seq, reply_id, *, namespace="account:a"):
    owner, space, conversation, job, note = case
    sent = timezone.now() - timedelta(days=2)
    message = add_message(conversation, seq, "INC123 is complete", sent)
    message.sender_key = "alice"
    message.relation_kind = Message.RelationKind.REPLY
    message.target_source_id = reply_id
    message.save(update_fields=(
        "sender_key", "relation_kind", "target_source_id",
    ))
    origin(message, owner, space, f"reply-{seq}", timezone.now())
    message.origins.update(record_locator={"analysis_reference": {
        "source_id": f"reply-{seq}", "reply_id": reply_id,
        "namespace": namespace,
    }})
    suggestion = create_event_suggestion(
        actor=owner, note=note, analysis_job=job, title="INC123 completion",
        summary="Completion evidence", event_key=f"completion-{seq}",
        entity_key="inc123", status=Event.Status.DONE, deferred=True,
        participant_evidence=[{
            "message": message, "sender_key": message.sender_key,
            "state": "related",
        }],
    )
    return message, suggestion


def _event_with_origin(case, seq, key, *, namespace="account:a"):
    owner, space, conversation, _job, _note = case
    sent = timezone.now() - timedelta(days=3)
    message = add_message(conversation, seq, "Please handle INC123", sent)
    # The canonical row can have an id different from the upload alias.
    message.source_message_id = f"canonical-{seq}"
    message.sender_key = "alice"
    message.save(update_fields=("source_message_id", "sender_key"))
    origin(message, owner, space, key, timezone.now())
    message.origins.update(record_locator={"analysis_reference": {
        "source_id": key, "reply_id": "", "namespace": namespace,
    }})
    event = Event.objects.create(
        space=space, created_by=owner, event_key=key, entity_key="inc123",
        title=key, content="Open issue", status=Event.Status.OPEN,
        opened_at=sent, last_activity_at=sent,
    )
    EventEvidence.objects.create(
        event=event, message=message, created_by=owner,
    )
    return event


def test_explicit_reply_does_not_close_an_event_with_same_number(
    followup_case,
):
    other = _event_with_origin(followup_case, 1, "unrelated")
    _message, suggestion = _feedback(followup_case, 2, "original")
    reconcile_completion(suggestion)
    suggestion.refresh_from_db()
    other.refresh_from_db()
    assert suggestion.status == EventSuggestion.Status.DEFERRED
    assert suggestion.event_id is None
    assert other.status == Event.Status.OPEN

    original = _event_with_origin(followup_case, 3, "original")
    reconsider_after_publication(original)
    suggestion.refresh_from_db()
    assert suggestion.status == EventSuggestion.Status.ACCEPTED
    assert suggestion.event_id == original.pk


def test_old_archived_reply_priority_respects_source_namespace(followup_case):
    same, _ = _feedback(followup_case, 2, "original")
    different, _ = _feedback(
        followup_case, 3, "original", namespace="account:b",
    )
    _event_with_origin(followup_case, 1, "original")
    assert same.reply_to_id is None
    matches = Message.objects.filter(
        recent_messages(timezone.now()),
        pk__in=(same.pk, different.pk),
    )
    assert list(matches.values_list("pk", flat=True)) == [same.pk]


def test_unmatched_first_page_does_not_hide_a_later_valid_reply(
    followup_case,
):
    unmatched = [
        _feedback(followup_case, seq, "unavailable")[1]
        for seq in range(2, 34)
    ]
    _, matching = _feedback(followup_case, 34, "original")
    original = _event_with_origin(followup_case, 1, "original")

    reconsider_after_publication(original)
    matching.refresh_from_db()
    assert matching.status == EventSuggestion.Status.ACCEPTED
    assert matching.event_id == original.pk
    assert EventSuggestion.objects.filter(
        pk__in=[row.pk for row in unmatched],
        status=EventSuggestion.Status.DEFERRED,
    ).count() == 32


@pytest.mark.parametrize("text, with_other_action, same_sender, expected", [
    ("我已经发出完整报告，任务完成。", False, True, Event.Status.DONE),
    ("收到", False, True, Event.Status.IN_PROGRESS),
    ("我已经发出完整报告，任务完成。", True, True, Event.Status.IN_PROGRESS),
    ("我已经发出完整报告，任务完成。", False, False, Event.Status.IN_PROGRESS),
])
def test_completion_labeled_confirmation_requires_grounded_open_action(
    followup_case, monkeypatch, settings, text, with_other_action,
    same_sender, expected,
):
    owner, space, _conversation, job, note = followup_case
    settings.CHAT_ANALYSIS_AUTO_CREATE_EVENTS = True
    job.specification = {"scheduled_message_scope": True}
    event = _event_with_origin(followup_case, 1, "original")
    original = event.evidence.get().message
    participants = [{
        "message": original, "sender_key": "assignee", "sender_name": "Alice",
        "state": "open", "reference": "original-action", "action": "发报告",
    }]
    if with_other_action:
        participants.append({
            "message": original, "sender_key": "other",
            "sender_name": "Bob", "state": "open",
            "reference": "remaining-action", "action": "审核文档",
        })
    proposal = create_event_suggestion(
        actor=owner, note=note, analysis_job=job, title=event.title,
        summary=event.content, event_key=event.event_key,
        participant_evidence=participants,
    )
    proposal.event = event
    proposal.status = EventSuggestion.Status.ACCEPTED
    proposal.save(update_fields=("event", "status"))

    message, setup_suggestion = _feedback(followup_case, 2, "original")
    setup_suggestion.delete()
    message.sender_key = "assignee" if same_sender else "different-person"
    message.save(update_fields=("sender_key",))
    message.parts.update(text=text)
    model_output = {"events": [{
        "action": "attach", "event_key": event.event_key,
        "title": event.title, "summary": text,
        "status": Event.Status.DONE, "completion_quote": text,
        "sources": [{"seq": 2, "role": "confirmation"}],
        "participant_updates": [{
            "seq": 2, "quote": text, "state": "done", "link": "speaker",
            "ref": "original-action",
        }],
    }]}
    monkeypatch.setattr(
        "chat_analysis.execution._call_json", lambda **kwargs: model_output,
    )
    results = _extract_events(
        job, [message], _message_payload([message]), "Chinese",
    )
    # A later chunk writes its own note, rather than replacing the old one.
    completion_note = create_note(
        actor=owner, space=space, note_key="late-completion", title="完成反馈",
        content=text, analysis_job=job,
    )
    _store_events(job, completion_note, [message], results)
    pending = list(completion_note.event_suggestions.all())
    assert len(pending) == 1
    _apply_reduced_groups(job, pending, [pending])
    event.refresh_from_db()
    assert event.status == expected
    assert event.evidence.filter(message=message).exists()


@pytest.mark.parametrize("original_exists", [False, True])
def test_model_cannot_close_the_wrong_event_for_an_exact_reply(
    followup_case, monkeypatch, settings, original_exists,
):
    owner, _space, _chat, job, note = followup_case
    settings.CHAT_ANALYSIS_AUTO_CREATE_EVENTS = True
    job.specification = {"scheduled_message_scope": True}
    wrong = _event_with_origin(followup_case, 1, "unrelated")
    original = (
        _event_with_origin(followup_case, 3, "original")
        if original_exists else None
    )
    reply, setup = _feedback(followup_case, 2, "original")
    setup.delete()
    # Only the archive holds the exact source reference.
    reply.relation_kind, reply.target_source_id = "", ""
    reply.save(update_fields=("relation_kind", "target_source_id"))
    incorrect_output = {"events": [{
        "action": "attach", "event_key": wrong.event_key,
        "title": "INC123 complete", "summary": "Completion",
        "status": "DONE" if original_exists else Event.Status.DONE,
        "completion_quote": "INC123 is complete",
        "sources": [{"seq": 2, "role": "matter"}],
    }]}
    monkeypatch.setattr(
        "chat_analysis.execution._call_json", lambda **kw: incorrect_output,
    )
    events = _extract_events(
        job, [reply], _message_payload([reply]), "English",
    )
    assert [proposal["action"] for proposal in events] == ["defer"]
    _store_events(job, note, [reply], events)
    result = note.event_suggestions.get()
    if original is None:
        assert result.status == EventSuggestion.Status.DEFERRED
        original = _event_with_origin(followup_case, 3, "original")
        reconsider_after_publication(original)
        result.refresh_from_db()
    assert result.status == EventSuggestion.Status.ACCEPTED
    assert result.event_id == original.pk
    wrong.refresh_from_db()
    original.refresh_from_db()
    assert wrong.status == Event.Status.OPEN
    assert not wrong.evidence.filter(message=reply).exists()
    assert original.status == Event.Status.DONE


def test_old_unquoted_hint_requires_same_assignee_and_incident(followup_case):
    owner, _space, chat, job, note = followup_case
    event = _event_with_origin(followup_case, 1, "original")
    original = event.evidence.get().message
    proposal = create_event_suggestion(
        actor=owner, note=note, analysis_job=job,
        title=event.title, summary=event.content, event_key=event.event_key,
        participant_evidence=[{
            "message": original, "sender_key": "assignee", "state": "open",
            "reference": "original-action", "action": "发报告",
        }],
    )
    proposal.event = event
    proposal.status = EventSuggestion.Status.ACCEPTED
    proposal.save(update_fields=("event", "status"))

    boundary = timezone.now()
    old = boundary - timedelta(days=2)
    for i, sender, body, sent in [
        (2, "assignee", "INC123 报告已发", old),
        (3, "other-person", "INC123 报告已发", old),
        (4, "assignee", "报告已发", old),
        (5, "assignee", "INC123 报告已发", boundary - timedelta(days=9)),
    ]:
        row = add_message(chat, i, body, sent)
        row.sender_key = sender
        row.save(update_fields=("sender_key",))
    eligible = Message.objects.filter(
        recent_messages(boundary), conversation=chat, ingest_seq__gte=2,
    )
    assert list(eligible.values_list("ingest_seq", flat=True)) == [2]


def test_promotes_only_unprocessed_history_rows_without_an_execution_slot(
    followup_case,
):
    owner, _space, conversation, _job, _note = followup_case
    already_processed, _ = _feedback(followup_case, 2, "original")
    fragmented, _ = _feedback(followup_case, 3, "original")
    urgent, _ = _feedback(followup_case, 4, "original")
    donor = schedule_conversation(
        conversation.pk, timezone.now(), user_id=owner.pk,
        lane="history", dispatch=False,
    )
    donor.scheduled_messages.filter(message=already_processed).update(
        completed_at=timezone.now(),
    )
    donor.checkpoint = {
        "last_ingest_seq": 2,
        "messages_processed": 1,
        "fragment_seq": fragmented.ingest_seq,
        "fragment_offset": 12,
    }
    donor.fencing_token = 2
    donor.save(update_fields=("checkpoint", "fencing_token"))
    _event_with_origin(followup_case, 10, "original")
    original_reservation = AnalysisJobMessage.objects.get(message=urgent)
    delivered = AnalysisExecutionSlot.objects.create(
        pk=980206, user=owner, job=donor, dispatched_at=timezone.now(),
    )
    assert not _promotable_history(timezone.now()).filter(
        job=donor,
    ).exists()
    assert schedule_user(
        owner.pk, timezone.now(), lane="recent", dispatch=False,
    ) is None

    delivered.delete()
    donor.state = AnalysisJob.State.RUNNING
    donor.lease_owner = "worker-already-running"
    donor.save(update_fields=("state", "lease_owner"))
    assert schedule_user(
        owner.pk, timezone.now(), lane="recent", dispatch=False,
    ) is None

    donor.state = AnalysisJob.State.QUEUED
    donor.lease_owner = ""
    donor.save(update_fields=("state", "lease_owner"))

    def only_this_test_user(eligible):
        return list(User.objects.filter(eligible, pk=owner.pk).values_list(
            "pk", flat=True,
        ))

    with patch("chat_analysis.scheduled_dispatch._admission_users",
               side_effect=only_this_test_user):
        assert _admit_scheduled_round(timezone.now()) == 1
    recipient = AnalysisJob.objects.get(
        created_by=owner, specification__has_key="analysis_lane",
        scheduled_messages__message=urgent,
    )
    original_reservation.refresh_from_db()
    assert original_reservation.job_id == recipient.pk
    assert original_reservation.completed_at is None
    assert list(recipient.scheduled_messages.values_list(
        "message_id", flat=True,
    )) == [urgent.pk]
    assert donor.scheduled_messages.filter(
        message=already_processed, completed_at__isnull=False,
    ).exists()
    assert donor.scheduled_messages.filter(message=fragmented).exists()
    donor.refresh_from_db()
    assert donor.checkpoint["fragment_offset"] == 12
    assert not _promotable_history(timezone.now()).filter(job=donor).exists()
    assert schedule_user(
        owner.pk, timezone.now(), lane="recent", dispatch=False,
    ) is None


@pytest.mark.parametrize("same_chat", [True, False])
def test_completion_candidate_overtakes_a_full_recent_batch(
    followup_case, settings, same_chat,
):
    settings.CHAT_ANALYSIS_BATCH_MESSAGES = 3
    owner, space, chat, _, _ = followup_case
    ordinary_chat = chat if same_chat else make_conversation(space, "ordinary")
    ordinary = [add_message(ordinary_chat, i) for i in range(2, 5)]
    for row in ordinary:
        origin(row, owner, space, f"recent-{row.ingest_seq}", timezone.now())
    _event_with_origin(followup_case, 1, "original")
    completion, _ = _feedback(followup_case, 5, "original")

    boundary = timezone.now()
    admitted = schedule_user(
        owner.pk, boundary, lane="recent", dispatch=False,
    )
    admitted.refresh_from_db()
    assert admitted.conversation_id == chat.pk
    assert claim_analysis_job(admitted.pk, worker_id="priority-worker")
    admitted.refresh_from_db()
    job = freeze_scheduled_input(admitted, input_boundary=boundary)
    assert job.conversation_id == chat.pk
    assert job.specification["completion_priority"] is True
    assert list(job.scheduled_messages.values_list(
        "message_id", flat=True,
    )) == [completion.pk]
    assert not AnalysisJobMessage.objects.filter(message__in=ordinary).exists()


@pytest.mark.parametrize("spread_across_chats", [False, True])
def test_completion_and_normal_messages_share_the_existing_round_budget(
    followup_case, settings, spread_across_chats,
):
    settings.CHAT_ANALYSIS_BATCH_MESSAGES = 3
    settings.CHAT_ANALYSIS_LLM_ENABLED = True
    settings.CHAT_ANALYSIS_AUTO_CREATE_EVENTS = False
    owner, space, chat, _, _ = followup_case
    second_chat = (
        make_conversation(space, "more-recent")
        if spread_across_chats else chat
    )
    ordinary = [
        add_message(chat, 2),
        add_message(second_chat, 3),
        add_message(second_chat, 4),
    ]
    for row in ordinary:
        origin(row, owner, space, f"ordinary-{row.ingest_seq}", timezone.now())
    _event_with_origin(followup_case, 1, "original")
    feedback, _ = _feedback(followup_case, 5, "original")
    admitted = schedule_user(
        owner.pk, timezone.now(), lane="recent", dispatch=False,
    )

    with (
        patch("chat_analysis.execution._prepare_chunk", return_value=({}, [])),
        patch("chat_analysis.tasks.dispatch_pending_analysis"),
    ):
        execute_analysis_job_task.run(admitted.pk, worker_id="budget-worker")

    done = AnalysisJobMessage.objects.filter(
        message__conversation__space=space, completed_at__isnull=False,
    )
    assert set(done.values_list("message_id", flat=True)) == {
        feedback.pk, ordinary[0].pk, ordinary[1].pk,
    }
    assert done.get(message=feedback).job_id == admitted.pk


def test_priority_completion_publishes_while_another_user_is_queued(
    followup_case, settings,
):
    settings.CHAT_ANALYSIS_LLM_ENABLED = True
    settings.CHAT_ANALYSIS_AUTO_CREATE_EVENTS = True
    owner, space, chat, job, note = followup_case
    event = _event_with_origin(followup_case, 1, "original")
    message, setup = _feedback(followup_case, 2, "original")
    setup.delete()
    boundary = timezone.now().isoformat()
    specification = {
        "scheduled_message_scope": True, "boundary": boundary,
        "analysis_lane": "recent",
    }
    job.state = AnalysisJob.State.READY
    job.specification = {**specification, "completion_priority": True}
    job.checkpoint = {"event_map_ready": True}
    job.save(update_fields=("state", "specification", "checkpoint"))
    create_event_suggestion(
        actor=owner, note=note, analysis_job=job, title=event.title,
        summary="INC123 is complete", event_key=event.event_key,
        status=Event.Status.DONE, source_seqs=[message.ingest_seq],
    )
    unrelated = create_event_suggestion(
        actor=owner, note=note, analysis_job=job, title="New event",
        summary="Still needs normal reduction", event_key="unrelated-new",
        status=Event.Status.OPEN, source_seqs=[message.ingest_seq],
    )
    other_owner = User.objects.create_user(username="other-priority-user")
    SpaceMembership.objects.create(
        space=space, user=other_owner, role=SpaceMembership.Role.MAINTAINER,
    )
    other_chat = make_conversation(space, "other-priority-chat")
    waiting = make_job(space, other_owner, other_chat, key="other-priority")
    waiting.specification = specification
    waiting.save(update_fields=("specification",))

    assert publish_ready_event_batches(
        space_id=space.pk, boundary=boundary, lane="recent",
    ) == 1
    event.refresh_from_db()
    unrelated.refresh_from_db()
    waiting.refresh_from_db()
    assert event.status == Event.Status.DONE
    assert event.evidence.filter(message=message).exists()
    assert unrelated.status == EventSuggestion.Status.PENDING
    assert waiting.state == AnalysisJob.State.QUEUED


def test_recover_legacy_reply_metadata_verifies_archive_and_is_idempotent(
    followup_case, settings, tmp_path,
):
    owner, space, conversation, _job, _note = followup_case
    settings.CHAT_UPLOAD_ARCHIVE_DIR = str(tmp_path)
    message = add_message(conversation, 2, "INC123 is complete")
    batch = origin(message, owner, space, "legacy-archive", timezone.now())
    pointer = message.origins.get()
    pointer.upload_item.path = "messages.jsonl"
    pointer.upload_item.save(update_fields=("path",))
    pointer.locator_key = "line:1"
    pointer.record_locator = {"file": "messages.jsonl", "line": 1}
    pointer.save(update_fields=("locator_key", "record_locator"))
    archived = archive(1, "INC123 is complete", reply=True)
    archive_path(batch).write_bytes(archived)
    batch.archive_sha256 = hashlib.sha256(archived).hexdigest()
    batch.save(update_fields=("archive_sha256",))

    output = StringIO()
    call_command(
        "recover_archive_reply_refs", batch=str(batch.uuid), stdout=output,
    )
    pointer.refresh_from_db()
    assert "recoverable=1" in output.getvalue()
    assert "analysis_reference" not in pointer.record_locator
    archive_path(batch).write_bytes(archived + b"changed")
    with pytest.raises(CommandError, match="checksum"):
        call_command(
            "recover_archive_reply_refs", batch=str(batch.uuid), apply=True,
        )
    archive_path(batch).write_bytes(archived)

    call_command(
        "recover_archive_reply_refs", batch=str(batch.uuid), apply=True,
    )
    pointer.refresh_from_db()
    assert pointer.record_locator["analysis_reference"] == {
        "namespace": "account:local-account-1",
        "source_id": "2",
        "reply_id": "1",
    }
    output = StringIO()
    call_command(
        "recover_archive_reply_refs", batch=str(batch.uuid), apply=True,
        stdout=output,
    )
    assert "No missing references" in output.getvalue()
