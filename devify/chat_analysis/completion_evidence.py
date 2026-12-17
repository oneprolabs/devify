"""Validate the text supporting a proposed transition, not the model label."""

import re
import unicodedata

from chat_analysis.keys import entities_from_text

ACKNOWLEDGMENTS = frozenset(
    {
        "1",
        "收到",
        "好的",
        "ok",
        "嗯",
        "知道了",
        "明白",
        "我看看",
        "稍后处理",
        "got it",
        "understood",
    }
)
_SENTENCE = re.compile(r"[^。!?;\n.!]+(?:\.(?!\s|$)[^。!?;\n.!]*)*[。!?;.]?")
_CLAUSE = re.compile(r"[,，]|(?<!\w)(?:but|however|although)(?!\w)")
_UNCERTAIN = re.compile(
    r"没有|并未|尚未|还未|还没|没说|并非|未能|未完成|未发送|未通过|"
    r"未提交|未修复|未部署|不算|不是|将会|将于|计划|准备|正在|"
    r"预计|明天|稍后|如果|只要|假如|是否|能否|是不是|吗(?:$|[\s。!?])|"
    r"说过|声称|转述|据说|[「」『』“”\"]|"
    r"\b(?:not|never|will|would|might|could|should|if|once|tomorrow|"
    r"expected|planning|said|says|claims|reported that)\b|n['’]t\b",
    re.I,
)
# Bare 发 is only an assertion at a clause boundary, not a word prefix.
_SEND = r"发送|发出|发给|发了|发过去|发(?=\s*(?:[。!?.;]|$))"
_STATEMENTS = {
    "complete": re.compile(
        r"已(?:经)?(?:全部|顺利)?(?:把.{0,44})?"
        rf"(?:完成|提交|提审|上传|{_SEND}|发起|部署|验收|确认|核对|"
        r"复核|交付|解决|处理|修复|支付|付款|发布|上线)|"
        r"(?:完成了|(?:部署|提交|发送|修复|发布|验收|交付|测试)完成|"
        r"测试通过|验收通过|付款成功|把.{1,44}发过去了|"
        r"已(?:经)?付完(?:账单|账款|款项)|"
        r"(?:已|已经)开发票|发票已(?:经)?开[好出了]?)|"
        r"(?:\bis\s+complete\b|\b(?:completed|finished|submitted|uploaded|"
        r"sent|deployed|confirmed|verified|accepted|delivered|"
        r"resolved|restored|paid|"
        r"released|passed|restarted)\b)",
        re.I,
    ),
    "cancel": re.compile(
        r"(?:取消(?:了|[。.!]|$)|已(?:经)?(?:取消|作废)|不用(?:做|跟进)了|"
        r"不需要跟进了|项目终止|原任务取消|停止跟进|"
        r"不用(?:再)?(?:部署|测试|发送|提交|交付|开票|发布)了|"
        r"\b(?:cancelled|canceled|is no longer required|"
        r"no need to follow up)\b)",
        re.I,
    ),
    "reopen": re.compile(
        r"(?:又出现|又看不到|再次(?:出现|复现)|没有生效|未生效|还(?:是|会)失败|"
        r"发错|版本错误|需要重(?:新|发|做)|请重(?:新|发|做)|返工|"
        r"未通过验收|验收未通过|需要回滚|(?:部署|发布|提交|交付)失败|"
        r"(?:报告|合同|文件|内容|部署|测试).{0,10}(?:有误|出错|错误)|"
        r"需要重发|"
        r"\b(?:recurred|regressed|failed again|still broken|wrong version|"
        r"needs? (?:rework|rollback)|must resend)\b)",
        re.I,
    ),
    "waiting": re.compile(
        r"等待|等.{1,24}(?:确认|验收|回复|处理)|待(?:客户|对方|验收|审核|确认)|"
        r"\b(?:waiting (?:for|on)|awaiting|pending (?:approval|review))\b",
        re.I,
    ),
}
_PARTIAL = re.compile(
    r"部分|一半|基本完成|大部分|差不多|仅完成|只完成|"
    r"(?:完成|完成了)(?:了)?(?:前|其中)[一二两三四五六七八九十\d]+[项个步]|"
    r"\b(?:almost|partly|partially|not quite|most of)\b", re.I,
)
_PROGRESS_PERCENT = re.compile(r"(?<![\d.])(\d+(?:\.\d+)?)\s*%")
_PHASE = re.compile(
    r"第[一二两三四五六七八九十\d]+阶段|"
    r"\bphase\s+(?:one|two|three|four|five|\d+)\b", re.I,
)
_REMAINING = re.compile(
    r"还(?:剩|有)|剩下|剩余|尚未全部|"
    r"\b(?:remaining|left to|still pending)\b", re.I,
)
_HYPOTHETICAL = re.compile(
    r"是否|如果|能否|是不是|要不要|假如|只要|可能|也许|预计|明天|"
    r"计划|准备|稍后|说过|声称|据说|转述|[「」『』“”\"]|"
    r"\b(?:if|once|should we|what if|might|could|would|will|planning|"
    r"tomorrow|said|says|claims|reported that)\b", re.I,
)
_WITHDRAWN = re.compile(
    r"(?:不需要|无需|不用|不必|没有必要|不存在|并非)"
    r"(?:再|重新)?|\b(?:no need|do not need|don't need|"
    r"not necessary|there is no)\b", re.I,
)
_REWORK_ONLY = re.compile(
    r"重新|再次|回滚|返工|\b(?:resend|rework|rollback|reopen|redo)\b",
    re.I,
)
_CONDITION_START = re.compile(
    r"^(?:如果|假如|只要|\b(?:if|once)\b)", re.I,
)
_REWORK_REQUEST = re.compile(
    r"(?:再)?(?:(?:请(?:你|您)?|需要)\s*)?重(?:新)?"
    r"(?:发送|发|提交|部署|测试|验收|发布|做|来|试)"
    r"|(?:then\s+)?(?:please\s+)?(?:resend|redo|retry|retest|redeploy)",
    re.I,
)
_COMPOUND_GOAL = re.compile(
    r"并(?:且|在|经)?|且|之后|后再|直到|还需|以及|、|\band\b|\buntil\b",
    re.I,
)
_ARTIFACT = re.compile(
    r"[a-z0-9\u3400-\u9fff][a-z0-9\u3400-\u9fff_.-]{0,79}\."
    r"(?:pdf|docx?|xlsx?|pptx?|csv|zip|json|txt|png|jpe?g)(?![a-z0-9])",
    re.I,
)
_INSTANCE = re.compile(
    r"(?<!\d)\d{4}[-/]\d{1,2}(?:[-/]\d{1,2})?(?!\d)|"
    r"(?:上|本|这|下)(?:周|个月|月)|"
    r"(?:\bv(?:er(?:sion)?[ -]?)?|版本)\d+(?:\.\d+)*",
    re.I,
)
_RECIPIENT = re.compile(
    r"(?:发(?:送)?|交付|转发|寄送)[^。!?;,]{0,24}?给\s*"
    r"([a-z0-9\u3400-\u9fff_-]{2,20})(?=[\s。!?,;]|$)"
    r"|\b(?:sent|send|deliver(?:ed)?)\b[^.!?;,]{0,40}?\bto\s+"
    r"([a-z][a-z0-9_-]{1,24})(?=[\s.!?,;]|$)",
    re.I,
)
_ACTIONS = tuple(
    re.compile(p, re.I)
    for p in (
        rf"{_SEND}|重发|发(?=文档|邮件|报告|合同)|"
        r"\b(?:send|sent|email(?:ed)?)\b",
        r"提交|上报|提审|\bsubmit(?:ted)?\b",
        r"部署|\bdeploy(?:ed|ment)?\b",
        r"测试|用例|\btest(?:ed|ing|s)?\b",
        r"验收|确认|\b(?:accept(?:ed|ance)?|verif(?:y|ied)|confirm(?:ed)?)\b",
        r"发布|上线|\breleas(?:e|ed)\b",
        r"修复|解决|重启|\b(?:fix(?:ed)?|resolv(?:e|ed)|restored|restarted)\b",
        r"付[款钱]|付完(?:账单|账款|款项)|到账|支付|"
        r"\b(?:pay|paid|payment)\b",
        r"交付|\bdeliver(?:ed|y)?\b",
        r"跟进|催办|提醒|\b(?:remind|follow.up|chase)\b",
        r"发起|启动申请|启动审批|\b(?:launch(?:ed)?|initiated?)\b",
        r"审批通过|批准|\bapprove(?:d)?\b",
        r"开发票|开票|发票.{0,5}开[好出了]?|\bissu(?:e|ed)\b",
        r"送达|(?:客户|对方)(?:已)?收到|\breceiv(?:e|ed)\b",
        # Append new kinds: step evidence persists these integer indexes.
        r"上传|\bupload(?:ed)?\b",
    )
)
_OBJECTS = tuple(
    re.compile(p, re.I)
    for p in (
        r"合同|\bcontract\b",
        r"发票|\binvoice\b",
        r"报告|\breport\b",
        r"报价|\b(?:quot(?:e|ation)|pricing)\b",
        r"邮件|\be-?mail\b",
        r"材料|文档|\b(?:documents?|materials?)\b",
        r"图标|\b(?:icon|logo)\b",
        r"订单库|\border database\b",
    )
)


