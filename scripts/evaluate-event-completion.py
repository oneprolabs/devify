"""Replay synthetic proposals through this worktree's server decision rules.

No model, DB or network calls. With no options, replay the working sources.
Use --source-dir for a before snapshot, or --revision to read a Git baseline.
Use --django to import current rules from the configured Django environment.
This is not an evaluation of model quality or persisted event outcomes.
"""

import argparse
import ast
import json
import subprocess
import sys
from collections import Counter
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import ModuleType, SimpleNamespace

ROOT = Path(__file__).resolve().parents[1]
SOURCE = ROOT / "devify" / "chat_analysis"
FIXTURE = SOURCE / "tests" / "fixtures" / "completion_action_labels.json"


def sources(revision=None, directory=SOURCE):
    """Provide the exact sources without switching the Git worktree."""
    def read(name):
        if revision is None:
            path = directory / f"{name}.py"
            return path.read_text() if path.exists() else None
        result = subprocess.run(
            ["git", "show", f"{revision}:devify/chat_analysis/{name}.py"],
            cwd=ROOT, capture_output=True, text=True, check=False,
        )
        return result.stdout if result.returncode == 0 else None

    return read


def load_rules(read):
    """Load pure rule functions; any unexpected ORM path fails loudly."""
    modules = {}

    def define(name, keep, initial=None):
        source = read(name)
        if source is None:
            return None
        tree = ast.parse(source, filename=f"{name}.py")
        tree.body = [node for node in tree.body if keep(node)]
        qualified = f"chat_analysis.{name}"
        module = ModuleType(qualified)
        module.__dict__.update(initial or {})
        exec(compile(tree, f"{name}.py", "exec"), module.__dict__)
        modules[name] = module
        return module

    def standalone(_):
        return True

    def selected(functions):
        def keep(node):
            if isinstance(node, ast.ImportFrom):
                return node.module in (
                    "collections", "hashlib", "chat_analysis.keys",
                    "chat_analysis.completion_evidence",
                )
            if isinstance(node, ast.FunctionDef):
                return node.name in functions
            return isinstance(node, (ast.Assign, ast.Import))

        return keep

    def publish(module):
        if module is not None:
            sys.modules[module.__name__] = module

    installed = {
        f"chat_analysis.{name}": sys.modules.get(f"chat_analysis.{name}")
        for name in ("keys", "completion_evidence", "event_resolution")
    }
    try:
        publish(define("keys", standalone))
        completion = define("completion_evidence", standalone)
        publish(completion)
        scope = define(
            "event_resolution",
            selected({"valid_assignee", "_covers_assignment"}),
        )
        publish(scope)
        relevance = define(
            "event_relevance",
            selected({
                "_confirmed_self_completion", "_grounded_person",
                "resolve_participant_evidence",
            }),
            {
                "EventParticipantEvidence": SimpleNamespace(
                    Kind=SimpleNamespace(
                        ACTION="action", FOLLOW_UP="followup",
                    ),
                ),
            },
        )
        return completion, relevance.resolve_participant_evidence, modules
    finally:
        for name, module in installed.items():
            if module is None:
                sys.modules.pop(name, None)
            else:
                sys.modules[name] = module


def replay_action(case, resolve, completion, covers_assignment):
    now = datetime(2026, 10, 1, tzinfo=timezone.utc)
    source = SimpleNamespace(
        pk=2, conversation_id=10, reply_to_id=case.get("reply_id", 1),
        sender_key=case.get("sender", "alice"), ingest_seq=2, occurred_at=now,
    )
    target = {
        "message_id": 1, "conversation_id": 10, "sender_key": "alice",
        "sender_name": "Alice", "action": case["action"],
        "occurred_at": now - timedelta(hours=1),
    }
    actions = {"assignment": target}
    for ref, fields in case.get("alternatives", {}).items():
        actions[ref] = {**target, **fields}
    proposals = case.get("proposals", [{
        "quote": case["quote"], "ref": case.get("ref", "assignment"),
        "state": case.get("state", "done"),
    }])
    rows = resolve(
        [{"seq": 2, "link": "speaker", **proposal} for proposal in proposals],
        [source], [source], [case.get("role", "matter")],
        lambda _: [case["body"]], actions,
    )
    if covers_assignment:
        prior = case.get("prior_steps", [])
        event = SimpleNamespace(status_resolution={
            "step_evidence": {"origin_id": 1, "steps": prior},
        })
        eligible = []
        for row in rows:
            if row["state"] not in ("done", "cancelled"):
                continue
            kind = "complete" if row["state"] == "done" else "cancel"
            assignment = actions[row["reference"]]
            clause = completion.evidence_clause(
                [case["body"]], kind, row["quote"],
                action=assignment["action"],
            )
            if clause and covers_assignment(
                event, SimpleNamespace(**assignment),
                SimpleNamespace(kind=kind, clause=clause),
            ):
                eligible.append(row)
        rows = eligible
    return {
        (row["reference"], row["sender_key"], row["state"])
        for row in rows if row["state"] in ("done", "cancelled")
    }


