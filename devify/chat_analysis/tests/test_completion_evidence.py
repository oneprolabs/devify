import pytest

from chat_analysis.completion_evidence import (
    evidence_clause,
    scope_matches,
    unfinished_goal,
)
from chat_analysis.event_reducer import _model_groups
from chat_analysis.keys import entities_from_text, entity_from_text


@pytest.mark.parametrize(
    "body,quote,expected",
    [
        ("收到", "收到", False),
        ("好的", "好的", False),
        ("OK", "OK", False),
        ("1", "1", False),
        ("知道了", "知道了", False),
        ("明白", "明白", False),
        ("我看看", "我看看", False),
        ("稍后处理", "稍后处理", False),
        ("已完成吗？", "已完成", False),
        ("已完成？", "已完成", False),
        ("已经完成了吗?", "已经完成", False),
        ("是否已经发送？", "已经发送", False),
        ("还没有完成", "完成", False),
        ("并未完成", "完成", False),
        ("我没有说已经完成", "已经完成", False),
        ("我并非已经完成验收。", "已经完成验收", False),
        ("如果完成了通知我", "完成了", False),
        ("明天会完成。", "完成", False),
        ("计划今天提交。", "提交", False),
        ("正在处理。", "处理", False),
        ("预计下午完成。", "完成", False),
        ("I will send it tomorrow.", "send it", False),
        ("Have you completed it?", "completed it", False),
        ("I have not completed it.", "completed it", False),
        ("Bob 说过「已完成」。", "已完成", False),
        ("我已经发了，不过发错版本，需要重新发送。", "已经发了", False),
        ("INC123 和 INC456 已完成", "已完成", False),
        ("我已完成验收。", "已完成验收", True),
        ("我已完成验收，Bob 还没交报告。", "已完成验收", True),
        ("我已经发了，但客户还没有确认。", "已经发了", True),
        ("已经部署，但还未测试。", "已经部署", True),
        ("I sent the report.", "I sent the report", True),
        ("INC123已完成", "", True),
        ("INC123 处理中，INC456 已完成", "", True),
    ],
)
def test_completion_uses_original_clause(body, quote, expected):
    assert bool(evidence_clause([body], "complete", quote)) == expected


@pytest.mark.parametrize(
    "body,expected",
    [
        ("INC123已完成", {"inc123"}),
        ("已完成INC123", {"inc123"}),
        ("INC-123 已处理", {"inc123"}),
        ("inc_123 已解决", {"inc123"}),
        ("INC123 已完成，INC123 可以关闭", {"inc123"}),
        ("INC123 处理中，INC456 已完成", {"inc123", "inc456"}),
        ("INC123 和 INC456 状态不同", {"inc123", "inc456"}),
        ("INC1234 已完成", {"inc1234"}),
        ("CASE 123、TICKET-123、INC123", {"case123", "ticket123", "inc123"}),
        ("类似XINC123Y的单词", set()),
    ],
)
def test_entity_mentions_keep_exact_boundaries_and_namespaces(body, expected):
    assert entities_from_text(body) == expected
    assert entity_from_text(body) == (
        next(iter(expected)) if len(expected) == 1 else ""
    )


def test_positive_claim_targets_only_its_own_number():
    claim = evidence_clause(["INC123 处理中，INC456 已完成"], "complete")
    assert entities_from_text(claim) == {"inc456"}
    assert not scope_matches(claim, "INC123", exact=True)


@pytest.mark.parametrize(
    "actual,original",
    [
        ("本周报告已发送", "下周报告"),
        ("合同v1.pdf 已发送", "合同v2.pdf"),
        ("报告已发送", "发送合同"),
        ("合同已发送给李四", "发送合同给张三"),
        ("部署已完成", "测试报告"),
        ("CASE123 已解决", "INC123"),
        ("INC1234 已完成", "INC123"),
    ],
)
def test_exact_reply_does_not_override_conflicting_scope(actual, original):
    assert not scope_matches(actual, original, exact=True)


def test_delivery_does_not_replace_original_acceptance():
    assert unfinished_goal("请发送报告并等客户验收", "报告已发送", [])
    assert not unfinished_goal("请发送报告", "报告已发送", [])
    assert not unfinished_goal("部署并验收", "已完成验收", ["部署"])


@pytest.mark.parametrize(
    "body,kind,expected",
    [
        ("需求取消。", "cancel", True),
        ("这个任务不用做了。", "cancel", True),
        ("是否取消这个任务？", "cancel", False),
        ("合同发错版本，请重新发送。", "reopen", True),
        ("客户还在等待验收。", "waiting", True),
        ("明天可能又出现问题。", "reopen", False),
    ],
)
def test_explicit_non_delivery_transitions(body, kind, expected):
    assert bool(evidence_clause([body], kind)) == expected


