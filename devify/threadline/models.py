import hashlib
import logging
import uuid as uuid_lib

from django.conf import settings
from django.contrib.auth.models import User
from django.core.exceptions import ValidationError
from django.db import models
from django.db.models import F, Q
from django.utils import timezone
from django.utils.translation import gettext_lazy as _

from billing.fields import EncryptedTextField
from threadline.state_machine import (
    EMAIL_STATE_MACHINE,
    EmailStatus,
    can_transition_to,
    get_initial_email_status,
    get_next_states,
)

logger = logging.getLogger(__name__)


def _ensure_personal_space_id(user_id):
    """Return the user's personal space, creating it for legacy callers."""
    from spaces.models import Space
    from spaces.services import SpaceBootstrapService

    space = Space.objects.filter(personal_owner_id=user_id).first()
    if space:
        return space.pk
    return SpaceBootstrapService.ensure_personal_space(
        User.objects.get(pk=user_id)
    ).pk


def _assign_personal_space(instance):
    if not instance._state.adding or instance.space_id is not None:
        return
    if instance.user_id:
        instance.space_id = _ensure_personal_space_id(instance.user_id)


def compute_mailbox_source_key(
    imap_host, imap_port, username, folder="INBOX", use_ssl=True
):
    """Stable identity of one IMAP source across users and spaces.

    The same account must only be configured once; spaces share the single
    row through ``EmailMailboxShare`` instead of creating another mailbox.
    """
    raw = "|".join(
        (
            str(imap_host or "").strip().lower(),
            str(int(imap_port or 993)),
            str(username or "").strip(),
            str(folder or "INBOX").strip() or "INBOX",
            "1" if use_ssl else "0",
        )
    )
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


