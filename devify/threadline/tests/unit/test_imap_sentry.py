"""IMAP failure events must not expose message payloads or credentials."""

import json

from core.settings.sentry import sanitize_imap_event


def test_imap_event_scrubs_sensitive_fields_and_groups_stably():
    secret = "synthetic-private-email-content"
    event = {
        "transaction": "threadline.tasks.email_fetch.imap_email_fetch",
        "extra": {
            "celery-job": {
                "task_name": "threadline.tasks.email_fetch.imap_email_fetch",
                "args": [secret],
            },
            "raw": secret,
        },
        "breadcrumbs": {"values": [{"message": secret}]},
        "request": {"data": secret},
        "user": {"email": secret},
        "exception": {"values": [{
            "type": "SoftTimeLimitExceeded",
            "value": secret,
            "stacktrace": {"frames": [
                {"function": "fetch_uid", "filename": "imap.py",
                 "vars": {"raw": secret}},
            ]},
        }]},
        "logentry": {"message": secret, "params": [secret]},
    }
    result = sanitize_imap_event(event)
    assert secret not in json.dumps(result)
    assert result["fingerprint"] == ["imap-email-fetch", "timeout"]
    assert result["exception"]["values"][0]["stacktrace"]["frames"][0][
        "function"
    ] == "fetch_uid"


def test_non_imap_event_keeps_existing_data():
    event = {"transaction": "unrelated.task", "extra": {"x": "example"}}
    assert sanitize_imap_event(event) == event
