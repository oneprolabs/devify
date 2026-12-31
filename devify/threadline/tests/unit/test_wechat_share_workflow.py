"""Keep WeChat share source evidence separate from legacy email handling."""

from unittest.mock import patch

import pytest

from threadline.agents.nodes.image_intent_node import ImageIntentNode
from threadline.agents.nodes.llm_email_node import LLMEmailNode
from threadline.agents.nodes.summary_node import SummaryNode

pytestmark = [pytest.mark.unit]


def test_share_image_evidence_reaches_existing_summary_model():
    state = {
        "source": "wechat_share",
        "text_content": "请检查附件 [图片]\n\n第二条",
        "attachments": [
            {
                "is_image": True,
                "filename": "wrong.jpg",
                "safe_filename": "unrelated.png",
                "llm_content": "CASE-210-UNIQUE",
            }
        ],
        "prompt_config": {
            "email_content_prompt": "Organize content",
            "summary_prompt": "Summarize",
        },
    }

    def fake_llm(**kwargs):
        content = kwargs["content"]
        assert "CASE-210-UNIQUE" in content
        assert state["text_content"] in content
        assert "whole share" in content
        return content, {}

    with patch(
        "threadline.agents.nodes.llm_email_node.LLMTracker.call_and_track",
        side_effect=fake_llm,
    ):
        processed = LLMEmailNode().execute_processing(state)
    assert "CASE-210-UNIQUE" in processed["llm_content"]
    assert "CASE-210-UNIQUE" in SummaryNode()._build_prompt_context(processed)
    assert state["text_content"] == processed["text_content"]


def test_share_time_and_sender_not_inferred_from_receipt():
    state = {
        "source": "wechat_share",
        "sender": "wechat-share@import.invalid",
        "recipients": "wechat-share@import.invalid",
        "received_at": "2026-12-30T12:00:00Z",
        "text_content": "原消息",
    }
    image_prompt = ImageIntentNode()._build_conversation_context(state)
    assert state["sender"] not in image_prompt
    assert state["received_at"] not in image_prompt
    summary_prompt = SummaryNode()._build_prompt_context(state)
    assert state["received_at"] not in summary_prompt
    todos = SummaryNode()._process_todos(
        [
            {"content": "No deadline"},
            {"content": "Unknown year", "deadline": "December 30"},
            {"content": "Exact", "deadline": "2027-01-02"},
        ],
        state["received_at"],
        source="wechat_share",
    )
    assert todos[0]["deadline_processed"] is None
    assert todos[1]["deadline_processed"] is None
    assert todos[2]["deadline_processed"].startswith("2027-01-02")
    # Original email defaults are unchanged.
    legacy = SummaryNode()._process_todos(
        [{"content": "No deadline"}], state["received_at"]
    )
    assert legacy[0]["deadline_processed"].startswith("2026-12-30")


def test_legacy_emails_only_insert_verified_placeholder_matches():
    node = LLMEmailNode()
    attachment = [
        {
            "is_image": True,
            "safe_filename": "known.png",
            "llm_content": "CASE-210-UNIQUE",
        }
    ]
    assert (
        node._replace_image_placeholders_with_ocr(
            "No placeholder [图片]", attachment
        )
        == "No placeholder [图片]"
    )
    assert "CASE-210-UNIQUE" in node._replace_image_placeholders_with_ocr(
        "Known image [IMAGE: known.png]", attachment
    )
