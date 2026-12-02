from django.contrib import admin
from django.http import JsonResponse
from django.urls import include, path

from accounts.views import OAuthCallbackRedirectView
from billing.views import EntitlementsAPIView

from .swagger import redoc_view, schema_view, swagger_view
from .views import desktop_download, desktop_download_redirect

# Define project URL routing configuration
urlpatterns = [
    # Health check endpoint
    # Used by Docker/Kubernetes for container health monitoring
    # Returns a simple 'OK' response to indicate the application is running
    path("health", lambda _: JsonResponse({"health": "OK"}, status=200)),
    # API Schema endpoint
    # Provides the OpenAPI schema in JSON format
    path("api/schema", schema_view, name="schema"),
    # Swagger UI documentation route
    # Displays the API documentation using Swagger UI.
    path("swagger", swagger_view, name="swagger-ui"),
    # ReDoc documentation route
    # Displays the API documentation using ReDoc.
    path("redoc", redoc_view, name="redoc"),
    # Django admin site route
    # Provides access to the Django Admin interface for managing models and
    # data.
    path("admin", admin.site.urls),
    # Authentication routes
    # Includes authentication endpoints provided by custom
    # auth.urls (no trailing slash)
    path("", include("auth.urls")),
    path("", include("agent_access.urls")),
    # Custom OAuth callback redirect with JWT tokens
    # This must come BEFORE allauth.urls to intercept the redirect
    path(
        "accounts/oauth/callback/",
        OAuthCallbackRedirectView.as_view(),
        name="oauth_callback_redirect",
    ),
    # Django-allauth OAuth callback routes
    # Required for OAuth provider callbacks (e.g., Google, WeChat)
    # Even with Headless API, these endpoints are needed for OAuth handshake
    path("accounts/", include("allauth.urls")),
    # Django-allauth Headless API endpoints
    # REST API for frontend-backend separation (allauth >= 65.0.0)
    # Provides authentication APIs without Django form views
    path("_allauth/", include("allauth.headless.urls")),
    # Threadline API routes
    # Email processing and threadline management endpoints
    path("api/v1/", include("threadline.urls")),
    path("api/v1/", include("spaces.urls")),
    path("api/v1/", include("chat_ingestion.urls")),
    path("api/v1/", include("chat_sources.urls")),
    path("api/v1/", include("chat_domain.urls")),
    path("api/v1/", include("chat_analysis.urls")),
    path("api/v1/", include("chat_analysis.api_urls")),
    path("api/v1/", include("chat_analysis.report_urls")),
    path("api/v1/", include("chat_analysis.suggestion_urls")),
    path("api/v1/", include("relay.urls")),
    path("api/v1/", include("expense.urls")),
    path("api/v1/", include("feedback.urls")),
    path(
        "api/v1/desktop-download/",
        desktop_download,
        name="desktop-download",
    ),
    path(
        "api/v1/desktop-download/macos-arm64/",
        desktop_download_redirect,
        name="desktop-download-redirect",
    ),
    # Subscription entitlements of the signed-in account (desktop client)
    path(
        "api/v1/me/entitlements",
        EntitlementsAPIView.as_view(),
        name="me-entitlements",
    ),
    # Agentcore task execution API
    path("api/v1/tasks/", include("agentcore_task.adapters.django.urls")),
    # Management APIs for auth users/groups
    path("api/v1/management/", include("accounts.management_urls")),
    # Agentcore admin APIs for LLM metering and notifications
    path("api/v1/admin/", include("agentcore_metering.adapters.django.urls")),
    path("api/v1/admin/billing/", include("billing.admin_urls")),
    path(
        "api/v1/admin/notifications/",
        include("agentcore_notifier.adapters.django.urls"),
    ),
    path(
        "api/v1/admin/threadline/",
        include("threadline.admin_urls"),
    ),
    path("api/v1/admin/apps/", include("relay.admin_urls")),
    path("api/v1/admin/apps/", include("expense.admin_urls")),
    # Billing API routes
    # Subscription and credits management endpoints
    path("api/billing/", include("billing.urls")),
]
