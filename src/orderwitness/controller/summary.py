"""What a person reads at the end of a job: the claim or the verdict, every step, the cost."""

from __future__ import annotations

from orderwitness.controller.job import JobEnd, JobReport
from orderwitness.controller.steps import Actor
from orderwitness.tools.actions import ClaimLevel

_ACTORS = {Actor.POLICY: "the fixed policy", Actor.MODEL: "the model"}
_CLAIMS = {ClaimLevel.MECHANISM: "a mechanism", ClaimLevel.ORDER_WITNESS: "an order witness"}


def summarize(report: JobReport) -> str:
    lines = [_headline(report)]
    submission = report.submission
    if submission is not None:
        lines += [f"  polluter: {submission.polluter}", f"  victim:   {submission.victim}"]
        if submission.handle is not None:
            lines.append(f"  handle:   {submission.handle}")
    resumed = " (run before; replayed from its receipts)" if report.resumed else ""
    lines.append(f"  run:      {report.run_id}{resumed}")
    lines.append(f"  model:    {report.model_id or 'none; the fixed policy only'}")
    lines.append("  steps:")
    lines += [f"    {step}" for step in report.steps]
    lines.append(
        f"  decisions: {report.decisions_paid} paid, {report.decisions_reused} from the record;"
        f" probes: {report.probes_paid} paid, {report.probes_reused} from the record"
    )
    spent, limits = report.spent, report.limits
    lines.append(
        f"  spent:    {spent.executions} of {limits.executions} replays,"
        f" {spent.decisions} of {limits.decisions} decisions,"
        f" {spent.input_tokens} of {limits.input_tokens} input"
        f" and {spent.output_tokens} of {limits.output_tokens} output tokens"
    )
    return "\n".join(lines)


def _headline(report: JobReport) -> str:
    submission = report.submission
    if report.end is JobEnd.CLOSED or submission is None:
        verdict = "unknown" if report.verdict is None else report.verdict.value
        reason = "" if report.stop is None else f" ({report.stop.value})"
        return f"job closed: {verdict}{reason}"
    claim = _CLAIMS[submission.claim_level]
    who = "" if report.decided_by is None else f", by {_ACTORS[report.decided_by]}"
    stopped = "" if report.stop is None else f" after the search stopped ({report.stop.value})"
    return f"job submitted {claim} claim{who}{stopped}; it waits for the independent verifier"
