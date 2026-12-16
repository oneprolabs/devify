from datetime import datetime, timedelta, timezone
from uuid import uuid4

import pytest

from chat_analysis.event_relevance import resolve_participant_evidence
from chat_domain.models import Message


@pytest.mark.parametrize(
    ("kind", "expected"),
    [("follow_up", "follow_up"), (None, "action"), ("unknown", "action")],
)
def test_follow_up_kind_applies_only_to_a_grounded_assignment(kind, expected):
    quote = "I will remind QA tomorrow."
    message = Message(pk=12, ingest_seq=1, sender_key="alice")
    update = {
        "seq": 1, "quote": quote, "state": "open", "link": "commitment",
        "action": "Remind QA", "kind": kind,
    }
    evidence = resolve_participant_evidence(
        [update], [message], [message], ["matter"], lambda _: [quote], {},
    )
    assert [(item["state"], item["kind"]) for item in evidence] == [
        ("open", expected),
    ]
    # The same classification is not a task when the source is a confirmation.
    acknowledgment = resolve_participant_evidence(
        [update], [message], [message], ["confirmation"],
        lambda _: [quote], {},
    )
    assert [
        (item["state"], item["kind"]) for item in acknowledgment
    ] == [("related", "action")]


@pytest.mark.parametrize(
    ("body", "quote", "sender", "reply", "expected"),
    [
        ("我已完成验收。", "我已完成验收", "alice", 10, True),
        ("我已完成验收。Bob 还没交报告。", "我已完成验收", "alice", 10, True),
        ("I sent the report.", "I sent the report", "alice", 10, True),
        ("收到。", "收到", "alice", 10, False),
        ("我并非已经完成验收。", "已经完成验收", "alice", 10, False),
        ("我已完成验收。", "我已完成验收", "bob", 10, False),
        ("我已完成验收。", "我已完成验收", "alice", 99, False),
        ("我已完成验收。", "我已完成验收", "alice", None, False),
    ],
)
def test_confirmation_role_needs_quoted_self_completion(
    body, quote, sender, reply, expected,
):
    conversation = uuid4()
    now = datetime.now(timezone.utc)
    message = Message(
        pk=12, ingest_seq=2, sender_key=sender, conversation_id=conversation,
        occurred_at=now, reply_to_id=reply,
    )
    actions = {"review": {
        "message_id": 10, "sender_key": "alice", "sender_name": "Alice",
        "conversation_id": conversation, "occurred_at": now - timedelta(1),
    }}
    rows = resolve_participant_evidence(
        [{
            "seq": 2, "quote": quote, "state": "done",
            "link": "speaker", "ref": "review",
        }],
        [message], [message], ["confirmation"], lambda _: [body], actions,
    )
    references = [row["reference"] for row in rows]
    assert references == (["review"] if expected else [])