def normalized(text):
    return " ".join(unicodedata.normalize("NFKC", text).split())


def artifacts_from_text(text):
    return {match.casefold() for match in _ARTIFACT.findall(normalized(text))}


def has_conflicting_scope(first, second):
    for extract in (
        entities_from_text, artifacts_from_text, _instances, _recipients,
    ):
        a, b = extract(first), extract(second)
        if a and b and a.isdisjoint(b):
            return True
    return False


def _instances(text):
    return {item.casefold() for item in _INSTANCE.findall(text)}


def _recipients(text):
    return {
        (chinese or english).removesuffix("了").casefold()
        for chinese, english in _RECIPIENT.findall(normalized(text))
    }


def _matches(patterns, text):
    return {
        index
        for index, pattern in enumerate(patterns)
        if pattern.search(
            text,
        )
    }


def scope_matches(source, action, *, exact=False, kind="complete"):
    """Reject conflicting instances and actions even on an exact reply."""
    if has_conflicting_scope(source, action):
        return False
    left, right = _matches(_OBJECTS, source), _matches(_OBJECTS, action)
    if left and right and left.isdisjoint(right):
        return False
    verbs = required_action_kinds(source)
    assigned = required_action_kinds(action)
    if (
        assigned
        and verbs
        and verbs.isdisjoint(assigned)
    ):
        return False
    return bool(
        exact
        or left & right
        or artifacts_from_text(source) & artifacts_from_text(action)
        or entities_from_text(source) & entities_from_text(action)
        or (verbs & assigned and not (left or right))
    )


