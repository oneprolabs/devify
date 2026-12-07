import uuid

from django.conf import settings
from django.db import models


class McpGrant(models.Model):
    """A single OAuth or direct MCP connection."""

    class Kind(models.TextChoices):
        OAUTH = "oauth", "OAuth"
        WORKBUDDY = "workbuddy", "WorkBuddy"
        NATIVE = "native", "Remote MCP"

    kind = models.CharField(
        max_length=9, choices=Kind.choices, default=Kind.OAUTH
    )
    expires_at = models.DateTimeField(null=True, blank=True)
    verified_at = models.DateTimeField(null=True, blank=True)

    user = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.CASCADE
    )
    spaces = models.ManyToManyField("spaces.Space")
    scopes = models.JSONField()
    resource = models.URLField()
    created_at = models.DateTimeField(auto_now_add=True)
    revoked_at = models.DateTimeField(null=True, blank=True)


class McpAuthorizationCode(models.Model):
    grant = models.ForeignKey(McpGrant, on_delete=models.CASCADE)
    digest = models.CharField(max_length=64, unique=True)
    redirect_uri = models.CharField(max_length=200)
    challenge = models.CharField(max_length=43)
    scopes = models.JSONField()
    expires_at = models.DateTimeField()


class McpConnectionCode(models.Model):
    grant = models.OneToOneField(McpGrant, on_delete=models.CASCADE)
    digest = models.CharField(max_length=64, unique=True)
    expires_at = models.DateTimeField()
    used_at = models.DateTimeField(null=True, blank=True)


class McpToken(models.Model):
    grant = models.ForeignKey(McpGrant, on_delete=models.CASCADE)
    access_digest = models.CharField(max_length=64, unique=True)
    refresh_digest = models.CharField(max_length=64, unique=True, null=True)
    family = models.UUIDField(default=uuid.uuid4, db_index=True)
    scopes = models.JSONField()
    access_expires_at = models.DateTimeField(null=True)
    refresh_expires_at = models.DateTimeField(null=True)
    rotated_at = models.DateTimeField(null=True, blank=True)
