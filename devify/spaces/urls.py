from django.urls import path, register_converter

from spaces.views import (
    DesktopBackupCapabilitiesAPIView,
    DesktopBackupCommitAPIView,
    DesktopBackupConfigAPIView,
    DesktopBackupPartAPIView,
    DesktopBackupUploadAPIView,
    DesktopConversationLookupAPIView,
    DesktopMessageKeysAPIView,
    OwnerlessSpaceListAPIView,
    SpaceAuditLogListAPIView,
    SpaceDetailAPIView,
    SpaceInvitationListAPIView,
    SpaceListCreateAPIView,
    SpaceMemberAcceptAPIView,
    SpaceMemberActionAPIView,
    SpaceMemberListCreateAPIView,
    SpaceOwnershipAPIView,
    SpacePolicyAPIView,
    SpaceQuotaAPIView,
    SpaceQuotaUsageAPIView,
    SpaceTakeoverAPIView,
    SpaceWorkflowConfigAPIView,
)


class MutationIdConverter:
    regex = r"[A-Za-z0-9_.-]{1,100}"

    def to_python(self, value):
        return value

    def to_url(self, value):
        return value


register_converter(MutationIdConverter, "backup_mutation")


urlpatterns = [
    path(
        "spaces/<uuid:space_id>/desktop/sync-config/capabilities",
        DesktopBackupCapabilitiesAPIView.as_view(),
        name="desktop-backup-capabilities",
    ),
    path(
        "spaces/<uuid:space_id>/desktop/sync-config/uploads/"
        "<backup_mutation:mutation_id>",
        DesktopBackupUploadAPIView.as_view(),
        name="desktop-backup-upload",
    ),
    path(
        "spaces/<uuid:space_id>/desktop/sync-config/uploads/"
        "<backup_mutation:mutation_id>/parts/<int:index>",
        DesktopBackupPartAPIView.as_view(),
        name="desktop-backup-part",
    ),
    path(
        "spaces/<uuid:space_id>/desktop/sync-config/uploads/"
        "<backup_mutation:mutation_id>/commit",
        DesktopBackupCommitAPIView.as_view(),
        name="desktop-backup-commit",
    ),
    path(
        "spaces/<uuid:space_id>/desktop/conversation",
        DesktopConversationLookupAPIView.as_view(),
        name="desktop-conversation",
    ),
    path(
        "spaces/<uuid:space_id>/desktop/message-keys",
        DesktopMessageKeysAPIView.as_view(),
        name="desktop-message-keys",
    ),
    path(
        "spaces/<uuid:space_id>/desktop/sync-config",
        DesktopBackupConfigAPIView.as_view(),
        name="desktop-backup-config",
    ),
    path("spaces", SpaceListCreateAPIView.as_view(), name="space-list-create"),
    path(
        "spaces/invitations",
        SpaceInvitationListAPIView.as_view(),
        name="space-invitations",
    ),
    path(
        "spaces/<uuid:space_id>",
        SpaceDetailAPIView.as_view(),
        name="space-detail",
    ),
    path(
        "spaces/<uuid:space_id>/quota/usage",
        SpaceQuotaUsageAPIView.as_view(),
        name="space-quota-usage",
    ),
    path(
        "spaces/<uuid:space_id>/quota",
        SpaceQuotaAPIView.as_view(),
        name="space-quota",
    ),
    path(
        "spaces/<uuid:space_id>/audit-logs",
        SpaceAuditLogListAPIView.as_view(),
        name="space-audit-logs",
    ),
    path(
        "spaces/<uuid:space_id>/workflow-config",
        SpaceWorkflowConfigAPIView.as_view(),
        name="space-workflow-config",
    ),
    path(
        "spaces/<uuid:space_id>/members",
        SpaceMemberListCreateAPIView.as_view(),
        name="space-members",
    ),
    path(
        "spaces/<uuid:space_id>/members/<int:user_id>",
        SpaceMemberActionAPIView.as_view(),
        name="space-member-action",
    ),
    path(
        "spaces/<uuid:space_id>/members/<int:user_id>/accept",
        SpaceMemberAcceptAPIView.as_view(),
        name="space-member-accept",
    ),
    path(
        "spaces/<uuid:space_id>/takeover",
        SpaceTakeoverAPIView.as_view(),
        name="space-takeover",
    ),
    path(
        "spaces/<uuid:space_id>/ownership",
        SpaceOwnershipAPIView.as_view(),
        name="space-ownership",
    ),
    path(
        "admin/spaces/ownerless",
        OwnerlessSpaceListAPIView.as_view(),
        name="ownerless-space-list",
    ),
    path(
        "admin/spaces/policy",
        SpacePolicyAPIView.as_view(),
        name="space-policy",
    ),
]
