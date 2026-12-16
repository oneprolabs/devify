import uuid

from django.conf import settings
from django.core.exceptions import ValidationError
from django.db import models

from chat_domain.models import Conversation, Message
from spaces.models import Space


class ChatSummary(models.Model):
    """User-owned summary snapshots, isolated from event analysis."""

    class Status(models.TextChoices):
        QUEUED = "queued", "Queued"
        RUNNING = "running", "Running"
        READY = "ready", "Ready"
        FAILED = "failed", "Failed"

    space = models.ForeignKey(Space, on_delete=models.CASCADE)
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.CASCADE
    )
    request_key = models.UUIDField()
    input_hash = models.CharField(max_length=64)
    platform = models.CharField(max_length=30)
    source_namespace = models.CharField(max_length=160)
    source_conversation_id = models.CharField(max_length=200)
    title = models.CharField(max_length=500)
    range_label = models.CharField(max_length=120)
    mode = models.CharField(max_length=10)
    period_start = models.DateTimeField()
    period_end = models.DateTimeField()
    language = models.CharField(max_length=30, default="中文")
    prompt_snapshot = models.JSONField(default=dict, blank=True)
    input_messages = models.JSONField(default=list)
    sessions = models.JSONField(default=list)
    message_count = models.PositiveIntegerField()
    status = models.CharField(
        max_length=10, choices=Status.choices, default=Status.QUEUED
    )
    dispatch_token = models.UUIDField(default=uuid.uuid4)
    body = models.TextField(blank=True)
    error = models.CharField(max_length=500, blank=True)
    model = models.CharField(max_length=160, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["space", "created_by", "request_key"],
                name="chat_summary_request_unique",
            )
        ]
        indexes = [
            models.Index(
                fields=["space", "created_by", "-created_at"],
                name="chat_summary_owner_time",
            ),
            models.Index(
                fields=["status", "updated_at"], name="chat_summary_stale"
            ),
        ]


