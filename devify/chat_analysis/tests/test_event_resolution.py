import json
from datetime import timedelta
from io import StringIO

import pytest
from django.contrib.auth.models import User
from django.core.management import call_command
from django.utils import timezone
from rest_framework.test import APIClient

from chat_analysis import execution
from chat_analysis.event_resolution import assignment_rows
from chat_analysis.followups import (
    reconcile_completion,
    reconsider_after_publication,
)
from chat_analysis.models import (
    AnalysisJob,
    Event,
    EventEvidence,
    EventSuggestion,
)
from chat_analysis.services import add_note_evidence, create_note
from chat_analysis.suggestions import (
    create_event_suggestion,
    review_event_suggestion,
)
from chat_analysis.tests.test_event_identity import (
    add_message,
    make_conversation,
    make_job,
    make_space,
)
from chat_domain.models import ConversationIdentity
from spaces.models import SpaceAuditLog

pytestmark = pytest.mark.django_db


@pytest.fixture
def work():
    actor = User.objects.create_user(username="resolution-owner")
    space = make_space(actor)
    chat = make_conversation(space)
    start = timezone.now() - timedelta(days=1)

    def message(seq, text, *, hour=0, sender="alice", reply=None, room=chat):
        row = add_message(room, seq, text, start + timedelta(hours=hour))
        row.sender_key = sender
        row.reply_to = reply
        row.save(update_fields=("sender_key", "reply_to"))
        return row

    def note(row):
        job = make_job(
            space,
            actor,
            row.conversation,
            row.ingest_seq,
            request_key=f"resolution-job:{row.pk}",
        )
        job.state = AnalysisJob.State.READY
        job.save(update_fields=("state",))
        source_note = create_note(
            actor=actor,
            space=space,
            note_key=f"source:{row.pk}",
            title="Task note",
            content="Synthetic test",
            analysis_job=job,
        )
        add_note_evidence(actor=actor, note=source_note, message=row)
        return source_note

    def propose(
        row,
        status,
        *,
        key="contract",
        resolution=None,
        actions=(),
        deferred=False,
    ):
        source_note = note(row)
        return create_event_suggestion(
            actor=actor,
            note=source_note,
            analysis_job=source_note.analysis_job,
            event_key=key,
            entity_key="inc123",
            title="INC123 发送合同",
            summary="Synthetic result",
            status=status,
            source_seqs=[row.ingest_seq],
            participant_evidence=actions,
            resolution=resolution,
            deferred=deferred,
        )

    def accept(proposal):
        return review_event_suggestion(
            actor=actor,
            suggestion=proposal,
            decision=EventSuggestion.Status.ACCEPTED,
        ).event

    return actor, space, chat, message, note, propose, accept


def assignment(
    message, reference="send", action="发送合同", sender="alice", **fields
):
    return {
        "message": message,
        "sender_key": sender,
        "state": "open",
        "reference": reference,
        "action": action,
        **fields,
    }


@pytest.mark.parametrize(
    "order,rework,expected",
    [
        (("done", "discussion"), False, Event.Status.DONE),
        (("discussion", "done"), False, Event.Status.DONE),
        (("done", "discussion"), True, Event.Status.IN_PROGRESS),
        (("discussion", "done"), True, Event.Status.IN_PROGRESS),
    ],
)
def test_same_business_timeline_with_different_ingest_order(
    work, order, rework, expected
):
    _, _, _, message, _, propose, accept = work
    original = message(1, "INC123 请发送合同")
    event = accept(
        propose(original, Event.Status.OPEN, actions=[assignment(original)])
    )
    for seq, kind in enumerate(order, 2):
        if kind == "done":
            row = message(seq, "INC123 合同已发送", hour=1, reply=original)
            accept(propose(row, Event.Status.DONE))
        else:
            row = message(
                seq,
                (
                    "合同版本错误，请重新发送。"
                    if rework
                    else "补充讨论合同条款。"
                ),
                hour=2,
                reply=original,
            )
            accept(
                propose(
                    row,
                    Event.Status.IN_PROGRESS,
                    resolution=(
                        {"kind": "reopen", "seq": seq} if rework else None
                    ),
                    actions=[assignment(row, "resend")] if rework else (),
                )
            )
    event.refresh_from_db()
    assert event.status == expected
    assert event.last_activity_at == original.occurred_at + timedelta(hours=2)
    assert event.status_resolution["kind"] == (
        "reopen" if rework else "complete"
    )
    if rework:
        assert (
            assignment_rows(event).get(reference="resend").action_status
            == "open"
        )


