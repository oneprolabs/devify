"""
Email Save Service

Provides unified email saving functionality for both IMAP and Haraka email
processing.
"""

import hashlib
import logging
import os
import shutil
from collections import defaultdict
from typing import Dict, List, Optional

from billiard.exceptions import SoftTimeLimitExceeded
from django.conf import settings
from django.contrib.auth.models import User

from threadline.models import (
    EmailAlias,
    EmailAttachment,
    EmailMessage,
    EmailStatus,
)

logger = logging.getLogger(__name__)


class EmailSaveService:
    """
    Email save service

    Responsibilities:
    1. Email saving logic
    2. Attachment processing logic
    3. User assignment logic
    4. Error handling
    """

    def __init__(self):
        self._email_to_user_map = {}
        self._user_cache = {}
        self._mappings_loaded = False

    def save_email(
        self, user_id: int, email_data: Dict, mailbox=None, strict=False
    ) -> EmailMessage:
        """
        Save email to database

        Args:
            user_id: User ID
            email_data: Parsed email data
            mailbox: EmailMailbox that produced the message, when known.
                Messages are deduplicated per mailbox source so the same
                account can be shared to several spaces without duplicating
                storage or processing.

        Returns:
            EmailMessage instance or None if duplicate

        Note:
            Uses get_or_create to handle duplicate emails gracefully.
            If email already exists (same mailbox + message_id),
            returns None to skip processing.
        """
        try:
            create_data = {
                "user_id": user_id,
                "subject": email_data["subject"],
                "sender": email_data["sender"],
                "recipients": email_data["recipients"],
                "received_at": email_data["received_at"],
                "html_content": email_data.get("html_content", ""),
                "text_content": email_data.get("text_content", ""),
                "metadata": email_data.get("metadata", {}) or {},
                "raw_message_id": email_data.get("raw_message_id", ""),
                "in_reply_to": email_data.get("in_reply_to", ""),
                "references": email_data.get("references", []) or [],
                "status": EmailStatus.FETCHED.value,
            }
            if mailbox is not None:
                create_data["mailbox_id"] = mailbox.pk
                create_data["space_id"] = mailbox.space_id

            # Deduplicate on the source mailbox when one is known; keep the
            # legacy user/message key for the Haraka path and old callers.
            lookup = {"message_id": email_data["message_id"]}
            if mailbox is not None:
                lookup["mailbox_id"] = mailbox.pk
            else:
                lookup["user_id"] = user_id

            email_msg, created = EmailMessage.objects.get_or_create(
                defaults=create_data,
                **lookup,
            )

            if not created:
                logger.info(
                    "Email already exists: %s, skipping",
                    email_data["message_id"],
                )
                return None

            logger.info(
                f"Saved new email: {email_msg.id} "
                f"(message_id: {email_data['message_id']})"
            )

            attachments = email_data.get("attachments", [])
            if attachments:
                if strict:
                    self.process_attachments(
                        user_id, email_msg, attachments, strict=True
                    )
                else:
                    self.process_attachments(user_id, email_msg, attachments)

            return email_msg

        except SoftTimeLimitExceeded:
            raise
        except Exception as exc:
            if not strict:
                logger.debug(f"Failed to save email to database: {exc}")
            raise

    def process_attachments(
        self,
        user_id: int,
        email_msg: EmailMessage,
        attachments: List[Dict],
        strict=False,
        attachment_dir_name=None,
        *,
        reuse_analysis: bool = True,
    ) -> List[EmailAttachment]:
        """
        Process email attachments from parsed metadata

        Args:
            user_id: User ID
            email_msg: EmailMessage instance
            attachments: List of attachment metadata from parser

        Returns:
            List[EmailAttachment]: Created attachment records
        """
        try:
            logger.info(
                f"Processing {len(attachments)} attachments for "
                f"email {email_msg.id}"
            )

            # Create email-specific attachment directory using message_id
            # message_id format is "email_XXXXXXXX" which is filesystem-safe
            attachment_dir_name = attachment_dir_name or email_msg.message_id
            user_attachment_dir = os.path.join(
                settings.EMAIL_ATTACHMENT_DIR, attachment_dir_name
            )
            os.makedirs(user_attachment_dir, exist_ok=True)

            created_attachments: List[EmailAttachment] = []

            for attachment_data in attachments:
                try:
                    # Extract attachment information from parser metadata
                    filename = attachment_data.get("filename", "unknown")
                    content_type = attachment_data.get(
                        "content_type", "application/octet-stream"
                    )
                    file_size = attachment_data.get("file_size", 0)
                    source_file_path = attachment_data.get("file_path", "")
                    # Get safe filename for attachment.
                    # Fallback to original filename if safe_filename is not
                    # present.
                    safe_filename = attachment_data.get(
                        "safe_filename", filename
                    )
                    content_md5 = attachment_data.get("content_md5", "")

                    # Skip processing if source file path is missing or file
                    # does not exist
                    if not source_file_path or not os.path.exists(
                        source_file_path
                    ):
                        if strict:
                            raise ValueError("Email attachment file missing")
                        logger.warning(
                            f"Skipping attachment {filename}: "
                            f"file not found at {source_file_path}"
                        )
                        continue

                    dest_file_path = os.path.join(
                        user_attachment_dir, safe_filename
                    )

                    if not content_md5:
                        content_md5 = self._compute_file_md5(source_file_path)

                    cached_attachment = self._find_cached_attachment(
                        user_id=user_id,
                        content_md5=content_md5,
                    )
                    cached_content = self._extract_cached_content(
                        cached_attachment if reuse_analysis else None
                    )
                    self._materialize_attachment_file(
                        source_file_path=source_file_path,
                        dest_file_path=dest_file_path,
                        cached_attachment=cached_attachment,
                    )

                    # Determine if it's an image
                    is_image = content_type.startswith("image/")

                    # Create EmailAttachment record
                    attachment = EmailAttachment.objects.create(
                        user_id=user_id,
                        email_message=email_msg,
                        filename=filename,
                        safe_filename=safe_filename,
                        content_type=content_type,
                        file_size=file_size,
                        file_path=dest_file_path,
                        content_md5=content_md5,
                        ocr_content=cached_content.get("ocr_content"),
                        llm_content=cached_content.get("llm_content"),
                        is_image=is_image,
                    )
                    created_attachments.append(attachment)

                    logger.info(
                        "Attachment %s processed successfully, size=%s bytes",
                        attachment.pk,
                        file_size,
                    )

                except SoftTimeLimitExceeded:
                    raise
                except Exception as exc:
                    if strict:
                        raise
                    logger.error(
                        f"Failed to process attachment {filename}: {exc}"
                    )
                    continue

            logger.info(
                f"Successfully processed {len(attachments)} attachments"
            )
            return created_attachments

        except SoftTimeLimitExceeded:
            raise
        except Exception as exc:
            if not strict:
                logger.error(f"Failed to process attachments: {exc}")
            raise

    def _compute_file_md5(self, file_path: str) -> str:
        """
        Compute the MD5 hash for a file on disk.
        """
        digest = hashlib.md5()
        with open(file_path, "rb") as file_handle:
            for chunk in iter(lambda: file_handle.read(8192), b""):
                digest.update(chunk)
        return digest.hexdigest()

    def _find_cached_attachment(
        self,
        user_id: int,
        content_md5: str,
    ) -> Optional[EmailAttachment]:
        """
        Find a previously processed attachment with the same content hash.
        """
        if not content_md5:
            return None

        legacy_attachments = EmailAttachment.objects.filter(
            user_id=user_id,
            content_md5=content_md5,
            email_message__wechat_share_receipt__isnull=True,
        )
        cached_attachment = (
            legacy_attachments.filter(llm_content__isnull=False)
            .exclude(llm_content="")
            .order_by("-updated_at", "-id")
            .first()
        )
        if cached_attachment:
            return cached_attachment

        return (
            legacy_attachments.filter(ocr_content__isnull=False)
            .exclude(ocr_content="")
            .order_by("-updated_at", "-id")
            .first()
        )

    def _extract_cached_content(
        self,
        cached_attachment: Optional[EmailAttachment],
    ) -> Dict[str, Optional[str]]:
        """
        Extract reusable OCR/LLM content from a cached attachment.
        """
        if not cached_attachment:
            return {
                "ocr_content": None,
                "llm_content": None,
            }

        return {
            "ocr_content": cached_attachment.ocr_content or None,
            "llm_content": cached_attachment.llm_content or None,
        }

    def _materialize_attachment_file(
        self,
        source_file_path: str,
        dest_file_path: str,
        cached_attachment: Optional[EmailAttachment],
    ) -> None:
        """
        Persist the attachment file, reusing an existing inode when possible.
        """
        if os.path.lexists(dest_file_path):
            os.remove(dest_file_path)

        if cached_attachment and cached_attachment.file_path:
            cached_file_path = cached_attachment.file_path
            if os.path.exists(cached_file_path):
                try:
                    os.link(cached_file_path, dest_file_path)
                    return
                except OSError as exc:
                    logger.debug(
                        "Hardlink reuse failed for %s -> %s: %s",
                        cached_file_path,
                        dest_file_path,
                        exc,
                    )

        shutil.copy2(source_file_path, dest_file_path)

    def load_user_mappings(self):
        """
        Load alias-to-user mappings into memory for batch processing.

        Called once at the start of a batch so inbound mail can be routed
        without a query per message.
        """
        if self._mappings_loaded:
            return

        logger.info("Loading alias mappings for batch processing...")

        # The virtual address is always live: it is a channel that runs
        # alongside any mailboxes a user connects, not an alternative to
        # them. Anyone holding an active alias can receive on it.
        auto_assign_user_ids = set(
            EmailAlias.objects.filter(is_active=True).values_list(
                "user_id", flat=True
            )
        )

        if not auto_assign_user_ids:
            logger.info("No users with an active alias found")
            self._mappings_loaded = True
            return

        users = User.objects.filter(
            id__in=auto_assign_user_ids, is_active=True
        ).values("id", "email", "username")

        default_domain = settings.AUTO_ASSIGN_EMAIL_DOMAIN
        aliases = EmailAlias.objects.filter(
            user_id__in=auto_assign_user_ids, is_active=True
        ).values("alias", "user_id")

        # Group aliases by user_id (supports multiple aliases per user,
        # but typically one user has one alias)
        alias_map = defaultdict(list)
        for alias in aliases:
            alias_map[alias["user_id"]].append(alias["alias"])

        logger.info(
            f"Found {len(aliases)} active aliases for "
            f"{len(auto_assign_user_ids)} users"
        )

        for user in users:
            user_id = user["id"]

            # Cache user data
            user_aliases = alias_map.get(user_id, [])
            # Use first alias as primary email, or fallback to username
            primary_email = (
                f"{user_aliases[0]}@{default_domain}"
                if user_aliases
                else f"{user['username']}@{default_domain}"
            )

            self._user_cache[user_id] = {
                "id": user_id,
                "email": primary_email,
                "username": user["username"],
            }

            # Map all aliases to user (typically just one alias)
            for alias in user_aliases:
                email_address = f"{alias}@{default_domain}"
                # Check for duplicate mapping (should not happen due to
                # unique constraint, but log warning if it does)
                if email_address in self._email_to_user_map:
                    existing_user_id = self._email_to_user_map[email_address]
                    logger.warning(
                        f"Duplicate email mapping detected: "
                        f"{email_address} is already mapped to user "
                        f"{existing_user_id}, attempting to map to user "
                        f"{user_id}. This should not happen due to unique "
                        f"constraint on EmailAlias.alias."
                    )
                self._email_to_user_map[email_address] = user_id
                logger.info(
                    f"Mapped alias {email_address} to user "
                    f"{user['username']} (id: {user_id})"
                )

            # Also map default username@domain email to user
            default_email = f"{user['username']}@{default_domain}"
            if default_email not in self._email_to_user_map:
                self._email_to_user_map[default_email] = user_id
                logger.debug(
                    f"Mapped default email {default_email} to user "
                    f"{user['username']}"
                )

        logger.info(
            f"Loaded {len(self._email_to_user_map)} email mappings for "
            f"{len(users)} users"
        )
        self._mappings_loaded = True

    def find_user_by_recipient(self, email_data: Dict) -> Optional[User]:
        """
        Find user based on email recipient addresses (optimized batch version)

        Args:
            email_data: Parsed email data

        Returns:
            User instance or None if no user found
        """
        try:
            recipients = email_data.get("recipients", [])
            if not recipients:
                logger.warning("No recipients found in email")
                return None

            for recipient in recipients:
                user_id = self._email_to_user_map.get(recipient)
                if user_id:
                    user_data = self._user_cache[user_id]
                    logger.debug(f"Found user: {user_data['username']}")
                    user = User(
                        id=user_data["id"],
                        email=user_data["email"],
                        username=user_data["username"],
                    )
                    return user

            logger.warning(f"No user found for recipients: {recipients}")
            return None

        except Exception as exc:
            logger.error(f"Failed to find user by recipient: {exc}")
            return None