class AnalysisJob(models.Model):
    """A resumable request whose execution uses a frozen message window."""

    class State(models.TextChoices):
        QUEUED = "queued", "Queued"
        RUNNING = "running", "Running"
        READY = "ready", "Ready"
        PARTIAL = "partial", "Partial"
        FAILED = "failed", "Failed"
        CANCELLED = "cancelled", "Cancelled"

    uuid = models.UUIDField(default=uuid.uuid4, unique=True, editable=False)
    space = models.ForeignKey(
        Space,
        on_delete=models.PROTECT,
        related_name="chat_analysis_jobs",
    )
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        related_name="chat_analysis_jobs",
    )
    conversation = models.ForeignKey(
        Conversation,
        on_delete=models.PROTECT,
        related_name="chat_analysis_jobs",
    )
    # The upload that triggered this job. Reused jobs (same conversation
    # digest uploaded again) can be linked to more than one batch, which is
    # why this is many-to-many.
    upload_batches = models.ManyToManyField(
        "chat_ingestion.UploadBatch",
        related_name="analysis_jobs",
        blank=True,
    )
    request_key = models.CharField(max_length=255)
    start_seq = models.PositiveBigIntegerField(default=0)
    end_seq = models.PositiveBigIntegerField()
    input_version = models.CharField(max_length=100)
    engine_version = models.CharField(max_length=80, blank=True, default="")
    state = models.CharField(
        max_length=20,
        choices=State.choices,
        default=State.QUEUED,
    )
    checkpoint = models.JSONField(default=dict, blank=True)
    specification = models.JSONField(default=dict, blank=True)
    result_ref = models.JSONField(null=True, blank=True)
    lease_owner = models.CharField(max_length=200, blank=True)
    lease_until = models.DateTimeField(null=True, blank=True)
    fencing_token = models.PositiveBigIntegerField(default=0)
    attempts = models.PositiveIntegerField(default=0)
    error = models.TextField(blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ("-created_at", "-id")
        constraints = [
            models.UniqueConstraint(
                fields=("space", "request_key"),
                name="unique_chat_analysis_request",
            ),
        ]
        indexes = [
            models.Index(fields=("space", "state")),
            models.Index(fields=("conversation", "end_seq", "state")),
        ]

    def clean(self):
        if self.end_seq < self.start_seq:
            raise ValidationError(
                {
                    "end_seq": (
                        "end_seq must be greater than or equal to start_seq."
                    )
                }
            )
        if (
            self.conversation_id
            and self.space_id
            and self.conversation.space_id != self.space_id
        ):
            raise ValidationError(
                {"conversation": "Conversation must belong to the space."}
            )

    def save(self, *args, **kwargs):
        self.clean()
        super().save(*args, **kwargs)

    def __str__(self):
        return f"{self.request_key} ({self.state})"


class ScheduledAnalysisRun(models.Model):
    """A durable cutoff for one configured analysis time slot."""

    slot = models.CharField(max_length=40, unique=True)
    boundary = models.DateTimeField()
    created_at = models.DateTimeField(auto_now_add=True)


class AnalysisExecutionSlot(models.Model):
    """Bound user execution; slot zero serializes short admission updates."""

    id = models.PositiveIntegerField(primary_key=True)
    user = models.OneToOneField(
        settings.AUTH_USER_MODEL, null=True, blank=True,
        on_delete=models.CASCADE,
    )
    job = models.OneToOneField(
        AnalysisJob, null=True, blank=True, on_delete=models.CASCADE,
    )
    dispatched_at = models.DateTimeField(null=True, blank=True)
    publishing = models.BooleanField(default=False)


class AnalysisJobMessage(models.Model):
    """Unique message assignments shared by event-analysis entry points."""

    job = models.ForeignKey(
        AnalysisJob,
        on_delete=models.CASCADE,
        related_name="scheduled_messages",
    )
    message = models.OneToOneField(
        "chat_domain.Message",
        on_delete=models.CASCADE,
        related_name="scheduled_analysis",
    )
    completed_at = models.DateTimeField(null=True, blank=True)
    error = models.TextField(blank=True)

    def clean(self):
        if (
            self.job_id
            and self.message_id
            and self.job.conversation_id != self.message.conversation_id
        ):
            raise ValidationError(
                {"message": "Message must belong to the job conversation."}
            )

    def save(self, *args, **kwargs):
        self.clean()
        super().save(*args, **kwargs)


class Note(models.Model):
    """A stage summary backed by uploaded messages, not an event."""

    class Origin(models.TextChoices):
        AUTO = "auto", "Auto"
        MANUAL = "manual", "Manual"

    class AssignmentMode(models.TextChoices):
        AUTO = "auto", "Auto"
        MANUAL = "manual", "Manual"

    uuid = models.UUIDField(default=uuid.uuid4, unique=True, editable=False)
    space = models.ForeignKey(
        Space,
        on_delete=models.PROTECT,
        related_name="chat_notes",
    )
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        related_name="chat_notes",
    )
    analysis_job = models.ForeignKey(
        AnalysisJob,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="notes",
    )
    note_key = models.CharField(max_length=255)
    title = models.CharField(max_length=500)
    content = models.TextField()
    structured_data = models.JSONField(null=True, blank=True)
    generation_version = models.CharField(max_length=80, blank=True)
    start_at = models.DateTimeField(null=True, blank=True)
    end_at = models.DateTimeField(null=True, blank=True)
    origin = models.CharField(
        max_length=20,
        choices=Origin.choices,
        default=Origin.AUTO,
    )
    assignment_mode = models.CharField(
        max_length=20,
        choices=AssignmentMode.choices,
        default=AssignmentMode.AUTO,
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ("-start_at", "-id")
        constraints = [
            models.UniqueConstraint(
                fields=("space", "note_key"),
                name="unique_chat_note_key",
            ),
        ]
        indexes = [
            models.Index(fields=("space", "start_at", "id")),
            models.Index(fields=("analysis_job", "id")),
            models.Index(fields=("space", "assignment_mode", "id")),
        ]

    def clean(self):
        if self.end_at and not self.start_at:
            raise ValidationError(
                {"end_at": "end_at requires a business start time."}
            )
        if self.start_at and self.end_at and self.end_at < self.start_at:
            raise ValidationError(
                {"end_at": "end_at must be greater than or equal to start_at."}
            )
        if (
            self.analysis_job_id
            and self.space_id
            and self.analysis_job.space_id != self.space_id
        ):
            raise ValidationError(
                {"analysis_job": "Analysis job must belong to the same space."}
            )

    def save(self, *args, **kwargs):
        self.clean()
        super().save(*args, **kwargs)

    def __str__(self):
        return self.title


class NoteEvidence(models.Model):
    """A Note's reference to the original message or message part."""

    note = models.ForeignKey(
        Note,
        on_delete=models.CASCADE,
        related_name="evidence",
    )
    message = models.ForeignKey(
        "chat_domain.Message",
        on_delete=models.CASCADE,
        related_name="chat_note_evidence",
    )
    message_part = models.ForeignKey(
        "chat_domain.MessagePart",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="chat_note_evidence",
    )
    reference_key = models.CharField(max_length=80)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ("id",)
        constraints = [
            models.UniqueConstraint(
                fields=("note", "reference_key"),
                name="unique_chat_note_evidence_reference",
            ),
        ]
        indexes = [
            models.Index(fields=("message", "note")),
            models.Index(fields=("message_part", "note")),
        ]

    @staticmethod
    def build_reference_key(message_id, message_part_id=None):
        return f"{message_id}:{message_part_id or 'whole'}"

    def clean(self):
        if not self.message_id:
            raise ValidationError({"message": "message is required."})
        if (
            self.note_id
            and self.message.conversation.space_id != self.note.space_id
        ):
            raise ValidationError(
                {"message": "Evidence must belong to the same space."}
            )
        if (
            self.message_part_id
            and self.message_part.message_id != self.message_id
        ):
            raise ValidationError(
                {"message_part": "Message part must belong to the message."}
            )

    def save(self, *args, **kwargs):
        if self.message_id:
            self.reference_key = self.build_reference_key(
                self.message_id, self.message_part_id
            )
        self.clean()
        super().save(*args, **kwargs)

    def __str__(self):
        return self.reference_key


class EventEvidence(models.Model):
    """A message that actually supports one Event.

    Note evidence covers a whole extraction chunk, which is far too coarse to
    answer "which messages are this event about?". Event evidence keeps the
    per-event link so the workspace can show a real timeline.
    """

    event = models.ForeignKey(
        "Event",
        on_delete=models.CASCADE,
        related_name="evidence",
    )
    message = models.ForeignKey(
        "chat_domain.Message",
        on_delete=models.CASCADE,
        related_name="chat_event_evidence",
    )
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        related_name="created_chat_event_evidence",
    )
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ("id",)
        constraints = [
            models.UniqueConstraint(
                fields=("event", "message"),
                name="unique_chat_event_evidence",
            ),
        ]
        indexes = [
            models.Index(fields=("message", "event")),
        ]

    def clean(self):
        if not self.message_id:
            raise ValidationError({"message": "message is required."})
        if (
            self.event_id
            and self.message.conversation.space_id != self.event.space_id
        ):
            raise ValidationError(
                {"message": "Evidence must belong to the same space."}
            )

    def save(self, *args, **kwargs):
        self.clean()
        super().save(*args, **kwargs)

    def __str__(self):
        return f"event {self.event_id} <- message {self.message_id}"


