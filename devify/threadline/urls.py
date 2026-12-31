"""
Threadline API URLs Configuration

This module defines URL patterns for the Threadline application API endpoints.
All endpoints require authentication and follow RESTful conventions.

Public API endpoints:
- settings/: User settings management
- settings/email-aliases/: Email alias management for auto-assign mode
- threadlines/: Email messages with attachments (threadlines)
- todos/: TODO items management
"""

from django.urls import path

from .views import (
    EmailMessageAPIView,
    EmailMessageBatchMergeAPIView,
    EmailMessageBatchRetryAPIView,
    EmailMessageDetailAPIView,
    EmailMessageIssueClusterAPIView,
    EmailMessageMetadataAPIView,
    EmailMessageStatsAPIView,
    EmailTodoAPIView,
    EmailTodoBatchAPIView,
    EmailTodoDetailAPIView,
    EmailTodoStatsAPIView,
    PublicShareLinkAPIView,
    PublicShareLinkVerifyAPIView,
    SettingsAPIView,
    SettingsDetailAPIView,
    SettingsImapValidateAPIView,
    ThreadlineShareLinkAPIView,
    ThreadlineShareLinkDetailAPIView,
)
from .views.email_alias import (
    EmailAliasAPIView,
    EmailAliasDetailAPIView,
    EmailAliasValidationAPIView,
)
from .views.email_mailbox import (
    EmailMailboxDetailAPIView,
    EmailMailboxListAPIView,
    EmailMailboxTestAPIView,
    SpaceEmailSourceDetailAPIView,
    SpaceEmailSourceListAPIView,
    SpaceEmailSourceShareAPIView,
    SpaceEmailSourceSyncAPIView,
    SpaceEmailSourceTestAPIView,
    SpaceEmailSourceTransferAPIView,
)
from .views.monitoring import (
    clear_metrics_cache,
    email_processing_metrics,
    health_check,
    monitoring_dashboard,
    simple_health,
    simple_metrics,
    task_metrics,
    task_status_summary,
)
from .views.space_email import (
    SpaceEmailAttachmentDownloadAPIView,
    SpaceEmailDetailAPIView,
    SpaceEmailListAPIView,
)
from .views.wechat_share import WeChatShareAPIView

