from django.urls import path

from agent_access.views import connections, mcp, oauth, workbuddy

urlpatterns = [
    path("api/mcp", mcp.mcp, name="agent-mcp"),
    path(
        ".well-known/oauth-protected-resource",
        oauth.protected_resource,
        name="agent-resource-metadata",
    ),
    path(
        ".well-known/oauth-protected-resource/api/mcp",
        oauth.protected_resource,
    ),
    path(
        ".well-known/oauth-authorization-server", oauth.authorization_metadata
    ),
    path(
        "api/v1/agent-access/authorize",
        oauth.authorize,
        name="agent-authorization",
    ),
    path(
        "api/v1/agent-access/token", oauth.exchange_token, name="agent-token"
    ),
    path("api/v1/agent-access/consent", oauth.ConsentView.as_view()),
    path(
        "api/v1/agent-access/connections",
        connections.ConnectionsView.as_view(),
    ),
    path(
        "api/v1/agent-access/connections/exchange",
        connections.exchange,
        name="agent-connection-exchange",
    ),
    path(
        "api/v1/agent-access/workbuddy/connector.zip",
        workbuddy.download,
        name="agent-workbuddy",
    ),
    path(
        "api/v1/agent-access/skills/aimychats-cloud/SETUP.md",
        connections.setup,
        name="agent-setup",
    ),
    path("api/v1/agent-access", oauth.IntegrationView.as_view()),
    path(
        "api/v1/agent-access/grants/<int:grant_id>", oauth.GrantView.as_view()
    ),
    path(
        "api/v1/agent-access/skills/aimychats-cloud/SKILL.md",
        oauth.skill,
        name="agent-skill",
    ),
]