class Event(models.Model):
    """A tracked matter that aggregates Notes."""

    class Status(models.TextChoices):
        OPEN = "open", "Open"
        IN_PROGRESS = "in_progress", "In progress"
        DONE = "done", "Done"

    uuid = models.UUIDField(default=uuid.uuid4, unique=True, editable=False)
    space = models.ForeignKey(
        Space,
        on_delete=models.PROTECT,
        related_name="chat_events",
    )
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        related_name="chat_events",
    )
    event_key = models.CharField(max_length=255)
    entity_key = models.CharField(max_length=120, blank=True, default="")
    title = models.CharField(max_length=500)
    content = models.TextField()
    status = models.CharField(
        max_length=20,
        choices=Status.choices,
        null=True,
        blank=True,
    )
    opened_at = models.DateTimeField(null=True, blank=True)
    last_activity_at = models.DateTimeField(null=True, blank=True)
    status_resolution = models.JSONField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ("-last_activity_at", "-id")
        constraints = [
            models.UniqueConstraint(
                fields=("space", "event_key"),
                name="unique_chat_event_key",
            ),
        ]
        indexes = [
            models.Index(fields=("space", "status", "last_activity_at", "id")),
            models.Index(fields=("space", "last_activity_at", "id")),
            models.Index(fields=("space", "entity_key", "id")),
        ]

    def __str__(self):
        return self.title