def required_action_kinds(text):
    text = normalized(text)
    # A step that starts a named workflow does not execute that workflow.
    if re.search(r"发起(?:申请|审批|测试|验证)|启动(?:申请|审批)", text):
        head, _, _ = re.split(r"(发起|启动)", text, maxsplit=1)
        if not _COMPOUND_GOAL.search(text) and not _matches(_ACTIONS, head):
            return frozenset(_matches(_ACTIONS, "发起"))
    return frozenset(_matches(_ACTIONS, text))


def _partial(clause, action):
    if _PARTIAL.search(clause) or any(
        float(p) != 100 for p in _PROGRESS_PERCENT.findall(clause)
    ):
        return True
    phase = _PHASE.search(clause)
    return bool(phase and not any(
        p.casefold() == phase[0].casefold() for p in _PHASE.findall(action)
    ))


def _asserts(clause, kind, action=""):
    if not _STATEMENTS[kind].search(clause) or _HYPOTHETICAL.search(clause):
        return False
    if kind == "complete":
        return not _UNCERTAIN.search(clause) and not _partial(clause, action)
    if kind == "reopen":
        # Failure negation ("没有生效") is positive rework evidence; only
        # negation of the rework/failure assertion itself disqualifies it.
        return not _WITHDRAWN.search(clause) and not re.search(
            r"未(?:出现|复现)|没有(?:出现|复现|发错)|"
            r"\b(?:not|never)\s+(?:failed|recurred|regressed)\b",
            clause, re.I,
        )
    if kind == "cancel":
        return not _UNCERTAIN.search(clause) and not _REWORK_ONLY.search(
            clause,
        ) and not re.search(r"未取消|不取消|不(?:能|会)取消", clause)
    return not _UNCERTAIN.search(clause)


def _same_work(claim, later, action=""):
    comparison = action or claim
    if has_conflicting_scope(claim, later) or has_conflicting_scope(
        comparison, later,
    ):
        return False
    objects = _matches(_OBJECTS, later)
    original_objects = _matches(_OBJECTS, comparison) or _matches(
        _OBJECTS, claim,
    )
    if objects and original_objects and objects.isdisjoint(original_objects):
        return False
    steps = required_action_kinds(later)
    original_steps = required_action_kinds(comparison)
    if steps and original_steps and steps.isdisjoint(original_steps):
        return False
    return not (
        objects and not original_objects and not (steps & original_steps)
    )


