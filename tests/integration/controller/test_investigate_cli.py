"""ow investigate on our own fixture project, with real pytest processes and no model."""

from pathlib import Path

import pytest

from orderwitness.cli import main
from orderwitness.controller.job import JobEnd, JobReport
from orderwitness.controller.steps import Actor
from orderwitness.tools.actions import ClaimLevel, StopReason
from tests.conftest import GuestInterpreter
from tests.integration.probe.test_search_cli import write_incident
from tests.integration.projects import POLLUTER, UNRELATED, VICTIM


def investigate_args(
    project: Path, incident: Path, ledger: Path, guest: GuestInterpreter, *extra: str
) -> list[str]:
    return [
        "investigate",
        f"--project={project}",
        f"--incident={incident}",
        f"--ledger={ledger}",
        "--unsandboxed-local",
        f"--python={guest.python}",
        *extra,
    ]


def test_a_clear_env_key_polluter_is_claimed_by_the_fixed_policy_with_no_model(
    env_polluter: Path, guest: GuestInterpreter, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    incident = write_incident(tmp_path / "incident.json", [UNRELATED, POLLUTER, VICTIM])
    ledger = tmp_path / "runs" / "ledger.db"
    report_path = tmp_path / "job.json"
    args = investigate_args(env_polluter, incident, ledger, guest)
    assert main([*args, f"--json={report_path}"]) == 0
    out = capsys.readouterr().out
    assert "job submitted a mechanism claim, by the fixed policy" in out
    assert f"  polluter: {POLLUTER}" in out
    assert "  handle:   env:OW_FEATURE_FLAG" in out
    assert "  model:    none; the fixed policy only" in out
    assert "decisions: 0 paid, 0 from the record; probes: 4 paid, 0 from the record" in out
    assert "ow freeze --incident" in out
    report = JobReport.model_validate_json(report_path.read_text())
    assert (report.end, report.decided_by) == (JobEnd.SUBMITTED, Actor.POLICY)
    assert report.submission is not None
    assert report.submission.claim_level is ClaimLevel.MECHANISM
    assert len(report.steps) == 5

    assert main([*args, "--replay"]) == 0
    replayed = capsys.readouterr().out
    assert "(run before; replayed from its receipts)" in replayed
    assert "probes: 0 paid, 4 from the record" in replayed


def test_an_order_that_does_not_reproduce_closes_the_job(
    env_polluter: Path, guest: GuestInterpreter, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    incident = write_incident(tmp_path / "incident.json", [UNRELATED, VICTIM])
    report_path = tmp_path / "job.json"
    args = investigate_args(env_polluter, incident, tmp_path / "ledger.db", guest)
    assert main([*args, f"--json={report_path}"]) == 1
    assert "job closed: inconclusive (not_reproducible)" in capsys.readouterr().out
    report = JobReport.model_validate_json(report_path.read_text())
    assert report.stop is StopReason.NOT_REPRODUCIBLE
    assert len(report.steps) == 3


@pytest.mark.parametrize(
    ("extra", "says"),
    [
        (["--model=qwen2.5-coder-1.5b-instruct"], "--model needs --weights"),
        (["--weights=model.gguf"], "--weights needs --model"),
        (["--candidate=candidate.json"], "--candidate needs --container"),
    ],
)
def test_contradictory_options_are_refused_before_anything_runs(
    env_polluter: Path,
    guest: GuestInterpreter,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    extra: list[str],
    says: str,
) -> None:
    incident = write_incident(tmp_path / "incident.json", [UNRELATED, POLLUTER, VICTIM])
    ledger = tmp_path / "ledger.db"
    assert main([*investigate_args(env_polluter, incident, ledger, guest), *extra]) == 2
    assert says in capsys.readouterr().err
    assert not ledger.exists()


def test_weights_that_are_not_the_pinned_file_are_refused(
    env_polluter: Path, guest: GuestInterpreter, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    incident = write_incident(tmp_path / "incident.json", [UNRELATED, POLLUTER, VICTIM])
    weights = tmp_path / "model.gguf"
    weights.write_bytes(b"GGUF not the pinned file")
    args = investigate_args(
        env_polluter,
        incident,
        tmp_path / "ledger.db",
        guest,
        "--model=qwen2.5-coder-1.5b-instruct",
        f"--weights={weights}",
    )
    assert main(args) == 2
    assert "has 24 bytes; the pin says 1117320768" in capsys.readouterr().err


def test_replaying_a_job_the_ledger_never_ran_is_refused(
    env_polluter: Path, guest: GuestInterpreter, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    incident = write_incident(tmp_path / "incident.json", [UNRELATED, POLLUTER, VICTIM])
    args = investigate_args(env_polluter, incident, tmp_path / "ledger.db", guest, "--replay")
    assert main(args) == 2
    assert "no such job to replay" in capsys.readouterr().err