class EventTag(models.Model):
    """A user-visible label scoped to one space."""

    space = models.ForeignKey(
        Space, on_delete=models.PROTECT, related_name="chat_event_tags"
    )
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        related_name="created_chat_event_tags",
    )
    tag_key = models.CharField(max_length=120)
    label = models.CharField(max_length=120)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ("label", "id")
        constraints = [
            models.UniqueConstraint(
                fields=("space", "tag_key"),
                name="unique_chat_event_tag_key",
            ),
        ]
        indexes = [models.Index(fields=("space", "label"))]

    def __str__(self):
        return self.label


class EventTagAssignment(models.Model):
    """The current association between an event and a space tag."""

    event = models.ForeignKey(
        Event, on_delete=models.CASCADE, related_name="tag_assignments"
    )
    tag = models.ForeignKey(
        EventTag, on_delete=models.CASCADE, related_name="event_assignments"
    )
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        related_name="created_event_tag_assignments",
    )
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ("id",)
        constraints = [
            models.UniqueConstraint(
                fields=("event", "tag"),
                name="unique_chat_event_tag_assignment",
            ),
        ]
        indexes = [models.Index(fields=("tag", "event"))]

    def clean(self):
        if (
            self.event_id
            and self.tag_id
            and self.event.space_id != self.tag.space_id
        ):
            raise ValidationError(
                {"tag": "Tag and event must belong to the same space."}
            )

    def save(self, *args, **kwargs):
        self.clean()
        super().save(*args, **kwargs)


class EventNote(models.Model):
    """Current membership of a Note in an Event."""

    event = models.ForeignKey(
        Event,
        on_delete=models.CASCADE,
        related_name="note_links",
    )
    note = models.ForeignKey(
        Note,
        on_delete=models.CASCADE,
        related_name="event_links",
    )
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        related_name="chat_event_note_links",
    )
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ("id",)
        constraints = [
            models.UniqueConstraint(
                fields=("event", "note"),
                name="unique_chat_event_note",
            ),
        ]
        indexes = [
            models.Index(fields=("note", "event")),
        ]

    def clean(self):
        if (
            self.event_id
            and self.note_id
            and self.event.space_id != self.note.space_id
        ):
            raise ValidationError(
                {"note": "Note and event must belong to the same space."}
            )

    def save(self, *args, **kwargs):
        self.clean()
        super().save(*args, **kwargs)