# URL patterns for Threadline API endpoints
urlpatterns = [
    path(
        "spaces/<uuid:space_id>/email-sources",
        SpaceEmailSourceListAPIView.as_view(),
        name="space-email-sources",
    ),
    path(
        "spaces/<uuid:space_id>/email-sources/<uuid:mailbox_uuid>/sync",
        SpaceEmailSourceSyncAPIView.as_view(),
        name="space-email-source-sync",
    ),
    path(
        "spaces/<uuid:space_id>/email-sources/test",
        SpaceEmailSourceTestAPIView.as_view(),
        name="space-email-source-test-draft",
    ),
    path(
        "spaces/<uuid:space_id>/email-sources/<uuid:mailbox_uuid>/test",
        SpaceEmailSourceTestAPIView.as_view(),
        name="space-email-source-test",
    ),
    path(
        "spaces/<uuid:space_id>/email-sources/<uuid:mailbox_uuid>",
        SpaceEmailSourceDetailAPIView.as_view(),
        name="space-email-source-detail",
    ),
    path(
        "spaces/<uuid:space_id>/email-sources/<uuid:mailbox_uuid>/shares",
        SpaceEmailSourceShareAPIView.as_view(),
        name="space-email-source-shares",
    ),
    path(
        "spaces/<uuid:space_id>/email-sources/<uuid:mailbox_uuid>/transfer",
        SpaceEmailSourceTransferAPIView.as_view(),
        name="space-email-source-transfer",
    ),
    path(
        "spaces/<uuid:space_id>/emails",
        SpaceEmailListAPIView.as_view(),
        name="space-email-list",
    ),
    path(
        "spaces/<uuid:space_id>/emails/<uuid:email_uuid>",
        SpaceEmailDetailAPIView.as_view(),
        name="space-email-detail",
    ),
    path(
        "spaces/<uuid:space_id>/emails/<uuid:email_uuid>/attachments/"
        "<uuid:attachment_uuid>",
        SpaceEmailAttachmentDownloadAPIView.as_view(),
        name="space-email-attachment-download",
    ),
    # Settings endpoints
    path("settings", SettingsAPIView.as_view(), name="settings-list"),
    path(
        "settings/test-imap",
        SettingsImapValidateAPIView.as_view(),
        name="settings-test-imap",
    ),
    path(
        "settings/<int:pk>",
        SettingsDetailAPIView.as_view(),
        name="settings-detail",
    ),
    # Connected mailboxes; these run alongside the virtual address
    path(
        "settings/mailboxes",
        EmailMailboxListAPIView.as_view(),
        name="mailboxes-list",
    ),
    path(
        "settings/mailboxes/test",
        EmailMailboxTestAPIView.as_view(),
        name="mailboxes-test",
    ),
    path(
        "settings/mailboxes/<uuid:uuid>",
        EmailMailboxDetailAPIView.as_view(),
        name="mailboxes-detail",
    ),
    path(
        "settings/mailboxes/<uuid:uuid>/test",
        EmailMailboxTestAPIView.as_view(),
        name="mailboxes-test-detail",
    ),
    # Email alias management endpoints (under settings)
    path(
        "settings/email-aliases",
        EmailAliasAPIView.as_view(),
        name="email-aliases-list",
    ),
    path(
        "settings/email-aliases/<int:alias_id>",
        EmailAliasDetailAPIView.as_view(),
        name="email-aliases-detail",
    ),
    path(
        "settings/email-aliases/validate",
        EmailAliasValidationAPIView.as_view(),
        name="email-aliases-validate",
    ),
    # Threadlines endpoints (EmailMessage with attachments)
    path(
        "threadlines", EmailMessageAPIView.as_view(), name="threadlines-list"
    ),
    path(
        "threadlines/wechat-share",
        WeChatShareAPIView.as_view(),
        name="threadlines-wechat-share",
    ),
    path(
        "threadlines/stats",
        EmailMessageStatsAPIView.as_view(),
        name="threadlines-stats",
    ),
    path(
        "threadlines/merge",
        EmailMessageBatchMergeAPIView.as_view(),
        name="threadlines-merge",
    ),
    path(
        "threadlines/batch-retry",
        EmailMessageBatchRetryAPIView.as_view(),
        name="threadlines-batch-retry",
    ),
    path(
        "threadlines/<uuid:uuid>",
        EmailMessageDetailAPIView.as_view(),
        name="threadlines-detail",
    ),
    path(
        "threadlines/<uuid:uuid>/retry",
        EmailMessageDetailAPIView.as_view(),
        name="threadlines-retry",
    ),
    path(
        "threadlines/<uuid:uuid>/metadata",
        EmailMessageMetadataAPIView.as_view(),
        name="threadlines-metadata",
    ),
    path(
        "threadlines/<uuid:uuid>/issue-cluster",
        EmailMessageIssueClusterAPIView.as_view(),
        name="threadlines-issue-cluster",
    ),
    path(
        "threadlines/<uuid:uuid>/share-link",
        ThreadlineShareLinkAPIView.as_view(),
        name="threadlines-share-link",
    ),
    # TODO endpoints
    path("todos", EmailTodoAPIView.as_view(), name="todos-list"),
    path("todos/stats", EmailTodoStatsAPIView.as_view(), name="todos-stats"),
    path("todos/batch", EmailTodoBatchAPIView.as_view(), name="todos-batch"),
    path(
        "todos/<int:pk>", EmailTodoDetailAPIView.as_view(), name="todos-detail"
    ),
    # Share link management
    path(
        "share-links/<uuid:share_uuid>",
        ThreadlineShareLinkDetailAPIView.as_view(),
        name="share-links-detail",
    ),
    # Public share endpoints
    path(
        "public/share/<uuid:share_uuid>",
        PublicShareLinkAPIView.as_view(),
        name="public-share",
    ),
    path(
        "public/share/<uuid:share_uuid>/verify",
        PublicShareLinkVerifyAPIView.as_view(),
        name="public-share-verify",
    ),
    # Monitoring endpoints
    # API endpoints (require authentication)
    path("api/task-metrics/", task_metrics, name="task_metrics"),
    path("api/task-status/", task_status_summary, name="task_status_summary"),
    path(
        "api/email-metrics/",
        email_processing_metrics,
        name="email_processing_metrics",
    ),
    path("api/dashboard/", monitoring_dashboard, name="monitoring_dashboard"),
    path("api/clear-cache/", clear_metrics_cache, name="clear_metrics_cache"),
    path("api/health/", health_check, name="health_check"),
    # Simple endpoints for external monitoring
    path("metrics/", simple_metrics, name="simple_metrics"),
    path("health/", simple_health, name="simple_health"),
]