@pytest.mark.parametrize(
    "body",
    [
        "收到",
        "已发送？",
        "我没有说已经发送",
        "如果已经发送，请确认",
        "INC456 合同已发送",
        "已发送报告，不是合同",
    ],
)
def test_model_done_with_valid_message_id_cannot_bypass_proof(work, body):
    _, _, _, message, _, propose, accept = work
    original = message(1, "INC123 请发送合同")
    event = accept(propose(original, "open", actions=[assignment(original)]))
    feedback = message(2, body, hour=1, reply=original)
    accept(
        propose(
            feedback,
            "done",
            resolution={"kind": "complete", "seq": 2},
        )
    )
    event.refresh_from_db()
    assert event.status != "done"
    assert assignment_rows(event).get(reference="send").action_status == "open"


def test_unresolved_reply_waits_for_original_instead_of_using_number(work):
    _, space, _, message, _, propose, accept = work
    original = message(1, "INC123 请发送合同")
    feedback = message(2, "INC123 合同已发送", hour=1, reply=original)
    proposal = propose(
        feedback,
        "done",
        key="held",
        deferred=True,
        actions=[
            {"message": feedback, "sender_key": "alice", "state": "related"}
        ],
    )
    assert not reconcile_completion(proposal)
    assert not Event.objects.filter(space=space).exists()
    target = accept(propose(original, "open", actions=[assignment(original)]))
    reconsider_after_publication(target)
    target.refresh_from_db()
    assert target.status == "done"
    assert target.evidence.filter(message=feedback).exists()
    assert not reconcile_completion(proposal)
    assert Event.objects.filter(space=space).count() == 1


@pytest.mark.parametrize("verified", [False, True])
def test_cross_chat_uses_identity_and_same_business_object(work, verified):
    actor, space, chat, message, _, propose, accept = work
    other = make_conversation(space, "delivery")
    original = message(1, "INC123 请发送合同")
    event = accept(propose(original, "open", actions=[assignment(original)]))
    if verified:
        ConversationIdentity.objects.bulk_create(
            [
                ConversationIdentity(
                    user=actor, conversation=chat, sender_key="alice"
                ),
                ConversationIdentity(
                    user=actor, conversation=other, sender_key="key-in-dm"
                ),
            ]
        )
    feedback = message(
        1, "INC123 合同已发送", hour=1, sender="key-in-dm", room=other
    )
    accept(propose(feedback, "done"))
    event.refresh_from_db()
    assert (event.status == "done") == verified
    assert (
        assignment_rows(event).get(reference="send").action_status == "done"
    ) == verified


@pytest.mark.parametrize("action_count", [2, 14])
def test_one_actor_finishing_one_action_does_not_close_other_work(
    work, action_count
):
    _, _, _, message, _, propose, accept = work
    original = message(1, "INC123 请发送合同，其他管理员审核。")
    actions = [assignment(original)] + [
        assignment(original, f"audit-{i}", "审核报告", f"reviewer-{i}")
        for i in range(action_count - 1)
    ]
    event = accept(propose(original, "open", actions=actions))
    accept(propose(message(2, "合同已发送。", hour=1, reply=original), "done"))
    event.refresh_from_db()
    assert event.status == "in_progress"
    rows = assignment_rows(event)
    assert rows.get(reference="send").action_status == "done"
    assert rows.filter(action_status="open").count() == action_count - 1


def test_user_patch_protects_reopen_but_does_not_block_newer_evidence(work):
    actor, space, _, message, _, propose, accept = work
    original = message(1, "INC123 请发送合同")
    event = accept(propose(original, "open", actions=[assignment(original)]))
    client = APIClient()
    client.force_authenticate(user=actor)
    path = f"/api/v1/events/{event.pk}"
    assert (
        client.patch(path, {"title": "合同交付"}, format="json").status_code
        == 200
    )
    assert not SpaceAuditLog.objects.filter(
        space=space,
        action="chat.event_state_changed",
    ).exists()
    response = client.patch(path, {"status": "open"}, format="json")
    assert response.status_code == 200
    accept(propose(message(2, "合同已发送", hour=1, reply=original), "done"))
    event.refresh_from_db()
    assert event.status == "open"
    assert event.status_resolution["source"] == "manual"
    # Advance only the clock used for the later, verified business feedback.
    newer = message(3, "合同已发送", hour=1, reply=original)
    newer.occurred_at = timezone.now()
    newer.save(update_fields=("occurred_at",))
    accept(propose(newer, "done"))
    event.refresh_from_db()
    assert event.status == "done"