class EventRelation(models.Model):
    """A stored judgement about the relation between two Events.

    Pairs are stored in canonical id order, so ``depends_on`` records that a
    dependency exists between the two events, not its direction.
    """

    class RelationKind(models.TextChoices):
        SAME = "same", "Same event"
        RELATED = "related", "Related"
        SEPARATE = "separate", "Separate"
        DEPENDS_ON = "depends_on", "Depends on"

    class Decision(models.TextChoices):
        PENDING = "pending", "Pending"
        ACCEPTED = "accepted", "Accepted"
        REJECTED = "rejected", "Rejected"

    space = models.ForeignKey(
        Space,
        on_delete=models.PROTECT,
        related_name="chat_event_relations",
    )
    left_event = models.ForeignKey(
        Event,
        on_delete=models.CASCADE,
        related_name="relations_as_left",
    )
    right_event = models.ForeignKey(
        Event,
        on_delete=models.CASCADE,
        related_name="relations_as_right",
    )
    relation_kind = models.CharField(
        max_length=20,
        choices=RelationKind.choices,
    )
    decision = models.CharField(
        max_length=20,
        choices=Decision.choices,
        default=Decision.PENDING,
    )
    reason = models.TextField(blank=True)
    source_note_ids = models.JSONField(default=list, blank=True)
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        related_name="chat_event_relations",
    )
    decided_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="decided_chat_event_relations",
    )
    decided_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ("-updated_at", "-id")
        constraints = [
            models.UniqueConstraint(
                fields=("space", "left_event", "right_event"),
                name="unique_chat_event_relation",
            ),
            models.CheckConstraint(
                condition=models.Q(left_event__lt=models.F("right_event")),
                name="chat_event_relation_ordered",
            ),
        ]
        indexes = [
            models.Index(fields=("space", "decision")),
            models.Index(fields=("right_event", "decision")),
        ]

    def _order_events(self):
        if (
            self.left_event_id
            and self.right_event_id
            and self.left_event_id > self.right_event_id
        ):
            self.left_event_id, self.right_event_id = (
                self.right_event_id,
                self.left_event_id,
            )
            self._state.fields_cache.pop("left_event", None)
            self._state.fields_cache.pop("right_event", None)

    def clean(self):
        self._order_events()
        if self.left_event_id and self.right_event_id:
            if self.left_event_id == self.right_event_id:
                raise ValidationError(
                    {"right_event": "An event cannot be related to itself."}
                )
            space_ids = {
                self.left_event.space_id,
                self.right_event.space_id,
            }
            if self.space_id and space_ids != {self.space_id}:
                raise ValidationError(
                    {"space": "Related events must belong to the same space."}
                )

    def save(self, *args, **kwargs):
        self.clean()
        super().save(*args, **kwargs)

    def __str__(self):
        return (
            f"{self.left_event_id}-{self.right_event_id}:"
            f"{self.relation_kind}"
        )


class EventSuggestion(models.Model):
    class Status(models.TextChoices):
        PENDING = "pending", "Pending"
        DEFERRED = "deferred", "Awaiting the original task"
        ACCEPTED = "accepted", "Accepted"
        REJECTED = "rejected", "Rejected"

    space = models.ForeignKey(
        Space, on_delete=models.PROTECT, related_name="chat_event_suggestions"
    )
    analysis_job = models.ForeignKey(
        AnalysisJob,
        on_delete=models.CASCADE,
        related_name="event_suggestions",
    )
    note = models.ForeignKey(
        Note, on_delete=models.CASCADE, related_name="event_suggestions"
    )
    event = models.ForeignKey(
        Event,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="suggestion_sources",
    )
    event_key = models.CharField(max_length=255)
    entity_key = models.CharField(max_length=120, blank=True, default="")
    title = models.CharField(max_length=500)
    summary = models.TextField()
    proposed_status = models.CharField(max_length=20, blank=True, default="")
    resolution = models.JSONField(null=True, blank=True)
    proposed_tags = models.JSONField(default=list, blank=True)
    source_seqs = models.JSONField(default=list, blank=True)
    status = models.CharField(
        max_length=20, choices=Status.choices, default=Status.PENDING
    )
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        related_name="created_event_suggestions",
    )
    reviewed_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="reviewed_event_suggestions",
    )
    reviewed_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ("-created_at", "-id")
        constraints = [
            models.UniqueConstraint(
                fields=("analysis_job", "note", "event_key"),
                name="unique_chat_event_suggestion",
            )
        ]
        indexes = [
            models.Index(fields=("space", "status", "created_at")),
        ]

    def clean(self):
        if self.note_id and self.note.space_id != self.space_id:
            raise ValidationError({"note": "Note must belong to the space."})
        if (
            self.analysis_job_id
            and self.analysis_job.space_id != self.space_id
        ):
            raise ValidationError(
                {"analysis_job": "Analysis job must belong to the space."}
            )
        if self.event_id and self.event.space_id != self.space_id:
            raise ValidationError({"event": "Event must belong to the space."})

    def save(self, *args, **kwargs):
        self.clean()
        super().save(*args, **kwargs)