class Settings(models.Model):
    """
    User settings using key-value design with JSON values
    """

    user = models.ForeignKey(
        User,
        on_delete=models.CASCADE,
        verbose_name=_("User"),
        related_name="settings",
    )
    key = models.CharField(
        max_length=100,
        verbose_name=_("Setting Key"),
        help_text=_("Configuration key name"),
    )
    value = models.JSONField(
        verbose_name=_("Setting Value"),
        help_text=_("Configuration value (JSON format)"),
    )
    description = models.CharField(
        max_length=255,
        blank=True,
        verbose_name=_("Description"),
        help_text=_("Description of this setting"),
    )
    is_active = models.BooleanField(
        default=True,
        verbose_name=_("Active"),
        help_text=_("Whether this setting is active"),
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = _("Setting")
        verbose_name_plural = _("Settings")
        ordering = ["user", "key"]
        unique_together = ["user", "key"]
        indexes = [
            models.Index(fields=["user", "key"]),
            models.Index(fields=["is_active"]),
        ]

    def __str__(self):
        value_str = str(self.value)[:50]
        return f"{self.user.username} - {self.key}: {value_str}"

    @classmethod
    def get_user_config(
        cls, user, config_key: str, required_fields: list = None
    ):
        """
        Get user's configuration by key and validate required fields.

        This method provides a centralized way to access
        user configurations across tasks, views, and
        management commands.

        Args:
            user: User instance
            config_key: Configuration key
                (e.g., 'prompt_config', 'email_config')
            required_fields: List of required field keys to validate

        Returns:
            dict: Configuration value

        Raises:
            ValueError: If configuration is missing or incomplete
        """
        try:
            setting = cls.objects.get(
                user=user, key=config_key, is_active=True
            )
            config_value = setting.value

            # Validate required fields if specified
            if required_fields:
                missing_fields = [
                    field
                    for field in required_fields
                    if not config_value.get(field)
                ]
                if missing_fields:
                    raise ValueError(
                        f"Missing fields in {config_key}: "
                        f"{', '.join(missing_fields)}"
                    )

            return config_value

        except cls.DoesNotExist:
            error_msg = (
                f"User {user.username} has no active " f"{config_key} setting"
            )
            raise ValueError(error_msg)

    @classmethod
    def get_user_prompt_config(
        cls, user, required_prompts: list = None
    ) -> dict:
        """
        Get user's prompt configuration and validate required prompts.

        This is a convenience method for the commonly used
        prompt_config.

        Args:
            user: User instance
            required_prompts: List of required prompt keys to validate

        Returns:
            dict: Prompt configuration
        """
        return cls.get_user_config(user, "prompt_config", required_prompts)


class ThreadlineWorkflowConfig(models.Model):
    """
    Admin-managed runtime binding for the Threadline workflow.

    The workflow key is fixed to ``threadline``. The row stores the default
    LLM config and notification channel bindings used by the workflow, while
    legacy per-user settings remain available as a fallback.
    """

    workflow_key = models.CharField(
        max_length=64,
        unique=True,
        default="threadline",
        verbose_name=_("Workflow Key"),
        help_text=_("Workflow identifier for runtime bindings"),
    )
    llm_config_uuid = models.UUIDField(
        null=True,
        blank=True,
        verbose_name=_("LLM Config UUID"),
        help_text=_("Bound agentcore-metering LLM config UUID"),
    )
    image_llm_config_uuid = models.UUIDField(
        null=True,
        blank=True,
        verbose_name=_("Image LLM Config UUID"),
        help_text=_("Bound multimodal model UUID for image understanding"),
    )
    text_llm_config_uuid = models.UUIDField(
        null=True,
        blank=True,
        verbose_name=_("Text LLM Config UUID"),
        help_text=_("Bound text model UUID for content processing"),
    )
    notification_channel_uuid = models.UUIDField(
        null=True,
        blank=True,
        verbose_name=_("Notification Channel UUID"),
        help_text=_("Bound agentcore-notifier channel UUID"),
    )
    task_config = models.JSONField(
        default=dict,
        blank=True,
        verbose_name=_("Task Config"),
        help_text=_("Threadline-specific runtime configuration payload"),
    )
    is_active = models.BooleanField(
        default=True,
        verbose_name=_("Active"),
        help_text=_("Whether this workflow binding is active"),
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = _("Threadline Workflow Config")
        verbose_name_plural = _("Threadline Workflow Configs")
        ordering = ["workflow_key"]

    def __str__(self):
        return f"{self.workflow_key} runtime config"


class EmailTask(models.Model):
    """
    Task execution records for various background tasks
    """

    class TaskStatus(models.TextChoices):
        RUNNING = "running", _("Running")
        COMPLETED = "completed", _("Completed")
        FAILED = "failed", _("Failed")
        CANCELLED = "cancelled", _("Cancelled")

    class TaskType(models.TextChoices):
        IMAP_FETCH = "IMAP_EMAIL_FETCH", _("IMAP Email Fetch")
        HARAKA_FETCH = "HARAKA_EMAIL_FETCH", _("Haraka Email Fetch")
        EMAIL_WORKFLOW = "EMAIL_WORKFLOW", _("Email Workflow")
        HARAKA_CLEANUP = "HARAKA_CLEANUP", _("Haraka Cleanup")
        TASK_CLEANUP = "TASK_CLEANUP", _("EmailTask Cleanup")
        STUCK_EMAIL_RESET = "STUCK_EMAIL_RESET", _("Stuck Email Reset")

    task_type = models.CharField(
        max_length=20,
        choices=TaskType.choices,
        verbose_name=_("Task Type"),
        help_text=_("Type of task being executed"),
    )
    task_id = models.CharField(
        max_length=255,
        blank=True,
        verbose_name=_("Celery Task ID"),
        help_text=_("Celery task ID for tracking"),
    )
    status = models.CharField(
        max_length=20,
        choices=TaskStatus.choices,
        default=TaskStatus.RUNNING,
        verbose_name=_("Task Status"),
    )
    started_at = models.DateTimeField(
        null=True, blank=True, verbose_name=_("Started At")
    )
    completed_at = models.DateTimeField(
        null=True, blank=True, verbose_name=_("Completed At")
    )
    error_message = models.TextField(
        blank=True, verbose_name=_("Error Message")
    )
    details = models.JSONField(
        default=list,
        verbose_name=_("Execution Details"),
        help_text=_("Detailed execution log and status information"),
    )

    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        verbose_name = _("Task")
        verbose_name_plural = _("Tasks")
        ordering = ["-created_at"]
        indexes = [
            models.Index(fields=["status"]),
            models.Index(fields=["task_type"]),
            models.Index(fields=["created_at"]),
            models.Index(fields=["status", "created_at"]),
        ]

    def __str__(self):
        return f"EmailTask({self.id}): {self.task_type}-{self.status}"


class EmailMessage(models.Model):
    """
    Email message details
    """

    class MergeReason(models.TextChoices):
        THREAD_RELATION = "thread_relation", _("Thread Relation")
        FORWARD_CHAIN = "forward_chain", _("Forward Chain")
        TEXT_SIMILARITY = "text_similarity", _("Text Similarity")
        MANUAL = "manual", _("Manual")

    uuid = models.UUIDField(
        unique=True,
        editable=False,
        db_index=True,
        default=uuid_lib.uuid4,
        verbose_name=_("UUID"),
        help_text=_("Unique identifier for external references"),
    )
    user = models.ForeignKey(
        User,
        on_delete=models.CASCADE,
        verbose_name=_("User"),
        related_name="email_messages",
    )
    space = models.ForeignKey(
        "spaces.Space",
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="email_messages",
    )
    mailbox = models.ForeignKey(
        "EmailMailbox",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="messages",
    )
    message_id = models.CharField(
        max_length=255,
        verbose_name=_("Message ID"),
        help_text=_("Unique email message ID"),
    )
    subject = models.CharField(max_length=500, verbose_name=_("Subject"))
    sender = models.CharField(
        max_length=500,
        verbose_name=_("Sender"),
        help_text=_("Sender email address (supports RFC 5322 format)"),
    )
    recipients = models.TextField(
        verbose_name=_("Recipients"),
        help_text=_("Comma-separated list of recipients"),
    )
    received_at = models.DateTimeField(verbose_name=_("Received At"))
    html_content = models.TextField(blank=True, verbose_name=_("HTML Content"))
    text_content = models.TextField(blank=True, verbose_name=_("Text Content"))

    # Summarization results
    summary_title = models.CharField(
        max_length=500, blank=True, verbose_name=_("Summary Title")
    )
    summary_content = models.TextField(
        blank=True, verbose_name=_("Summary Content")
    )
    summary_priority = models.CharField(
        max_length=20, blank=True, verbose_name=_("Summary Priority")
    )

    # Structured metadata for intelligent search and filtering
    metadata = models.JSONField(
        default=dict,
        blank=True,
        verbose_name=_("Metadata"),
        help_text=_(
            "Structured metadata for intelligent search and filtering"
        ),
    )

    # Structured summary data (details, key_process)
    summary_data = models.JSONField(
        default=dict,
        blank=True,
        verbose_name=_("Summary Data"),
        help_text=_(
            "Structured summary data containing details and key_process. "
            "TODO items are stored separately in EmailTodo model."
        ),
    )

    # LLM processed/organized content for this email
    llm_content = models.TextField(
        blank=True,
        null=True,
        verbose_name=_("LLM Processed Content"),
        help_text=_("Content organized by large language model"),
    )

    merged_into = models.ForeignKey(
        "self",
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="merged_children",
        verbose_name=_("Merged Into"),
        help_text=_("Canonical email message that absorbed this record"),
    )
    merge_reason = models.CharField(
        max_length=32,
        blank=True,
        choices=MergeReason.choices,
        default="",
        verbose_name=_("Merge Reason"),
        help_text=_("Why this record was merged into another record"),
    )
    merge_evidence = models.JSONField(
        null=True,
        blank=True,
        verbose_name=_("Merge Evidence"),
        help_text=_(
            "Discriminating evidence for the merge decision (matcher, "
            "similarity scores, matched message-id/fields), for auditing."
        ),
    )
    last_merged_at = models.DateTimeField(
        null=True,
        blank=True,
        verbose_name=_("Last Merged At"),
        help_text=_("Timestamp of the latest merge into this record"),
    )
    raw_message_id = models.CharField(
        max_length=255,
        blank=True,
        default="",
        db_index=True,
        verbose_name=_("Raw Message ID"),
        help_text=_("RFC Message-ID header extracted from the source email"),
    )
    in_reply_to = models.CharField(
        max_length=255,
        blank=True,
        default="",
        db_index=True,
        verbose_name=_("In Reply To"),
        help_text=_("RFC In-Reply-To header extracted from the source email"),
    )
    references = models.JSONField(
        default=list,
        blank=True,
        verbose_name=_("References"),
        help_text=_("Normalized References header tokens"),
    )

    # Processing status for each stage of the email workflow
    status = models.CharField(
        max_length=32,
        choices=[
            (status.value, status.name.replace("_", " ").title())
            for status in EmailStatus
        ],
        default=get_initial_email_status(),
        db_index=True,
        verbose_name=_("Processing Status"),
    )
    error_message = models.TextField(
        blank=True, verbose_name=_("Error Message")
    )
    fetch_retry_count = models.IntegerField(
        default=0,
        verbose_name=_("Fetch Retry Count"),
        help_text=_(
            "Number of times workflow trigger has been retried "
            "for emails stuck in FETCHED status"
        ),
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = _("Email Message")
        verbose_name_plural = _("Email Messages")
        ordering = ["-received_at"]
        indexes = [
            models.Index(fields=["user", "message_id"]),
            models.Index(fields=["user", "status"]),
            models.Index(fields=["user", "raw_message_id"]),
            models.Index(fields=["received_at"]),
            models.Index(fields=["mailbox", "received_at"]),
        ]
        unique_together = ["mailbox", "message_id"]

    def __str__(self):
        return f"{self.subject} - {self.sender}"

    def set_status(self, status: str, error_message: str = None) -> None:
        """
        Set email status and optionally error message.

        When transitioning to SUCCESS status, error_message is
        automatically cleared to ensure clean state.

        Args:
            status: New status value
            error_message: Optional error message to save
        """
        old_status = self.status

        update_fields = ["status", "updated_at"]
        self.status = status

        # Clear error_message when transitioning to SUCCESS
        if status == EmailStatus.SUCCESS.value:
            self.error_message = ""
            update_fields.append("error_message")
        elif error_message:
            self.error_message = error_message
            update_fields.append("error_message")

        self.save(update_fields=update_fields)

        if old_status != status and status == EmailStatus.FAILED.value:
            self._dispatch_failure_notification(old_status)

    def _dispatch_failure_notification(self, old_status: str) -> None:
        try:
            from threadline.services.workflow_config import (
                resolve_threadline_notification_channel,
            )
            from threadline.tasks.notifications import (
                build_email_failure_text,
                send_threadline_notification,
            )

            channel = resolve_threadline_notification_channel()
            language = (
                (channel.config or {}).get("language") if channel else None
            )
            text = build_email_failure_text(
                self,
                old_status,
                self.status,
                language=language,
            )
            send_threadline_notification.delay(
                text,
                "email_status",
                str(self.id),
                user_id=self.user_id,
            )
        except Exception as exc:
            logger.error(
                f"Failed to queue failure notification for email "
                f"{self.id}: {exc}"
            )

    def set_processing_progress(self, percent: int) -> None:
        """
        Persist a user-facing processing progress snapshot.

        The UI only consumes a single percentage value, so we keep the
        metadata payload intentionally small and stable.
        """
        try:
            normalized = int(percent)
        except (TypeError, ValueError):
            normalized = 0

        normalized = max(0, min(100, normalized))

        metadata = dict(self.metadata or {})
        progress = metadata.get("processing_progress")
        if not isinstance(progress, dict):
            progress = {}

        progress["percent"] = normalized
        progress["updated_at"] = timezone.now().isoformat()
        metadata["processing_progress"] = progress

        self.metadata = metadata
        self.save(update_fields=["metadata", "updated_at"])

    def save(self, *args, **kwargs):
        """
        Override save to automatically validate status transitions
        """
        if self._state.adding and self.space_id is None and self.mailbox_id:
            self.space_id = self.mailbox.space_id
        _assign_personal_space(self)
        update_fields = kwargs.get("update_fields")
        update_fields_set = (
            set(update_fields) if update_fields is not None else None
        )

        # Skip state machine validation if saving from Django Admin
        if hasattr(self, "_from_admin"):
            # Clear the flag and save without validation
            delattr(self, "_from_admin")
            super().save(*args, **kwargs)
            return

        # Check if this is an update and status has changed
        if self.pk:
            try:
                old_instance = EmailMessage.objects.get(pk=self.pk)
                status_changed = old_instance.status != self.status

                should_validate_status = (
                    update_fields_set is None or "status" in update_fields_set
                )

                if (
                    should_validate_status
                    and status_changed
                    and not can_transition_to(
                        old_instance.status, self.status, EMAIL_STATE_MACHINE
                    )
                ):
                    # Get valid next states using the state machine
                    valid_transitions = get_next_states(
                        old_instance.status, EMAIL_STATE_MACHINE
                    )
                    transitions_str = ", ".join(valid_transitions)
                    error_msg = (
                        f"Invalid email status transition from "
                        f"{old_instance.status} to {self.status}. "
                        f"Valid transitions: {transitions_str}"
                    )
                    raise ValidationError(error_msg)
            except EmailMessage.DoesNotExist:
                # New object, no validation needed
                pass

        super().save(*args, **kwargs)


class WeChatShareReceipt(models.Model):
    """Durable personal-space receipt for an explicit WeChat share."""

    user = models.ForeignKey(User, on_delete=models.CASCADE)
    fingerprint = models.CharField(max_length=64)
    email_message = models.OneToOneField(
        EmailMessage,
        on_delete=models.CASCADE,
        related_name="wechat_share_receipt",
    )
    attachment_count = models.PositiveIntegerField()

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=("user", "fingerprint"),
                name="threadline_wechat_share_receipt_key",
            ),
        ]


class EmailAttachment(models.Model):
    """
    Email attachments without status field.

    Status is now managed by the parent EmailMessage.status field
    for unified workflow control.
    """

    uuid = models.UUIDField(
        unique=True,
        editable=False,
        db_index=True,
        default=uuid_lib.uuid4,
        verbose_name=_("UUID"),
        help_text=_("Unique identifier for external references"),
    )
    user = models.ForeignKey(
        User,
        on_delete=models.CASCADE,
        verbose_name=_("User"),
        related_name="attachments",
    )
    space = models.ForeignKey(
        "spaces.Space",
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="email_attachments",
    )
    email_message = models.ForeignKey(
        EmailMessage,
        on_delete=models.CASCADE,
        verbose_name=_("Email Message"),
        related_name="attachments",
    )
    filename = models.CharField(
        max_length=255,
        verbose_name=_("Filename"),
        help_text=_("Original filename of the attachment"),
    )
    safe_filename = models.CharField(
        max_length=255,
        verbose_name=_("Safe Filename"),
        help_text=_("Sanitized filename for safe storage"),
    )
    content_type = models.CharField(
        max_length=100,
        verbose_name=_("Content Type"),
        help_text=_("MIME type of the attachment"),
    )
    file_size = models.IntegerField(
        verbose_name=_("File Size"),
        help_text=_("Size of the attachment in bytes"),
    )
    file_path = models.CharField(
        max_length=500,
        verbose_name=_("File Path"),
        help_text=_("Path to the stored attachment file"),
    )
    content_md5 = models.CharField(
        max_length=32,
        blank=True,
        default="",
        db_index=True,
        verbose_name=_("Content MD5"),
        help_text=_("MD5 hash of the attachment content"),
    )
    is_image = models.BooleanField(
        default=False,
        verbose_name=_("Is Image"),
        help_text=_("Whether this attachment is an image"),
    )

    ocr_content = models.TextField(
        blank=True,
        null=True,
        verbose_name=_("OCR Content"),
        help_text=_("Text content recognized from image attachment"),
    )
    # Content processed/organized by LLM for this attachment
    # such as post-processed OCR result
    llm_content = models.TextField(
        blank=True,
        null=True,
        verbose_name=_("LLM Processed Content"),
        help_text=_(
            "Content organized by large language model " "based on OCR result"
        ),
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = _("Email Attachment")
        verbose_name_plural = _("Email Attachments")
        ordering = ["filename"]
        indexes = [
            models.Index(fields=["user", "is_image"]),
            models.Index(fields=["user", "content_md5"]),
            models.Index(fields=["email_message"]),
        ]

    def save(self, *args, **kwargs):
        if (
            self._state.adding
            and self.space_id is None
            and self.email_message_id
        ):
            self.space_id = self.email_message.space_id
        super().save(*args, **kwargs)

    def __str__(self):
        return f"{self.filename} ({self.content_type})"


class Issue(models.Model):
    """
    Generic issue model for external system integration.
    Supports multiple engines like Jira, email, Slack, etc.
    """

    # User who owns the issue
    user = models.ForeignKey(
        User,
        on_delete=models.CASCADE,
        verbose_name=_("User"),
        related_name="issues",
    )
    # Related email message
    email_message = models.ForeignKey(
        EmailMessage,
        on_delete=models.CASCADE,
        verbose_name=_("Email Message"),
        related_name="issues",
    )
    # Issue title
    title = models.CharField(
        max_length=255,
        verbose_name=_("Issue Title"),
        help_text=_("Title of the issue"),
    )
    # Issue description
    description = models.TextField(
        verbose_name=_("Issue Description"),
        help_text=_("Description of the issue"),
    )

    # Issue priority
    priority = models.CharField(
        max_length=20,
        verbose_name=_("Issue Priority"),
        help_text=_("Priority level of the issue"),
    )
    # Engine type (jira, email, slack, etc.)
    engine = models.CharField(
        max_length=50,
        verbose_name=_("Engine Type"),
        help_text=_("External system engine type"),
    )
    # External system ID (e.g., Jira issue key)
    external_id = models.CharField(
        max_length=255,
        blank=True,
        null=True,
        verbose_name=_("External ID"),
        help_text=_("ID in external system"),
    )
    # Direct URL to the issue in external system
    issue_url = models.URLField(
        max_length=500,
        blank=True,
        null=True,
        verbose_name=_("Issue URL"),
        help_text=_("Direct link to the issue in external system"),
    )
    # Metadata for engine-specific configuration and data
    metadata = models.JSONField(
        default=dict,
        verbose_name=_("Metadata"),
        help_text=_("Engine-specific configuration and data"),
    )
    # Created timestamp
    created_at = models.DateTimeField(auto_now_add=True)
    # Updated timestamp
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = _("Issue")
        verbose_name_plural = _("Issues")
        ordering = ["-created_at"]
        indexes = [
            models.Index(fields=["user", "email_message"]),
            models.Index(fields=["engine"]),
            models.Index(fields=["external_id"]),
        ]

    def __str__(self):
        return f"{self.title} ({self.engine})"

    def save(self, *args, **kwargs):
        """
        Override save for any custom logic if needed
        """
        super().save(*args, **kwargs)


class EmailTodo(models.Model):
    """
    TODO items extracted from email messages or manually created.

    Supports status tracking, cross-email aggregation, and statistics.
    """

    user = models.ForeignKey(
        User,
        on_delete=models.CASCADE,
        verbose_name=_("User"),
        related_name="email_todos",
        help_text=_("User who owns this TODO"),
    )
    email_message = models.ForeignKey(
        EmailMessage,
        on_delete=models.CASCADE,
        null=True,
        blank=True,
        verbose_name=_("Email Message"),
        related_name="todos",
        help_text=_("Related email message (null for manually created TODOs)"),
    )
    content = models.TextField(
        verbose_name=_("Content"), help_text=_("TODO item content")
    )
    is_completed = models.BooleanField(
        default=False,
        verbose_name=_("Is Completed"),
        help_text=_("Whether this TODO is completed"),
    )
    completed_at = models.DateTimeField(
        null=True,
        blank=True,
        verbose_name=_("Completed At"),
        help_text=_("Timestamp when TODO was marked as completed"),
    )
    priority = models.CharField(
        max_length=20,
        blank=True,
        null=True,
        verbose_name=_("Priority"),
        help_text=_("Priority level: high, medium, or low"),
    )
    owner = models.CharField(
        max_length=255,
        blank=True,
        null=True,
        verbose_name=_("Owner"),
        help_text=_("Person responsible for this TODO"),
    )
    deadline = models.DateTimeField(
        null=True,
        blank=True,
        verbose_name=_("Deadline"),
        help_text=_("Deadline for this TODO"),
    )
    location = models.CharField(
        max_length=255,
        blank=True,
        null=True,
        verbose_name=_("Location"),
        help_text=_("Location related to this TODO"),
    )
    metadata = models.JSONField(
        default=dict,
        blank=True,
        verbose_name=_("Metadata"),
        help_text=_("Additional metadata for this TODO"),
    )
    created_at = models.DateTimeField(
        auto_now_add=True, verbose_name=_("Created At")
    )
    updated_at = models.DateTimeField(
        auto_now=True, verbose_name=_("Updated At")
    )

    class Meta:
        verbose_name = _("Email TODO")
        verbose_name_plural = _("Email TODOs")
        ordering = ["-created_at"]
        indexes = [
            models.Index(fields=["user", "is_completed"]),
            models.Index(fields=["email_message"]),
            models.Index(fields=["deadline"]),
            models.Index(fields=["priority"]),
        ]

    def __str__(self):
        status = "✓" if self.is_completed else "○"
        return f"{status} {self.content[:50]}"

    def mark_completed(self):
        """
        Mark this TODO as completed.
        """
        self.is_completed = True
        if not self.completed_at:
            self.completed_at = timezone.now()
        self.save(update_fields=["is_completed", "completed_at", "updated_at"])

    def mark_incomplete(self):
        """
        Mark this TODO as incomplete (reopen).
        """
        self.is_completed = False
        self.completed_at = None
        self.save(update_fields=["is_completed", "completed_at", "updated_at"])


class ThreadlineShareLink(models.Model):
    """
    Share link for exposing EmailMessage in read-only mode.
    """

    uuid = models.UUIDField(
        default=uuid_lib.uuid4,
        unique=True,
        editable=False,
        verbose_name=_("UUID"),
    )
    email_message = models.ForeignKey(
        EmailMessage,
        on_delete=models.CASCADE,
        related_name="share_links",
        verbose_name=_("Email Message"),
    )
    owner = models.ForeignKey(
        User,
        on_delete=models.CASCADE,
        related_name="threadline_share_links",
        verbose_name=_("Owner"),
    )
    expires_at = models.DateTimeField(
        blank=True, null=True, verbose_name=_("Expires At")
    )
    password_hash = models.CharField(
        max_length=128, blank=True, verbose_name=_("Password Hash")
    )
    password = models.CharField(
        max_length=6, blank=True, verbose_name=_("Password")
    )
    is_active = models.BooleanField(default=True, verbose_name=_("Is Active"))
    view_count = models.PositiveIntegerField(
        default=0, verbose_name=_("View Count")
    )
    last_viewed_at = models.DateTimeField(
        blank=True, null=True, verbose_name=_("Last Viewed At")
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = _("Threadline Share Link")
        verbose_name_plural = _("Threadline Share Links")
        ordering = ["-created_at"]
        indexes = [
            models.Index(fields=["uuid"]),
            models.Index(fields=["email_message"]),
            models.Index(fields=["owner"]),
            models.Index(fields=["is_active"]),
        ]
        constraints = [
            models.UniqueConstraint(
                fields=["email_message"],
                condition=Q(is_active=True),
                name="unique_active_share_per_email",
            )
        ]

    def __str__(self):
        return f"ShareLink({self.email_message_id})"

    def is_expired(self) -> bool:
        """
        Determine whether share link has expired.
        """
        if not self.expires_at:
            return False
        return timezone.now() >= self.expires_at

    def is_valid(self) -> bool:
        """
        Share link is valid when active and not expired.
        """
        return self.is_active and not self.is_expired()

    def deactivate(self):
        """
        Soft deactivate the share link.
        """
        if not self.is_active:
            return
        self.is_active = False
        self.save(update_fields=["is_active", "updated_at"])

    def mark_viewed(self):
        """
        Update view count and last viewed timestamp.
        """
        timestamp = timezone.now()
        ThreadlineShareLink.objects.filter(pk=self.pk).update(
            view_count=F("view_count") + 1,
            last_viewed_at=timestamp,
            updated_at=timestamp,
        )
        self.view_count += 1
        self.last_viewed_at = timestamp


class EmailMailbox(models.Model):
    """
    One IMAP mailbox a user has connected.

    Mailboxes are separate rows rather than entries inside the user's
    email settings because each one needs its own state: which fetch
    succeeded last, what failed and why. With several mailboxes attached,
    a single shared error field would leave the user unable to tell which
    one is broken.

    This channel runs alongside the virtual address rather than instead of
    it; a user can receive on both.
    """

    uuid = models.UUIDField(
        default=uuid_lib.uuid4,
        unique=True,
        editable=False,
        verbose_name=_("UUID"),
    )
    user = models.ForeignKey(
        User,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="mailboxes",
        verbose_name=_("User"),
    )
    space = models.ForeignKey(
        "spaces.Space",
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="email_mailboxes",
    )
    # One IMAP source is stored once and shared to spaces; see
    # ``EmailMailboxShare``. ``created_by`` is audit only, and ``user`` is
    # the technical holder of the IMAP credentials.
    source_key = models.CharField(
        max_length=64, unique=True, editable=False, db_index=True
    )
    created_by = models.ForeignKey(
        User,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="created_email_mailboxes",
    )
    name = models.CharField(
        max_length=100,
        blank=True,
        verbose_name=_("Name"),
        help_text=_("Label shown in the UI; defaults to the address"),
    )
    imap_host = models.CharField(max_length=255, verbose_name=_("IMAP Host"))
    imap_port = models.PositiveIntegerField(
        default=993, verbose_name=_("IMAP Port")
    )
    use_ssl = models.BooleanField(default=True, verbose_name=_("Use SSL"))
    username = models.CharField(max_length=255, verbose_name=_("Username"))
    # Stored encrypted at rest. The previous single-mailbox configuration
    # kept this in plain text inside a JSON settings blob.
    password = EncryptedTextField(blank=True, default="")
    folder = models.CharField(
        max_length=100, default="INBOX", verbose_name=_("Folder")
    )
    delete_after_fetch = models.BooleanField(
        default=False, verbose_name=_("Delete After Fetch")
    )

    enabled = models.BooleanField(default=True, verbose_name=_("Enabled"))
    # A mailbox that only exists to receive invoices should not drag the
    # rest of its mail through the pipeline: every fetched email costs a
    # credit, and one real mailbox here held 1937 messages of which 407
    # were invoices.
    invoice_only = models.BooleanField(
        default=False,
        verbose_name=_("Invoices Only"),
        help_text=_(
            "Fetch only the mail that names an invoice, by subject or "
            "attachment filename"
        ),
    )
    # Filters may be set per mailbox. An empty one inherits the account
    # default, which is also what the virtual address uses: that is a
    # channel rather than a connection, so it has no row to configure.
    filters = models.JSONField(
        default=list, blank=True, verbose_name=_("Subject Filters")
    )
    exclude_patterns = models.JSONField(
        default=list, blank=True, verbose_name=_("Exclude Patterns")
    )
    max_age_days = models.PositiveIntegerField(
        null=True,
        blank=True,
        verbose_name=_("Max Age Days"),
        help_text=_("Leave empty to use the account default"),
    )
    last_fetched_at = models.DateTimeField(
        null=True, blank=True, verbose_name=_("Last Fetched At")
    )
    last_success_at = models.DateTimeField(
        null=True, blank=True, verbose_name=_("Last Success At")
    )
    last_error = models.TextField(blank=True, verbose_name=_("Last Error"))
    consecutive_failures = models.PositiveIntegerField(
        default=0, verbose_name=_("Consecutive Failures")
    )

    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = _("Email Mailbox")
        verbose_name_plural = _("Email Mailboxes")
        ordering = ["created_at"]
        indexes = [models.Index(fields=["enabled"])]

    def __str__(self) -> str:
        owner = self.user_id or (
            f"space:{self.space_id}" if self.space_id else "unowned"
        )
        return f"{self.display_name} -> {owner}"

    def save(self, *args, **kwargs):
        is_new = self._state.adding
        # Keep the key in sync when the source fields are edited, but leave
        # the ``merged:<pk>`` placeholder used by the dedup migration.
        if not (self.source_key or "").startswith("merged:"):
            self.source_key = compute_mailbox_source_key(
                self.imap_host,
                self.imap_port,
                self.username,
                self.folder,
                self.use_ssl,
            )
        _assign_personal_space(self)
        super().save(*args, **kwargs)

        update_fields = kwargs.get("update_fields")
        owner_share_needed = (
            is_new
            or not update_fields
            or "space" in update_fields
            or "space_id" in update_fields
        )
        if self.space_id and owner_share_needed:
            EmailMailboxShare.objects.get_or_create(
                mailbox=self,
                space_id=self.space_id,
                defaults={
                    "permission": EmailMailboxShare.Permission.MANAGE,
                    "created_by_id": self.created_by_id,
                },
            )

    @property
    def display_name(self) -> str:
        return self.name or self.username

    def to_email_config(self, filter_config=None) -> dict:
        """
        Render this mailbox in the shape the fetch pipeline expects.

        Keeping the existing dict contract means the processor, parser and
        save path stay untouched by the move to multiple mailboxes.

        Filters belong to the mailbox and nowhere else. They used to have
        an account-wide layer underneath, kept on the theory that the
        virtual address needed somewhere to be configured - but the
        virtual address arrives over SMTP, and that path never reads a
        filter config at all. All the layer did was put half of one
        mailbox's settings on a different screen.
        """
        filter_config = {
            "filters": list(self.filters or []),
            "exclude_patterns": list(self.exclude_patterns or []),
        }
        if self.max_age_days is not None:
            filter_config["max_age_days"] = self.max_age_days
        if self.invoice_only:
            filter_config["subject_any"] = self.invoice_subject_terms()

        return {
            "mode": "custom_imap",
            "imap_config": {
                "imap_host": self.imap_host,
                "imap_port": self.imap_port,
                "imap_ssl_port": self.imap_port,
                "use_ssl": self.use_ssl,
                "username": self.username,
                "password": self.password,
                "folder": self.folder,
                "delete_after_fetch": self.delete_after_fetch,
            },
            "filter_config": filter_config,
        }

    def invoice_subject_terms(self) -> list:
        """
        The words that make an email an invoice, for this user.

        Deferred import only to avoid a circular one at module load; the
        expense app is always installed, so a failure here is a real fault
        and must not be swallowed. It used to fall back to a literal list,
        which meant any error inside the lookup silently replaced the words
        the user had configured with three hardcoded ones - the filter went
        on working, on the wrong terms, with nothing to show for it. The
        fetch loop already isolates and records a failure per mailbox, so
        letting it raise names the mailbox instead of hiding the cause.
        """
        from expense.services.routing import subject_terms

        return subject_terms(self.user)


class IMAPSyncReceipt(models.Model):
    """Durable progress for one source, UID epoch and filter scope."""

    mailbox = models.ForeignKey(EmailMailbox, on_delete=models.CASCADE)
    scope = models.CharField(max_length=64)
    uid = models.PositiveBigIntegerField()
    completed = models.BooleanField(default=False)
    # Keep the ID even if the local email is removed so a matching UID can
    # be recovered, instead of confusing it with a filtered message.
    message_pk = models.PositiveBigIntegerField(null=True, blank=True)
    delete_pending = models.BooleanField(default=False)
    attempts = models.PositiveIntegerField(default=0)
    retry_at = models.FloatField(default=0)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["mailbox", "scope", "uid"],
                name="threadline_imap_receipt_uid",
            )
        ]


class EmailMailboxShare(models.Model):
    """One visibility grant from a mailbox source to a space.

    A mailbox belongs to its owner space and may be shared to more spaces.
    The message rows stay single; the share only decides who can read them.
    """

    class Permission(models.TextChoices):
        READ = "read", "Read"
        MANAGE = "manage", "Manage"

    mailbox = models.ForeignKey(
        EmailMailbox,
        on_delete=models.CASCADE,
        related_name="shares",
    )
    space = models.ForeignKey(
        "spaces.Space",
        on_delete=models.CASCADE,
        related_name="email_mailbox_shares",
    )
    permission = models.CharField(
        max_length=20,
        choices=Permission.choices,
        default=Permission.READ,
    )
    created_by = models.ForeignKey(
        User,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="created_email_mailbox_shares",
    )
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        verbose_name = _("Email Mailbox Share")
        verbose_name_plural = _("Email Mailbox Shares")
        ordering = ["id"]
        unique_together = ["mailbox", "space"]
        indexes = [models.Index(fields=["space", "mailbox"])]

    def __str__(self) -> str:
        return f"{self.mailbox_id}@{self.space_id}:{self.permission}"


class EmailAlias(models.Model):
    """
    Email alias management for auto-assign mode users

    Allows users to create additional email aliases that route to
    their account. All aliases must be unique across the system to
    prevent conflicts.
    """

    user = models.ForeignKey(
        User,
        on_delete=models.CASCADE,
        verbose_name=_("User"),
        related_name="email_aliases",
        help_text=_("User who owns this email alias"),
    )
    alias = models.CharField(
        max_length=255,
        verbose_name=_("Alias"),
        help_text=_("Email alias name (domain is auto-assigned)"),
    )
    is_active = models.BooleanField(
        default=True,
        verbose_name=_("Active"),
        help_text=_("Whether this alias is active"),
    )
    created_at = models.DateTimeField(
        auto_now_add=True, verbose_name=_("Created At")
    )
    updated_at = models.DateTimeField(
        auto_now=True, verbose_name=_("Updated At")
    )

    class Meta:
        verbose_name = _("Email Alias")
        verbose_name_plural = _("Email Aliases")
        unique_together = ["alias"]
        ordering = ["-created_at"]
        indexes = [
            models.Index(fields=["alias"]),
            models.Index(fields=["user", "is_active"]),
            models.Index(fields=["created_at"]),
        ]

    def __str__(self):
        email_addr = f"{self.alias}@{settings.AUTO_ASSIGN_EMAIL_DOMAIN}"
        return f"{email_addr} -> {self.user.username}"

    def full_email_address(self):
        """Return full email address"""
        return f"{self.alias}@{settings.AUTO_ASSIGN_EMAIL_DOMAIN}"

    @classmethod
    def is_unique(cls, alias):
        """Check if alias is unique across the system"""
        return not cls.objects.filter(alias=alias).exists()

    @classmethod
    def find_user_by_email(cls, email_address):
        """Find user by email address (supports aliases)"""
        try:
            alias_name, domain = email_address.split("@")
            if domain != settings.AUTO_ASSIGN_EMAIL_DOMAIN:
                return None
            alias_obj = cls.objects.get(alias=alias_name, is_active=True)
            return alias_obj.user
        except (cls.DoesNotExist, ValueError):
            return None

    @classmethod
    def get_user_aliases(cls, user, active_only=True):
        """Get all aliases for a user"""
        queryset = cls.objects.filter(user=user)
        if active_only:
            queryset = queryset.filter(is_active=True)
        return queryset.order_by("alias")