def test_reducer_cannot_merge_different_named_instances():
    payload = [
        {"title": "交付报告", "entity": "inc123", "evidence": [{"text": text}]}
        for text in ("本周发送report-v1.pdf", "下周发送report-v2.pdf")
    ]
    for item in payload:
        item["summary"] = "发送报告"
    assert _model_groups(
        [[0], [1]],
        payload,
        lambda **_: {"groups": [[0, 1]]},
        compact=False,
    ) == [[0], [1]]


@pytest.mark.parametrize("body", [
    "已发现问题。", "已发生故障。", "已发现新的异常。", "已发生变化。",
    "已经发现合同存在错误。", "已经发生了新的问题。",
    "已完成一部分。", "已完成部分工作。", "完成了一半。",
    "已完成 50%。", "基本完成。", "大部分已经完成。", "差不多完成了。",
    "第一阶段已经完成。", "目前完成了前两项。",
    "已经完成三项，还有两项。", "已完成一部分，剩下明天处理。",
    "合同已经写完一半。", "Almost finished.", "Partially completed.",
    "90% complete.", "Completed phase one, phase two is pending.",
])
def test_unrelated_or_partial_feedback_does_not_complete_full_goal(body):
    assert not evidence_clause([body], "complete")


@pytest.mark.parametrize("body", [
    "已发。", "已发送。", "合同已发。", "已发给客户。",
    "已经发送给张三。", "报告已发出。", "我把文件发过去了。",
    "我已把合同发送给客户。", "The report has been sent.",
    "I have sent the contract.",
])
def test_colloquial_dispatch_is_only_evidence_for_sending(body):
    clause = evidence_clause([body], "complete")
    assert clause
    assert scope_matches(clause, "发送", exact=True)
    assert not scope_matches(clause, "完成部署", exact=True)


@pytest.mark.parametrize("body", [
    "不需要重新发送了。", "无需重新处理。", "不用重新部署。",
    "不需要回滚。", "没有必要返工。", "不用再发了。",
    "不需要重新验收。", "是否需要重新发送？", "要不要回滚？",
    "如果还有问题再重新处理。", "可能需要重新部署。",
    "不存在版本错误。", "No need to resend.",
    "We do not need to reopen this.", "Should we roll back?",
])
def test_withdrawn_or_hypothetical_rework_is_not_reopen(body):
    assert not evidence_clause([body], "reopen")


def test_completion_uses_local_correction_scope_even_for_quote():
    report = "我已发送报告。Bob 的合同需要重发。"
    assert "发送报告" in evidence_clause([report], "complete", "已发送报告")
    contract = "合同已经发送，但是发错版本了，需要重新发送。"
    assert not evidence_clause([contract], "complete", "合同已经发送")
    report = "报告已经提交，但报告内容错误，需要重新提交。"
    assert not evidence_clause([report], "complete", "报告已经提交")
    question = "我已发送报告，合同要不要重发？"
    assert evidence_clause([question], "complete", "我已发送报告")
    assert not evidence_clause([question], "reopen")


def test_known_goal_disambiguates_phase_and_same_message_assertions():
    assert evidence_clause(
        ["第一阶段已经完成。"], "complete", action="完成第一阶段",
    )
    text = ["合同已经发送。报告提交完成。"]
    assert "合同" in evidence_clause(text, "complete", action="发送合同")
    assert "报告" in evidence_clause(text, "complete", action="提交报告")


def test_compound_description_can_never_prove_its_own_coverage():
    assert unfinished_goal(
        "部署并测试系统", "已经部署", ["部署并测试系统"],
    )
    assert not unfinished_goal("部署并测试系统", "测试通过", ["部署完成"])


@pytest.mark.parametrize("object_name", ["申请", "审批", "测试流程"])
def test_starting_a_workflow_is_not_sending_or_completing_the_workflow(
    object_name,
):
    clause = evidence_clause([f"已发起{object_name}。"], "complete")
    assert clause
    assert scope_matches(clause, f"发起{object_name}", exact=True)
    assert not scope_matches(clause, "发送合同", exact=True)
    assert not scope_matches(clause, "审批通过", exact=True)
    assert not scope_matches(clause, "完成测试", exact=True)


def test_distinct_chinese_order_ids_cannot_share_completion():
    assert not scope_matches(
        "订单 123 合同已发送", "发送订单 456 合同", exact=True,
    )
    assert scope_matches("订单 123 合同已发送", "发送 order123 合同")


def test_payment_of_a_bill_is_grounded_as_payment():
    clause = evidence_clause(["已付完账单。"], "complete")
    assert clause
    assert scope_matches(clause, "支付账款")