def test_review_preview_apply_and_idempotency(work):
    _, space, _, message, note, propose, accept = work
    original = message(1, "INC123 请发送合同")
    event = accept(propose(original, "open", actions=[assignment(original)]))
    feedback = message(2, "不用做了。", hour=1, reply=original)
    note(feedback)

    def run(*flags, **kwargs):
        output = StringIO()
        call_command(
            "review_unfinished_events",
            *flags,
            space=str(space.pk),
            event=event.pk,
            stdout=output,
            **kwargs,
        )
        return [json.loads(line) for line in output.getvalue().splitlines()]

    first, counts = run()
    assert first["message_id"] == feedback.pk
    assert counts["cancel"] == 1
    event.refresh_from_db()
    assert event.status == "open"
    assert not EventEvidence.objects.filter(
        event=event, message=feedback
    ).exists()
    assert run(apply=True)[-1]["updated"] == 1
    event.refresh_from_db()
    assert event.status == "done"
    assert event.status_resolution["kind"] == "cancel"
    assert assignment_rows(event).get(reference="send").action_status == "done"
    assert run(apply=True)[-1]["updated"] == 0
    assert (
        SpaceAuditLog.objects.filter(
            space=space,
            action="chat.event_state_changed",
        ).count()
        == 1
    )


def test_explicit_reply_keeps_an_old_candidate_under_context_pressure(work):
    actor, space, chat, message, _, propose, accept = work
    original = message(1, "INC123 请发送合同")
    event = accept(propose(original, "open", actions=[assignment(original)]))
    for i in range(execution.EXISTING_EVENT_CONTEXT_LIMIT + 3):
        noise = Event.objects.create(
            space=space,
            created_by=actor,
            event_key=f"noise-{i}",
            title="Independent work",
            status="open",
            last_activity_at=timezone.now(),
        )
        source = message(2 + i, "其他事项", hour=1)
        EventEvidence.objects.create(
            event=noise, message=source, created_by=actor
        )
    feedback = message(200, "合同已发送", hour=2, reply=original)
    anchors = execution._anchored_events(
        space, [feedback], {feedback.pk: original}
    )
    assert anchors[0].pk == event.pk


@pytest.mark.parametrize("order", [("deploy", "test"), ("test", "deploy")])
def test_compound_assignment_needs_both_observed_steps(work, order):
    _, space, _, message, _, propose, accept = work
    original = message(1, "INC123 请部署并测试系统")
    event = accept(propose(
        original, "open",
        actions=[assignment(original, "rollout", "部署并测试系统")],
    ))
    for index, step in enumerate(order, 2):
        hour, body = {
            "deploy": (1, "已经部署，尚未测试。"),
            "test": (2, "测试通过。"),
        }[step]
        feedback = message(index, body, hour=hour, reply=original)
        accept(propose(feedback, "done"))
        event.refresh_from_db()
        action = assignment_rows(event).get(reference="rollout")
        if index == 2:
            assert action.action_status == "open"
            assert event.status != "done"
        else:
            assert action.action_status == "done"
            assert event.status == "done"
            assert event.status_resolution["kind"] == "complete"
            assert event.status_resolution["at"] == (
                original.occurred_at + timedelta(hours=2)
            ).isoformat()
    assert SpaceAuditLog.objects.filter(
        space=space, action="chat.event_action_resolved",
        resource_id=str(event.pk),
    ).count() == 1


def test_cancelling_contract_does_not_cancel_invoice(work):
    _, space, _, message, _, propose, accept = work
    original = message(1, "INC123 张三发送合同，李四开发票。")
    event = accept(propose(
        original, "open",
        actions=[
            assignment(original, "send", "发送合同", "zhang"),
            assignment(original, "invoice", "开发票", "li"),
        ],
    ))
    feedback = message(2, "合同取消了，发票照常开。", hour=1, reply=original)
    accept(propose(feedback, "open", resolution={"kind": "cancel", "seq": 2}))
    event.refresh_from_db()
    assert event.status != "done"
    rows = assignment_rows(event)
    assert rows.get(reference="send").action_status == "done"
    assert rows.get(reference="invoice").action_status == "open"
    audit = SpaceAuditLog.objects.get(
        space=space, action="chat.event_action_resolved",
        resource_id=str(event.pk),
    )
    assert audit.metadata["after"] == "cancelled"
    assert audit.metadata["reference"] == "send"


def test_reopen_cannot_use_only_a_model_preference(work):
    _, _, _, message, _, propose, accept = work
    original = message(1, "INC123 请部署系统")
    event = accept(propose(
        original, "open", actions=[assignment(original, "deploy", "部署")],
    ))
    accept(propose(message(2, "部署完成", hour=1, reply=original), "done"))
    feedback = message(3, "部署失败，需要回滚。", hour=2, sender="stranger")
    accept(propose(
        feedback, "in_progress", resolution={"kind": "reopen", "seq": 3},
    ))
    event.refresh_from_db()
    assert event.status == "done"
    assert event.status_resolution["kind"] == "complete"


