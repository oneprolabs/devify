from datetime import timedelta

from django.urls import reverse
from django.utils import timezone
from rest_framework.test import APIClient
from rest_framework_simplejwt.tokens import AccessToken


def test_expired_access_token_does_not_block_password_validation():
    expired = AccessToken()
    expired.set_exp(from_time=timezone.now() - timedelta(days=1))
    client = APIClient()
    client.credentials(HTTP_AUTHORIZATION=f"Bearer {expired}")

    response = client.post(
        reverse("rest_login"), {"username": "test-user"}, format="json"
    )

    assert response.status_code == 400
    assert "password" in response.json()["data"]
    assert client.get(reverse("rest_user_details")).status_code == 401
