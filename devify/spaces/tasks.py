"""Small periodic cleanup of abandoned desktop configuration uploads."""

from celery import shared_task

from spaces.services.desktop_config_staging import purge_expired_uploads


@shared_task
def purge_desktop_config_uploads():
    return purge_expired_uploads()
