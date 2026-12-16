"""Preview or apply a bounded review of already analyzed chat evidence."""

import json
from collections import Counter
from datetime import timedelta
from time import monotonic

from django.core.exceptions import ValidationError
from django.core.management.base import BaseCommand, CommandError
from django.utils import timezone

from chat_analysis.history_review import apply_review, inspect_event
from chat_analysis.models import Event
from spaces.models import Space
from spaces.services import SpacePermissionService


class Command(BaseCommand):
    help = (
        "Review unfinished events in one space (default: read-only preview)."
    )

    def add_arguments(self, parser):
        parser.add_argument("--space", required=True)
        parser.add_argument("--event", type=int)
        parser.add_argument("--older-than-days", type=int)
        parser.add_argument("--limit", type=int, default=100)
        parser.add_argument("--after", type=int, default=0)
        parser.add_argument("--seconds", type=int, default=30)
        parser.add_argument("--apply", action="store_true")
        parser.add_argument(
            "--skip-event", type=int, action="append", default=[],
        )

    def handle(self, **options):
        try:
            space = Space.objects.select_related("owner").get(
                pk=options["space"],
                status=Space.Status.ACTIVE,
            )
        except (Space.DoesNotExist, ValidationError) as error:
            raise CommandError("Active space not found.") from error
        if not space.owner or not SpacePermissionService.can_upload(
            space.owner,
            space,
        ):
            raise CommandError("The space owner cannot review this space.")
        limit, cursor = options["limit"], options["after"]
        age, seconds = options["older_than_days"], options["seconds"]
        if (
            not 1 <= limit <= 500
            or not 1 <= seconds <= 120
            or cursor < 0
            or (age is not None and not 0 <= age <= 36500)
        ):
            raise CommandError("Invalid limit, age, cursor or time budget.")
        events = Event.objects.filter(space=space, pk__gt=cursor).order_by(
            "pk"
        )
        if options["event"] is not None:
            events = events.filter(pk=options["event"])
        else:
            events = events.filter(
                status__in=(Event.Status.OPEN, Event.Status.IN_PROGRESS)
            )
        if age is not None:
            events = events.filter(
                last_activity_at__lte=timezone.now() - timedelta(days=age),
            )
        events = events.exclude(pk__in=options["skip_event"])
        if options["event"] is not None and not events.exists():
            raise CommandError(
                "Requested event not found in the review scope."
            )
        counts = Counter(
            scanned=0,
            complete=0,
            cancel=0,
            action_cancel=0,
            partial=0,
            waiting=0,
            reopen=0,
            unchanged=0,
            citation_limit=0,
            review_changed=0,
            keep=0,
            insufficient=0,
            manual=0,
            conflict=0,
            failed=0,
            updated=0,
            updated_actions=0,
        )
        rows = list(events[: limit + 1])
        deadline = monotonic() + seconds
        interrupted = False
        retry_event = None
        for event in rows[:limit]:
            if monotonic() >= deadline:
                interrupted = True
                break
            counts["scanned"] += 1
            try:
                if options["apply"]:
                    result, updated = apply_review(
                        event, space.owner, deadline=deadline,
                    )
                else:
                    result = inspect_event(event, deadline=deadline)
                    updated = False
            except Exception as error:
                counts["failed"] += 1
                self.stderr.write(
                    json.dumps(
                        {
                            "event_id": event.pk,
                            "outcome": "failed",
                            "error_type": type(error).__name__,
                        }
                    )
                )
                interrupted = True
                retry_event = event.pk
                break
            counts[result.outcome] += 1
            if result.outcome not in ("complete", "cancel"):
                counts["keep"] += 1
            counts["updated"] += int(updated)
            counts["updated_actions"] += result.updated_actions
            self.stdout.write(
                json.dumps(
                    {
                        "event_id": event.pk,
                        "outcome": result.outcome,
                        "message_id": (
                            result.proof.message.pk if result.proof else None
                        ),
                        "evidence_kind": (
                            result.proof.kind if result.proof else None
                        ),
                        "updated": updated,
                        "updated_actions": result.updated_actions,
                        "planned_evidence": len(result.steps),
                    }
                )
            )
            if result.outcome in ("citation_limit", "review_changed"):
                interrupted = True
                retry_event = event.pk
                break
            cursor = event.pk
        self.stdout.write(
            json.dumps(
                {
                    **counts,
                    "dry_run": not options["apply"],
                    "interrupted": interrupted,
                    "status": (
                        "failed" if counts["failed"] else
                        "retry_required" if counts["review_changed"] else
                        "budget_interrupted" if interrupted else
                        "partial" if len(rows) > limit else "complete"
                    ),
                    "retry_event": retry_event,
                    "next_after": (
                        cursor if interrupted or len(rows) > limit else None
                    ),
                }
            )
        )
        if counts["failed"]:
            raise CommandError(
                "Event review failed; retry the reported event or use "
                "--skip-event to continue."
            )
