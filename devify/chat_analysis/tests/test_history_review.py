import json
from datetime import datetime, timedelta, timezone
from io import StringIO
from types import SimpleNamespace

import pytest
from django.core.management import call_command
from django.core.management.base import CommandError

from chat_analysis import event_resolution
from chat_analysis.event_resolution import assignment_rows
from chat_analysis.history_review import Review, _ordered_reviews
from chat_analysis.models import EventEvidence
from chat_analysis.tests import test_event_resolution as fixtures
from spaces.models import SpaceAuditLog

assignment = fixtures.assignment
work = fixtures.work


def _review(message_id, kind, minutes, references=(), clause=None):
    at = datetime(2026, 1, 1, tzinfo=timezone.utc)
    message = SimpleNamespace(
        pk=message_id, occurred_at=at + timedelta(minutes=minutes)
    )
    return Review(
        kind,
        SimpleNamespace(
            kind=kind,
            message=message,
            clause=clause or kind,
        ),
        references=frozenset(references),
    )


def test_independent_history_proofs_follow_business_time():
    early = _review(3, "complete", 1, ("deploy",))
    late = _review(1, "complete", 2, ("test",))
    ordered, conflict = _ordered_reviews([late, early, early])
    assert ordered == (early, late)
    assert not conflict


def test_equal_time_conflict_does_not_choose_by_message_id():
    complete = _review(3, "complete", 1, ("deploy",))
    reopen = _review(2, "reopen", 1, ("deploy",))
    independent = _review(1, "complete", 1, ("test",))
    ordered, conflict = _ordered_reviews([complete, independent, reopen])
    assert ordered == (independent,)
    assert conflict


def test_same_message_keeps_distinct_completed_clauses():
    report = _review(1, "complete", 1, ("report",), "报告已发送")
    contract = _review(1, "complete", 1, ("contract",), "合同已发送")
    ordered, conflict = _ordered_reviews([report, contract, report])
    assert ordered == (report, contract)
    assert not conflict


def _command(space, event, **kwargs):
    output = StringIO()
    call_command(
        "review_unfinished_events",
        space=str(space.pk),
        event=event,
        stdout=output,
        **kwargs,
    )
    return [json.loads(line) for line in output.getvalue().splitlines()]


@pytest.mark.django_db
def test_review_more_than_one_page_and_independent_actions(work):
    _, space, _, message, note, propose, accept = work
    original = message(1, "INC123 请发送合同并部署系统")
    event = accept(propose(
        original, "open", actions=[
            assignment(original),
            assignment(original, "deploy", "部署系统", sender="bob"),
        ],
    ))
    # Ingestion order differs from the business timeline.
    deploy = message(3, "部署完成", hour=2, sender="bob", reply=original)
    sent = message(2, "合同已发送", hour=1, reply=original)
    note(deploy)
    note(sent)
    for seq in range(4, 105):
        note(message(seq, "收到，谢谢。", hour=3, reply=original))
    preview = _command(space, event.pk)
    assert preview[0]["planned_evidence"] == 2
    assert preview[-1]["dry_run"]
    assert preview[-1]["failed"] == 0
    assert not EventEvidence.objects.filter(
        event=event, message_id__in=(sent.pk, deploy.pk),
    ).exists()

    report = _command(space, event.pk, apply=True)[-1]
    assert report["updated_actions"] == 2
    assert list(assignment_rows(event).values_list(
        "action_status", flat=True,
    )) == ["done", "done"]
    event.refresh_from_db()
    assert event.status == "done"
    assert set(EventEvidence.objects.filter(event=event).values_list(
        "message_id", flat=True,
    )) >= {sent.pk, deploy.pk}
    audits = SpaceAuditLog.objects.filter(
        space=space, action="chat.event_state_changed",
    )
    before = audits.count()
    assert before
    assert _command(space, event.pk, apply=True)[-1]["updated_actions"] == 0
    assert audits.count() == before


@pytest.mark.django_db
def test_review_missing_event_is_not_success(work):
    _, space, _, _, _, _, _ = work
    with pytest.raises(CommandError, match="Requested event not found"):
        _command(space, 999999)


@pytest.mark.django_db
def test_review_failure_is_nonzero_and_reports_retry(work, monkeypatch):
    _, space, _, message, _, propose, accept = work
    event = accept(propose(message(1, "INC123 请发送合同"), "open"))

    def failed(*args, **kwargs):
        raise RuntimeError("private payload")

    from chat_analysis.management.commands import review_unfinished_events

    monkeypatch.setattr(review_unfinished_events, "inspect_event", failed)
    stdout, stderr = StringIO(), StringIO()
    with pytest.raises(CommandError, match="Event review failed"):
        call_command(
            "review_unfinished_events",
            space=str(space.pk), event=event.pk, stdout=stdout, stderr=stderr,
        )
    result = json.loads(stdout.getvalue().splitlines()[-1])
    assert result["status"] == "failed"
    assert result["retry_event"] == event.pk
    assert "private payload" not in stderr.getvalue()


@pytest.mark.parametrize("order", [(0, 1), (1, 0)])
def test_partial_plan_combines_the_two_actual_steps(monkeypatch, order):
    event = SimpleNamespace(
        status="open", status_resolution=None, space_id="s", opened_at=None,
    )
    at = datetime(2026, 1, 1, tzinfo=timezone.utc)
    origin = SimpleNamespace(pk=1, text="部署并测试系统")
    row = SimpleNamespace(
        pk=8, action_status="open", action="部署并测试系统",
        message_id=1, sender_key="alice", kind="action",
        reference="rollout",
    )
    monkeypatch.setattr(event_resolution, "valid_source", lambda *_: True)
    monkeypatch.setattr(
        event_resolution, "_source_scope", lambda *_: (origin, [row]),
    )
    monkeypatch.setattr(
        event_resolution, "source_texts", lambda source: [source.text],
    )

    def protected(event, proof):
        record = event.status_resolution or {}
        return (
            bool(record) and proof.message.occurred_at
            <= datetime.fromisoformat(record["at"]),
            record.get("source"),
        )

    monkeypatch.setattr(event_resolution, "_protected", protected)
    texts = [("已经部署", 1), ("测试通过", 2)]
    for count, i in enumerate(order, 1):
        text, age = texts[i]
        message = SimpleNamespace(
            pk=i + 2, occurred_at=at + timedelta(hours=age),
            message_key=str(i), conversation_id=1, sender_key="alice",
        )
        proof = event_resolution.Proof("complete", message, text)
        plan = {}
        status, rows = event_resolution.assess_resolution(
            event, proof, {}, [row], plan=plan,
        )
        if count == 1:
            assert status == "partial"
            assert not rows
        else:
            assert status == "complete"
            assert rows == (row,)
        event.status, event.status_resolution = (
            event_resolution.project_resolution(
                event, proof, status, origin="automatic", plan=plan,
            )
        )
    assert event.status == "done"
    assert event.status_resolution["message_id"] == 3
