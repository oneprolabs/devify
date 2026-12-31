"""
LLM Email processing node for email content.

This node processes email text content using LLM to extract structured
information. It operates purely on State without database access.
"""

import logging
import re
import time

from core.tracking import LLMTracker
from threadline.agents.email_state import EmailState, add_node_error
from threadline.agents.nodes.base_node import BaseLangGraphNode

logger = logging.getLogger(__name__)


class LLMEmailNode(BaseLangGraphNode):
    progress_stage = "llm"

    """
    LLM Email processing node.

    This node processes email text content using LLM
    to extract and organize structured information.

    State Input Requirements:
    - text_content: Email text content to process
    - prompt_config: User's prompt configuration (from workflow_prepare)
    - attachments: List of attachment data with image understanding content

    Responsibilities:
    - Check for email text content in State
    - Read prompt configuration from State (no database access)
    - Replace image placeholders with multimodal LLM-processed content
    - Execute LLM processing on email content
    - Update State with llm_content
    - Skip if email already has LLM content (unless force mode)
    - Handle LLM errors gracefully
    """

    def __init__(self):
        super().__init__("llm_email_node")

    def can_enter_node(self, state: EmailState) -> bool:
        """
        Check if LLM Email node can enter.

        LLM Email node can enter if:
        - No errors in previous nodes (or force mode)
        - Has email text content to process

        Args:
            state (EmailState): Current email state

        Returns:
            bool: True if node can enter, False otherwise
        """
        if not super().can_enter_node(state):
            return False

        text_content = (state.get("text_content") or "").strip()
        if not text_content and not (
            state.get("source") == "wechat_share"
            and any(
                att.get("llm_content")
                for att in (state.get("attachments") or [])
                if att.get("is_image")
            )
        ):
            logger.warning(
                "No email text content available for LLM processing"
            )
            return False

        return True

    def execute_processing(self, state: EmailState) -> EmailState:
        """
        Execute LLM processing on email content.

        Reads email content from State, replaces image placeholders with
        attachment content, performs LLM processing, and updates State
        with LLM results.

        Args:
            state (EmailState): Current email state

        Returns:
            EmailState: Updated state with LLM results
        """
        force = state.get("force", False)
        text_content = state.get("text_content", "")
        llm_content = state.get("llm_content", "")

        if not force and llm_content:
            logger.info(
                "Email already has LLM content, skipping in normal mode"
            )
            return state

        if state.get("source") == "wechat_share":
            # WeChat's text does not identify the sender/time of each message
            # or reliably associate images with a particular line.
            content_with_attachment_content = self._wechat_share_content(state)
        else:
            content_with_attachment_content = (
                self._replace_image_placeholders_with_ocr(
                    text_content, state.get("attachments", [])
                )
            )

        prompt_config = state.get("prompt_config")
        if not prompt_config:
            error_message = "No prompt_config found in State"
            logger.error(error_message)
            return add_node_error(state, self.node_name, error_message)
        text_llm_config_uuid = state.get("text_llm_config_uuid")

        email_content_prompt = prompt_config.get("email_content_prompt")
        if not email_content_prompt:
            error_message = "Missing email_content_prompt in prompt_config"
            logger.error(error_message)
            return add_node_error(state, self.node_name, error_message)

        started_at = None
        try:
            attachment_count = len(state.get("attachments", []) or [])
            prompt_size = len(email_content_prompt or "")
            content_size = len(content_with_attachment_content or "")
            logger.info(
                "Processing email content with LLM "
                f"attachments={attachment_count} "
                f"prompt_chars={prompt_size} "
                f"content_chars={content_size} "
                f"text_llm_config_uuid={text_llm_config_uuid}"
            )
            self._record_progress_step(
                self.workflow_stage,
                "LLM_PREPARE",
                "Preparing email content for LLM processing",
                state=state,
                ratio=0.1,
                attachment_count=attachment_count,
            )

            logger.debug("LLM input prepared (content omitted)")
            started_at = time.monotonic()
            self._record_progress_step(
                self.workflow_stage,
                "LLM_CALL_START",
                "Calling LLM to process email content",
                state=state,
                ratio=0.25,
                attachment_count=attachment_count,
            )
            llm_result, usage = LLMTracker.call_and_track(
                prompt=email_content_prompt,
                content=content_with_attachment_content,
                json_mode=False,
                state=state,
                node_name=self.node_name,
                model_uuid=text_llm_config_uuid,
            )
            elapsed = time.monotonic() - started_at
            logger.debug("LLM response received (content omitted)")
            usage_model = (
                usage.get("model") if isinstance(usage, dict) else "unknown"
            )
            total_tokens = (
                usage.get("total_tokens")
                if isinstance(usage, dict)
                else "unknown"
            )
            logger.info(
                "LLM email processing call completed "
                f"elapsed_sec={elapsed:.2f} "
                f"usage_model={usage_model} "
                f"total_tokens={total_tokens}"
            )
            self._record_progress_step(
                self.workflow_stage,
                "LLM_CALL_COMPLETE",
                "LLM email content processed",
                state=state,
                ratio=1.0,
                elapsed_sec=round(elapsed, 2),
                usage_model=usage_model,
                total_tokens=total_tokens,
            )
            llm_content = llm_result.strip() if llm_result else ""

            if llm_content:
                logger.info("LLM email processing successful")
                return {**state, "llm_content": llm_content}
            else:
                logger.warning(
                    "LLM email processing completed - no content generated"
                )
                return {**state, "llm_content": ""}

        except Exception as e:
            elapsed = None
            try:
                elapsed = time.monotonic() - started_at
            except Exception:
                pass
            if elapsed is not None:
                logger.error(
                    "LLM email processing failed after " f"{elapsed:.2f}s: {e}"
                )
            else:
                logger.error(f"LLM email processing failed: {e}")
            logger.exception(e)
            self._record_progress_step(
                self.workflow_stage,
                "LLM_CALL_ERROR",
                f"LLM email processing failed: {str(e)}",
                state=state,
                ratio=0.0,
                level="ERROR",
                error=str(e),
            )
            error_message = f"LLM email processing failed: {str(e)}"
            updated_state = add_node_error(
                state, self.node_name, error_message
            )
            updated_state["llm_content"] = ""
            return updated_state

    def _wechat_share_content(self, state: EmailState) -> str:
        """Attach analyzed images to the entire share, not guessed messages."""
        sections = [
            "Source: user-confirmed WeChat share. Per-message authors and "
            "original send times may be absent. Do not invent them or "
            "attribute any message to the importer. Images are associated "
            "with the entire share, not a specific line.",
            "Original chat text:\n" + (state.get("text_content") or ""),
        ]
        for index, item in enumerate(state.get("attachments") or [], 1):
            if not item.get("is_image"):
                continue
            evidence = item.get("llm_content") or item.get("ocr_content")
            if evidence:
                # Use a generated reference rather than guessing by filename.
                sections.append(
                    f"Image evidence {index} (whole share):\n{evidence}"
                )
        return "\n\n".join(sections)

    def _replace_image_placeholders_with_ocr(
        self, content: str, attachments: list
    ) -> str:
        """
        Replace [IMAGE: filename] placeholders with actual attachment content.

        This method finds all image placeholders in the content and replaces
        them with the corresponding LLM-processed attachment content.

        Args:
            content: Email content with image placeholders
            attachments: List of attachment states

        Returns:
            str: Content with image placeholders replaced by OCR content
        """
        image_placeholder_pattern = r"\[IMAGE:\s*([^\]]+)\]"
        placeholders = re.findall(image_placeholder_pattern, content)

        if not placeholders:
            logger.debug("No image placeholders found in email content")
            return content

        logger.info(
            f"Found {len(placeholders)} image placeholders: {placeholders}"
        )

        attachment_content_map = {}
        for att in attachments:
            # Only process image attachments
            if not att.get("is_image"):
                continue

            filename = att.get("filename")
            logger.debug(f"Processing image attachment: {filename}")

            # Get llm_content and check if it exists
            llm_content_raw = att.get("llm_content")
            if llm_content_raw:
                llm_content = llm_content_raw.strip()
            else:
                logger.debug(f"No LLM content for {filename}, skipping")
                continue

            safe_filename = att.get("safe_filename") or filename
            if safe_filename:
                attachment_content_map[safe_filename] = llm_content
                logger.debug(
                    f"Mapped {safe_filename} to attachment content "
                    f"({len(llm_content)} chars)"
                )

        logger.info(
            "Created attachment content map with "
            f"{len(attachment_content_map)} entries"
        )

        # Add attachment content as context without removing placeholders
        # This allows LLM to understand image content while
        # preserving placeholders for later processing
        replaced_count = 0
        for filename in placeholders:
            filename_stripped = filename.strip()
            if filename_stripped in attachment_content_map:
                placeholder = f"[IMAGE: {filename}]"
                attachment_content = attachment_content_map[filename_stripped]

                # Add attachment content after the placeholder with clear
                # delimiters. This keeps the placeholder for Jira processing.
                content = content.replace(
                    placeholder,
                    f"{placeholder}\n"
                    f"--- Attachment Content for {filename_stripped} ---\n"
                    f"{attachment_content}\n"
                    f"--- End of Attachment Content ---\n",
                )
                replaced_count += 1
                logger.debug(
                    f"Added attachment content for {filename_stripped}"
                )
            else:
                logger.warning(
                    f"No attachment content found for image placeholder: "
                    f"{filename_stripped}"
                )

        logger.info(
            f"Replaced {replaced_count}/{len(placeholders)} image placeholders"
        )

        return content