class EventParticipantEvidence(models.Model):
    """One cited participant action or involvement in an event suggestion."""

    class Kind(models.TextChoices):
        ACTION = "action", "Action"
        FOLLOW_UP = "follow_up", "Follow-up"

    suggestion = models.ForeignKey(EventSuggestion, on_delete=models.CASCADE)
    message = models.ForeignKey(Message, on_delete=models.CASCADE)
    sender_key = models.CharField(max_length=255)
    sender_name = models.CharField(max_length=255, blank=True)
    state = models.CharField(max_length=10)
    action = models.CharField(max_length=160, blank=True)
    reference = models.CharField(max_length=64, blank=True)
    quote = models.CharField(max_length=280, null=True, blank=True)
    # A verified cross-chat completion resolves the original chat's action.
    assignment_conversation_id = models.PositiveBigIntegerField(null=True)
    kind = models.CharField(
        max_length=10, choices=Kind.choices, db_default=Kind.ACTION,
    )


class EventActionOverride(models.Model):
    """A viewer's correction to one cited assignment, not to the event."""

    class State(models.TextChoices):
        OPEN = "open", "Open"
        DONE = "done", "Done"

    event = models.ForeignKey(Event, on_delete=models.CASCADE)
    user = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.CASCADE,
    )
    reference = models.CharField(max_length=64)
    state = models.CharField(max_length=10, choices=State.choices)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=("event", "user", "reference"),
                name="unique_chat_event_action_override",
            ),
        ]


class TopicSubscription(models.Model):
    """A saved personal view of events and notes for recurring reports."""

    class Period(models.TextChoices):
        DAY = "day", "Day"
        WEEK = "week", "Week"
        MONTH = "month", "Month"

    space = models.ForeignKey(
        Space,
        on_delete=models.PROTECT,
        related_name="chat_topic_subscriptions",
    )
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        related_name="chat_topic_subscriptions",
    )
    title = models.CharField(max_length=255)
    instruction = models.TextField()
    filters = models.JSONField(default=dict, blank=True)
    include_open = models.BooleanField(default=True)
    period = models.CharField(
        max_length=10, choices=Period.choices, default=Period.WEEK
    )
    time_local = models.TimeField(null=True, blank=True)
    timezone = models.CharField(max_length=64, default="Asia/Shanghai")
    enabled = models.BooleanField(default=True)
    last_run_at = models.DateTimeField(null=True, blank=True)
    last_error = models.TextField(blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ("-updated_at", "-id")
        constraints = [
            models.UniqueConstraint(
                fields=("space", "created_by", "title"),
                name="unique_chat_topic_title",
            )
        ]
        indexes = [
            models.Index(fields=("space", "enabled", "updated_at")),
            models.Index(fields=("created_by", "space")),
        ]


class QuestionAnswer(models.Model):
    """A user's persisted question and the grounded answer returned for it."""

    class Status(models.TextChoices):
        QUEUED = "queued", "Queued"
        READY = "ready", "Ready"
        FAILED = "failed", "Failed"

    uuid = models.UUIDField(default=uuid.uuid4, unique=True, editable=False)
    space = models.ForeignKey(
        Space, on_delete=models.PROTECT, related_name="chat_questions"
    )
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        related_name="chat_questions",
    )
    question = models.CharField(max_length=2000)
    scope = models.JSONField(default=dict, blank=True)
    answer = models.TextField(blank=True)
    citations = models.JSONField(default=list, blank=True)
    usage = models.JSONField(default=dict, blank=True)
    status = models.CharField(
        max_length=20, choices=Status.choices, default=Status.QUEUED
    )
    error = models.TextField(blank=True)
    thread = models.ForeignKey(
        "self",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="turns",
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ("-created_at", "-id")
        indexes = [
            models.Index(fields=("space", "created_by", "created_at")),
            models.Index(fields=("space", "status", "created_at")),
        ]


class Report(models.Model):
    """A frozen report snapshot for one space."""

    class Status(models.TextChoices):
        QUEUED = "queued", "Queued"
        READY = "ready", "Ready"
        PARTIAL = "partial", "Partial"
        FAILED = "failed", "Failed"

    class BodyFormat(models.TextChoices):
        MARKDOWN = "markdown", "Markdown"
        HTML = "html", "HTML"

    uuid = models.UUIDField(default=uuid.uuid4, unique=True, editable=False)
    space = models.ForeignKey(
        Space,
        on_delete=models.PROTECT,
        related_name="chat_reports",
    )
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        related_name="chat_reports",
    )
    request_key = models.CharField(max_length=255)
    previous_report = models.ForeignKey(
        "self",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="next_reports",
    )
    title = models.CharField(max_length=500)
    period_start = models.DateTimeField(null=True, blank=True)
    period_end = models.DateTimeField(null=True, blank=True)
    body_format = models.CharField(
        max_length=20,
        choices=BodyFormat.choices,
        default=BodyFormat.MARKDOWN,
    )
    body = models.TextField(blank=True)
    source_info = models.JSONField(null=True, blank=True)
    content = models.JSONField(null=True, blank=True)
    snapshot_ref = models.JSONField(null=True, blank=True)
    processing = models.JSONField(default=dict, blank=True)
    status = models.CharField(
        max_length=20,
        choices=Status.choices,
        default=Status.READY,
    )
    generated_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ("-generated_at", "-id")
        constraints = [
            models.UniqueConstraint(
                fields=("space", "request_key"),
                name="unique_chat_report_request",
            )
        ]
        indexes = [
            models.Index(fields=("space", "period_start", "generated_at")),
            models.Index(fields=("space", "status", "generated_at")),
        ]

    def clean(self):
        if (
            self.period_start
            and self.period_end
            and self.period_end < self.period_start
        ):
            raise ValidationError(
                {"period_end": "period_end must be after period_start."}
            )
        if (
            self.status in (self.Status.READY, self.Status.PARTIAL)
            and not self.body
        ):
            raise ValidationError({"body": "Ready reports require a body."})

    def save(self, *args, **kwargs):
        self.clean()
        super().save(*args, **kwargs)