def _clauses(text):
    for sentence in _SENTENCE.findall(normalized(text)):
        parts = [clause.strip() for clause in _CLAUSE.split(sentence)]
        # A separated condition or reported speech still governs its clause.
        uncertain = False
        for clause in parts:
            if not clause:
                continue
            yield sentence, clause, uncertain or "?" in clause
            uncertain |= bool(re.search(
                r"如果|假如|只要|据说|说过|\b(?:if|once|said|says)\b",
                clause, re.I,
            ))


def conditional_rework_only(texts):
    """A hypothetical reply is not, by itself, a new work item."""
    clauses = [item for text in texts for item in _clauses(text)]
    return bool(clauses) and all(
        uncertain or _CONDITION_START.match(clause)
        for _, clause, uncertain in clauses
    ) and any(
        _CONDITION_START.match(clause) and (
            _STATEMENTS["reopen"].search(clause)
            or re.search(r"版本.{0,4}(?:错|不对)|\bwrong version\b", clause, re.I)
        )
        for _, clause, _ in clauses
    ) and any(_REWORK_REQUEST.search(clause) for _, clause, _ in clauses)


def completed_action_kinds(text, *, action=""):
    return frozenset(
        step
        for clause in evidence_clauses([text], "complete", action=action)
        for step in required_action_kinds(clause)
    )


def unfinished_goal(original, clause, completed_actions):
    """Only actual assertions or trusted independent steps prove coverage."""
    required = required_action_kinds(original)
    if len(required) < 2 or not _COMPOUND_GOAL.search(original):
        return False
    covered = set(completed_action_kinds(clause, action=original))
    for action in completed_actions:
        steps = required_action_kinds(action)
        verified = completed_action_kinds(action, action=original)
        if len(steps) == 1 and not _partial(action, original):
            covered |= verified or steps
        else:
            covered |= verified
    return not required <= covered


def evidence_clauses(texts, kind, quote="", *, action=""):
    """Return assertions in original context, in message order."""
    if kind not in _STATEMENTS or not isinstance(quote, str):
        return ()
    quote = normalized(quote)
    action = normalized(action)
    matches = []
    for text in texts:
        clauses = list(_clauses(text))
        for index, (sentence, clause, uncertain) in enumerate(clauses):
            if uncertain or not _asserts(clause, kind, action):
                continue
            if len(entities_from_text(clause)) > 1 or len(
                artifacts_from_text(clause),
            ) > 1:
                continue
            if quote and not (
                quote in clause or (quote in sentence and clause in quote)
            ):
                continue
            if action and not scope_matches(
                clause, action, exact=True, kind=kind,
            ):
                continue
            if kind == "complete" and any(
                not later_uncertain and (
                    _asserts(later, "reopen")
                    or _REMAINING.search(later)
                    or _partial(later, action)
                ) and _same_work(clause, later, action)
                for _, later, later_uncertain in clauses[index + 1:]
            ):
                continue
            matches.append(clause)
    return tuple(dict.fromkeys(matches))


def _related_assertions(first, second, kind):
    if kind == "complete":
        if has_conflicting_scope(first, second):
            return False
        left, right = _matches(_OBJECTS, first), _matches(_OBJECTS, second)
        if left and right and left.isdisjoint(right):
            return False
        left = required_action_kinds(first)
        right = required_action_kinds(second)
        return bool(left and right and left.isdisjoint(right))
    return (
        kind == "reopen"
        and bool(_REWORK_REQUEST.fullmatch(second.rstrip("。.! ")))
        and bool(entities_from_text(first) or _matches(_OBJECTS, first))
        and scope_matches(second, first, exact=True, kind=kind)
        and not _REWORK_REQUEST.search(first)
    )


def evidence_clause(texts, kind, quote="", *, action=""):
    """Find one assertion or two scoped steps in the same sentence."""
    texts = tuple(texts)
    matches = evidence_clauses(texts, kind, quote, action=action)
    if len(matches) == 2 and _related_assertions(*matches, kind):
        for text in texts:
            for sentence, clause, uncertain in _clauses(text):
                if (
                    not uncertain and clause == matches[0]
                    and tuple(part.strip() for part in _CLAUSE.split(sentence))
                    == matches
                ):
                    return sentence
    concrete = [
        clause for clause in matches
        if required_action_kinds(clause) or entities_from_text(clause)
    ]
    choices = concrete or matches
    return choices[0] if len(choices) == 1 else ""