def evaluate(cases, read=None):
    if read is None:
        import django

        django.setup()
        from chat_analysis import completion_evidence as completion
        from chat_analysis.event_relevance import resolve_participant_evidence
        from chat_analysis.event_resolution import _covers_assignment

        gate = _covers_assignment
        resolve, modules = resolve_participant_evidence, {}
    else:
        completion, resolve, modules = load_rules(read)
        gate = getattr(modules.get("event_resolution"),
                       "_covers_assignment", None)
    outputs = []
    installed = {}
    for name, module in modules.items():
        qualified = f"chat_analysis.{name}"
        installed[qualified] = sys.modules.get(qualified)
        sys.modules[qualified] = module
    try:
        for case in cases:
            layer = case.get("layer", "action")
            if layer == "action":
                expected = (
                    {("assignment", "alice", case.get("state", "done"))}
                    if case["expected"] else set()
                )
                if "expected_targets" in case:
                    expected = set(map(tuple, case["expected_targets"]))
                actual = replay_action(case, resolve, completion, gate)
                verdict = (
                    "correct" if actual == expected
                    else "wrong_target" if actual and expected
                    else "false_positive" if actual else "unmatched"
                )
                outputs.append((case, layer, verdict, bool(actual)))
            elif completion is None:
                outputs.append((case, case["kind"], "unsupported", False))
            else:
                layer = case["kind"]
                actual = bool(completion.evidence_clause(
                    [case["body"]], case["kind"], case["quote"],
                ))
                verdict = (
                    "correct" if actual == case["expected"]
                    else "false_positive" if actual else "unmatched"
                )
                outputs.append((case, layer, verdict, actual))
    finally:
        for name, module in installed.items():
            if module is None:
                sys.modules.pop(name, None)
            else:
                sys.modules[name] = module
    result = summarize(outputs)
    result["production_compound_gate"] = gate is not None
    return result


def summarize(outputs):
    def count(rows, predicate):
        return sum(predicate(row) for row in rows)

    layers = {}
    for layer in sorted({row[1] for row in outputs}):
        rows = [row for row in outputs if row[1] == layer]
        comparable = [row for row in rows if row[2] != "unsupported"]
        by_verdict = Counter(row[2] for row in rows)
        positives = count(comparable, lambda row: bool(
            row[0].get("expected_targets", row[0]["expected"]),
        ))
        matches = count(comparable, lambda row: row[3])
        matched_correct = count(
            comparable, lambda row: row[3] and row[2] == "correct",
        )
        layers[layer] = {
            "samples": len(rows),
            "outcomes": dict(by_verdict),
            "correct": by_verdict["correct"],
            "errors": len(comparable) - by_verdict["correct"],
            "false_positive_rate": [
                by_verdict["false_positive"], len(comparable) - positives,
            ],
            "missed_positive_rate": [by_verdict["unmatched"], positives],
            "match_precision": [matched_correct, matches],
            "correct_match_coverage": [matched_correct, positives],
            "no_match": len(comparable) - matches,
        }
    return {
        "sample_count": len(outputs),
        "categories": dict(Counter(
            row[0].get("category", "original") for row in outputs
        )),
        "layers": layers,
        "failed_cases": {
            row[0]["id"]: row[2] for row in outputs if row[2] != "correct"
        },
        "not_measured": [
            "event target selection", "persisted personal/shared statuses",
            "database-backed identity", "history review and replay ordering",
        ],
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("fixture", nargs="?", type=Path, default=FIXTURE)
    group = parser.add_mutually_exclusive_group()
    group.add_argument("--revision")
    group.add_argument("--source-dir", type=Path)
    group.add_argument("--django", action="store_true")
    args = parser.parse_args()
    cases = json.loads(args.fixture.read_text())
    if len({case["id"] for case in cases}) != len(cases):
        parser.error("duplicate sample ids")
    revision = args.revision
    if revision:
        revision = subprocess.check_output(
            ["git", "rev-parse", "--verify", "--end-of-options",
             f"{revision}^{{tree}}"],
            cwd=ROOT, text=True,
        ).strip()
    source = None if args.django else sources(
        revision, args.source_dir or SOURCE,
    )
    result = evaluate(cases, source)
    result["source"] = revision or str(args.source_dir or "working tree")
    result["runtime"] = (
        "django-imports" if args.django else "isolated-rule-functions"
    )
    print(json.dumps(result, ensure_ascii=False, indent=2))