def test_reopen_fault_and_request_in_same_model_quote(work):
    _, _, _, message, _, propose, accept = work
    original = message(1, "INC123 请发送合同")
    event = accept(propose(original, "open", actions=[assignment(original)]))
    accept(propose(message(2, "INC123 合同已发送", hour=1, reply=original),
                   "done"))
    body = "INC123 合同版本错误，请重新发送。"
    feedback = message(3, body, hour=2, reply=original)
    accept(propose(feedback, "in_progress", resolution={
        "kind": "reopen", "seq": 3, "quote": body,
    }))
    event.refresh_from_db()
    assert event.status == "in_progress"
    assert event.status_resolution["kind"] == "reopen"


@pytest.mark.parametrize(
    "first_status, first_resolution",
    [("in_progress", None), ("in_progress", {
        "kind": "waiting", "seq": 2, "quote": "INC123 合同已提交，尚未发送。",
    })],
)
def test_grounded_step_survives_model_waiting(
    work, first_status, first_resolution,
):
    _, _, _, message, _, propose, accept = work
    original = message(1, "INC123 请提交并发送合同")
    event = accept(propose(original, "open", actions=[
        assignment(original, action="提交并发送合同"),
    ]))
    first = message(2, "INC123 合同已提交，尚未发送。", hour=1, reply=original)
    accept(propose(first, first_status, resolution=first_resolution))
    event.refresh_from_db()
    assert event.status == "in_progress"
    assert (event.status_resolution or {}).get("kind") == "partial"
    assert assignment_rows(event).get(reference="send").action_status == "open"
    second = message(3, "INC123 合同已经发送给客户。", hour=2, reply=original)
    accept(propose(second, "done"))
    event.refresh_from_db()
    assert event.status == "done"
    assert assignment_rows(event).get(reference="send").action_status == "done"


@pytest.mark.parametrize(
    "suffix, expected_events",
    [("", 1), ("另请今天提交报价单。", 2)],
)
def test_conditional_rework_only_does_not_create_an_event(
    work, settings, monkeypatch, suffix, expected_events,
):
    settings.CHAT_ANALYSIS_AUTO_CREATE_EVENTS = True
    _, space, _, message, note, propose, accept = work
    original = message(1, "INC123 请发送合同")
    event = accept(propose(original, "open", actions=[assignment(original)]))
    accept(propose(message(2, "INC123 合同已发送", hour=1, reply=original),
                   "done"))
    feedback = message(
        3, "如果 INC123 合同版本错了，再请你重新发送。" + suffix,
        hour=2, reply=original,
    )
    n = note(feedback)
    monkeypatch.setattr(execution, "_call_json", lambda **_: {"events": [{
        "action": "create", "title": "合同重发", "summary": "有误就重发",
        "status": "open", "sources": [{"seq": 3, "role": "matter"}],
    }]})
    events = execution._extract_events(
        n.analysis_job, [feedback], execution._message_payload([feedback]),
        "Simplified Chinese",
    )
    if events:
        execution._store_events(n.analysis_job, n, [feedback], events)
    event.refresh_from_db()
    assert event.status == "done"
    assert Event.objects.filter(space=space).count() == expected_events


@pytest.mark.parametrize(
    "body, expected_status",
    [
        ("INC123 合同已上传，合同也已发送。", "done"),
        ("INC123 合同已上传，报价单也已发送。", "in_progress"),
    ],
)
def test_compound_quote_keeps_only_scoped_steps(work, body, expected_status):
    _, _, _, message, _, propose, accept = work
    original = message(1, "INC123 请上传并发送合同")
    event = accept(propose(original, "open", actions=[
        assignment(original, action="上传并发送合同"),
    ]))
    feedback = message(2, body, hour=1, reply=original)
    accept(propose(feedback, "done", resolution={
        "kind": "complete", "seq": 2, "quote": body,
    }))
    event.refresh_from_db()
    assert event.status == expected_status


@pytest.mark.parametrize(
    "first, second",
    [
        ("合同已上传到档案库。", "合同已提交审批。"),
        ("合同已提交审批。", "合同已上传到档案库。"),
    ],
)
def test_upload_and_submission_are_distinct_steps(work, first, second):
    _, _, _, message, _, propose, accept = work
    goal = "上传合同到档案库，并提交审批"
    original = message(1, "INC123 请先" + goal)
    event = accept(propose(original, "open", actions=[
        assignment(original, action=goal),
    ]))
    for seq, body in enumerate((first, second), 2):
        feedback = message(seq, body, hour=seq - 1, reply=original)
        accept(propose(feedback, "done", resolution={
            "kind": "complete", "seq": seq, "quote": body,
        }))
        event.refresh_from_db()
        action = assignment_rows(event).get(reference="send")
        if seq == 2:
            assert event.status == "in_progress"
            assert action.action_status == "open"
            assert event.status_resolution["kind"] == "partial"
        else:
            assert event.status == "done"
            assert action.action_status == "done"
            assert event.status_resolution["kind"] == "complete"