class ReportSection(models.Model):
    report = models.ForeignKey(
        Report,
        on_delete=models.CASCADE,
        related_name="sections",
    )
    section_key = models.CharField(max_length=100)
    title = models.CharField(max_length=500)
    position = models.PositiveIntegerField()

    class Meta:
        ordering = ("position", "id")
        constraints = [
            models.UniqueConstraint(
                fields=("report", "section_key"),
                name="unique_chat_report_section_key",
            ),
            models.UniqueConstraint(
                fields=("report", "position"),
                name="unique_chat_report_section_position",
            ),
        ]


class ReportItem(models.Model):
    section = models.ForeignKey(
        ReportSection,
        on_delete=models.CASCADE,
        related_name="items",
    )
    position = models.PositiveIntegerField()
    title = models.CharField(max_length=500)
    summary = models.TextField()
    label = models.TextField(blank=True)
    time_text = models.TextField(blank=True)
    contact_text = models.TextField(blank=True)
    followup_text = models.TextField(blank=True)
    followup_kind = models.CharField(max_length=40, blank=True)
    display_kind = models.CharField(max_length=80, blank=True)

    class Meta:
        ordering = ("position", "id")
        constraints = [
            models.UniqueConstraint(
                fields=("section", "position"),
                name="unique_chat_report_item_position",
            )
        ]


class ReportItemSource(models.Model):
    class SourceKind(models.TextChoices):
        EVENT = "event", "Event"
        NOTE = "note", "Note"
        REFERENCE = "reference", "Reference"

    item = models.ForeignKey(
        ReportItem,
        on_delete=models.CASCADE,
        related_name="sources",
    )
    reference_key = models.CharField(max_length=255)
    source_kind = models.CharField(max_length=20, choices=SourceKind.choices)
    event = models.ForeignKey(
        Event,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="report_sources",
    )
    note = models.ForeignKey(
        Note,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="report_sources",
    )
    reference_url = models.URLField(blank=True)
    display_text = models.TextField(blank=True)
    event_snapshot = models.JSONField(null=True, blank=True)
    note_snapshot = models.JSONField(null=True, blank=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=("item", "reference_key"),
                name="unique_chat_report_item_source",
            )
        ]

    def clean(self):
        space_id = self.item.section.report.space_id if self.item_id else None
        if self.event_id and self.event.space_id != space_id:
            raise ValidationError(
                {"event": "Event must belong to the report space."}
            )
        if self.note_id and self.note.space_id != space_id:
            raise ValidationError(
                {"note": "Note must belong to the report space."}
            )

    def save(self, *args, **kwargs):
        self.clean()
        super().save(*args, **kwargs)
