"""Published results must stay checkable: verdicts and bundles verify, names never collide."""

import json
import shutil
import subprocess
from collections import Counter
from pathlib import Path
from typing import Any

import pytest

from orderwitness.bundle.manifest import load_bundle
from orderwitness.bundle.replay import ReplayReport, ReplayStatus
from orderwitness.controller.job import JobReport
from orderwitness.curation.ipflakies import ScreeningSample
from orderwitness.curation.screening import ScreeningStatus, read_records, summary
from orderwitness.models import Verdict
from orderwitness.models.candidate import Candidate
from orderwitness.models.enums import ProbeResult
from orderwitness.models.incident import IncidentManifest
from orderwitness.probe.confirm import ConfirmationReport
from orderwitness.probe.mechanism import MechanismReport
from orderwitness.probe.search import SearchReport, Strategy
from orderwitness.probe.witness import Recipe, WitnessReport
from orderwitness.verifier.manifest import check_verdict
from orderwitness.verifier.signing import load_public_key

REPO = Path(__file__).resolve().parents[2]
SIGNED = REPO / "results" / "signed"
CANDIDATES = sorted(SIGNED.glob("*.candidate.json"))
EXPECTED_BY_ROLE = {"claim": Verdict.MECHANISM_SUPPORTED, "control": Verdict.ORDER_WITNESS_ONLY}


def test_every_candidate_has_exactly_one_verdict() -> None:
    verdicts = {p.name.removesuffix(".verdict.json") for p in SIGNED.glob("*.verdict.json")}
    assert {p.name.removesuffix(".candidate.json") for p in CANDIDATES} == verdicts
    assert CANDIDATES


@pytest.mark.parametrize("candidate_path", CANDIDATES, ids=lambda p: p.name.split(".")[0])
def test_published_verdict_is_authentic_and_matches_its_role(candidate_path: Path) -> None:
    public = load_public_key((SIGNED / "verifier.pub").read_bytes())
    candidate = Candidate.model_validate_json(candidate_path.read_bytes())
    verdict_path = candidate_path.with_name(
        candidate_path.name.replace(".candidate.json", ".verdict.json")
    )
    statement = check_verdict(verdict_path.read_text(), public, candidate=candidate).statement
    role = next(role for role in EXPECTED_BY_ROLE if f"-{role}-" in candidate_path.name)
    assert statement.verdict is EXPECTED_BY_ROLE[role]
    # File names write an attribute handle's MODULE:QUALNAME colon as "-".
    label = candidate.handle.name.replace(":", "-")
    assert candidate_path.name.endswith(f"-{label}.candidate.json")


def test_no_two_tracked_files_differ_only_by_case() -> None:
    git = shutil.which("git")
    if git is None:
        pytest.skip("git is not installed")
    listed = subprocess.run([git, "ls-files", "-z"], cwd=REPO, capture_output=True, check=False)
    if listed.returncode != 0 or not listed.stdout:
        pytest.skip("not a git checkout")
    names = listed.stdout.decode().split("\0")
    counts = Counter(name.casefold() for name in names if name)
    assert [name for name, count in counts.items() if count > 1] == []


BUNDLES = sorted(p for p in (REPO / "results" / "bundles").iterdir() if p.is_dir())


def test_every_signed_verdict_has_a_bundle() -> None:
    assert [b.name for b in BUNDLES] == [p.name.removesuffix(".candidate.json") for p in CANDIDATES]


@pytest.mark.parametrize("bundle_dir", BUNDLES, ids=lambda p: p.name)
def test_published_bundle_loads_and_its_replay_reproduced(bundle_dir: Path) -> None:
    public = load_public_key((SIGNED / "verifier.pub").read_bytes())
    bundle = load_bundle(bundle_dir / "manifest.json", trusted_key=public)
    signed_copy = SIGNED / f"{bundle_dir.name}.verdict.json"
    assert (bundle_dir / "verdict.json").read_bytes() == signed_copy.read_bytes()
    replay = ReplayReport.model_validate_json(
        bundle_dir.with_name(f"{bundle_dir.name}.replay.json").read_text()
    )
    assert replay.status is ReplayStatus.REPRODUCED
    assert replay.candidate_digest == bundle.signed.statement.candidate_digest
    assert replay.replayed_verdict is bundle.manifest.verdict


@pytest.mark.parametrize(
    "plain_path",
    sorted((REPO / "results" / "search").glob("*.json")),
    ids=lambda p: p.stem,
)
def test_published_searches_parse_and_ranked_never_costs_more(plain_path: Path) -> None:
    plain = SearchReport.model_validate_json(plain_path.read_text())
    ranked = SearchReport.model_validate_json(
        (REPO / "results" / "search-ranked" / plain_path.name).read_text()
    )
    assert plain.strategy is Strategy.DDMIN
    assert ranked.strategy is Strategy.RANKED
    assert ranked.polluter is not None
    assert ranked.polluter == plain.polluter
    assert len(ranked.probes) <= len(plain.probes)
    assert any(h.held for h in ranked.hypotheses)


SCREENING = REPO / "results" / "screening"


def test_the_published_screening_ledger_follows_its_sample() -> None:
    sample = ScreeningSample.model_validate_json((SCREENING / "sample.json").read_text())
    records = read_records(SCREENING / "records.jsonl")
    assert [r.position for r in records] == list(range(len(records)))
    for record in records:
        expected = sample.order[record.position]
        assert (record.url, record.revision) == (expected.url, expected.revision)
        assert {p.victim for p in record.pairs} <= {p.victim for p in expected.pairs}
    counts = {k: v for k, v in summary(sample, records).items() if v}
    assert counts == {
        "sampled": 155,
        "screened": 60,
        "source_unavailable": 2,
        "unsupported_python": 8,
        "build_failed": 3,
        "collection_failed": 3,
        "pair_not_collected": 1,
        "victim_fails_alone": 2,
        "invalid_run": 5,
        "not_confirmed": 9,
        "reproduced": 27,
    }


def test_every_reproduced_repository_has_a_confirmed_incident() -> None:
    records = read_records(SCREENING / "records.jsonl")
    reproduced = {r.url for r in records if r.status is ScreeningStatus.REPRODUCED}
    incidents = {
        IncidentManifest.model_validate_json(p.read_text()).repository
        for p in (REPO / "benchmark" / "public").glob("*.json")
    }
    assert {url.rstrip("/") for url in reproduced} <= incidents
    for report in sorted((SCREENING / "confirmations").glob("*.json")):
        assert ConfirmationReport.model_validate_json(report.read_text()).confirmed


HELDOUT = REPO / "results" / "search-heldout"


HELDOUT_SEARCHES = sorted(HELDOUT.glob("*.ddmin.json"))


def _held_out_pair(plain_path: Path) -> tuple[SearchReport, SearchReport]:
    plain = SearchReport.model_validate_json(plain_path.read_text())
    ranked = SearchReport.model_validate_json(
        plain_path.with_name(plain_path.name.replace(".ddmin.", ".ranked.")).read_text()
    )
    return plain, ranked


def _witness_for(plain_path: Path, strategy: str, polluter: str) -> WitnessReport:
    # One witness when both strategies named the same polluter, else one per strategy.
    incident = plain_path.name.removesuffix(".ddmin.json")
    shared = HELDOUT / f"{incident}.witness.json"
    path = shared if shared.is_file() else HELDOUT / f"{incident}.witness-{strategy}.json"
    witness = WitnessReport.model_validate_json(path.read_text())
    assert witness.polluter == polluter
    return witness


@pytest.mark.parametrize("plain_path", HELDOUT_SEARCHES, ids=lambda p: p.name.split(".ddmin")[0])
def test_held_out_searches_name_witnessed_recorded_polluters(plain_path: Path) -> None:
    plain, ranked = _held_out_pair(plain_path)
    assert (plain.strategy, ranked.strategy) == (Strategy.DDMIN, Strategy.RANKED)
    incident = plain_path.name.removesuffix(".ddmin.json")
    manifest = IncidentManifest.model_validate_json(
        (REPO / "benchmark" / "public" / f"{incident}.json").read_text()
    )
    sample = ScreeningSample.model_validate_json((SCREENING / "sample.json").read_text())
    recorded = {
        polluter
        for repository in sample.order
        if repository.url.rstrip("/") == manifest.repository
        for pair in repository.pairs
        if pair.victim == manifest.victim
        for polluter in pair.polluters
    }
    for strategy, report in (("ddmin", plain), ("ranked", ranked)):
        assert report.victim == manifest.victim
        assert report.polluter is not None
        assert report.polluter in recorded
        assert _witness_for(plain_path, strategy, report.polluter).established


def test_held_out_ranked_search_tally_is_published_as_measured() -> None:
    # Fewer replays than plain narrowing is a win; a change to any published search changes this.
    tally: Counter[str] = Counter()
    for plain_path in HELDOUT_SEARCHES:
        plain, ranked = _held_out_pair(plain_path)
        difference = len(plain.probes) - len(ranked.probes)
        tally["win" if difference > 0 else "loss" if difference < 0 else "tie"] += 1
    assert tally == {"win": 8, "tie": 19, "loss": 1}


def test_the_held_out_single_key_check_stays_a_partial_verdict() -> None:
    report = MechanismReport.model_validate_json(
        (HELDOUT / "wcraas_common-env.verify-host.json").read_text()
    )
    assert report.verdict is Verdict.ORDER_WITNESS_ONLY
    assert report.holds(Recipe.TRANSFER)
    assert not report.holds(Recipe.RESTORE)


ATTR_HELDOUT = REPO / "results" / "attribute-handles" / "heldout"


def test_held_out_attribute_checks_match_what_was_declared() -> None:
    def report(name: str) -> MechanismReport:
        return MechanismReport.model_validate_json((ATTR_HELDOUT / name).read_text())

    for name in ("terrascan-failures.json-output", "pyMeterBus-debug.debug-flag"):
        assert report(f"{name}.verify.json").verdict is Verdict.MECHANISM_SUPPORTED
    near_miss = report("epsagon-python-disable.disable-patch-env.verify.json")
    assert near_miss.verdict is Verdict.ORDER_WITNESS_ONLY
    assert not near_miss.holds(Recipe.RESTORE)
    assert not near_miss.holds(Recipe.TRANSFER)
    outside = report("coinbase-commerce-python-resource-map.resource-map.verify.json")
    assert outside.verdict is Verdict.ORDER_WITNESS_ONLY
    for recipe in (Recipe.RESTORE, Recipe.TRANSFER):
        assert set(outside.results(recipe)) == {ProbeResult.INVALID}
    assert (ATTR_HELDOUT / "DECLARED.md").read_text().startswith("Declared 2026-12-08T03:04:15Z")


def test_the_fourth_batch_attribute_checks_match_what_was_declared() -> None:
    def report(name: str) -> MechanismReport:
        return MechanismReport.model_validate_json((ATTR_HELDOUT / name).read_text())

    claim = report("crom-auto-id.auto-id-type.verify.json")
    assert claim.verdict is Verdict.MECHANISM_SUPPORTED
    near_miss = report("crom-auto-id.auto-assign-id.verify.json")
    assert near_miss.verdict is Verdict.ORDER_WITNESS_ONLY
    assert not near_miss.holds(Recipe.RESTORE)
    assert not near_miss.holds(Recipe.TRANSFER)
    declared = (ATTR_HELDOUT / "DECLARED-batch-4.md").read_text()
    assert declared.startswith("Declared 2026-12-08T10:40:44Z")


def test_the_sixth_batch_environment_checks_match_what_was_declared() -> None:
    def report(name: str) -> MechanismReport:
        return MechanismReport.model_validate_json((ATTR_HELDOUT / name).read_text())

    assert report("clashogram-lang.lang.verify.json").verdict is Verdict.MECHANISM_SUPPORTED
    near_miss = report("clashogram-lang.language.verify.json")
    assert near_miss.verdict is Verdict.ORDER_WITNESS_ONLY
    assert not near_miss.holds(Recipe.RESTORE)
    assert not near_miss.holds(Recipe.TRANSFER)
    declared = (ATTR_HELDOUT / "DECLARED-batch-6.md").read_text()
    assert declared.startswith("Declared 2026-12-09T04:11:19Z")


def test_published_reproduction_runs_cover_published_bundles_and_name_no_one() -> None:
    # A run covers the bundles published when it ran; bundles added later appear in later runs.
    bundles = {p.name for p in (REPO / "results" / "bundles").iterdir() if p.is_dir()}
    for path in sorted((REPO / "results" / "reproduction").glob("*.json")):
        summary = json.loads(path.read_text())
        assert {b["bundle"] for b in summary["bundles"]} <= bundles
        assert summary["reproduced"] == sum(b["status"] == "reproduced" for b in summary["bundles"])
        assert set(summary["machine"]) == {"system", "machine", "python", "engine"}
        hosted = summary.get("hosted_run")
        if hosted is not None:
            assert hosted["run"].startswith(
                "https://github.com/professor3333/OrderWitness/actions/runs/"
            )
            assert len(hosted["commit"]) == 40


JOB_LOOP = REPO / "results" / "job-loop"
JOB_LOOP_SEARCH = REPO / "results" / "job-loop-search"
JOB_RESULTS = {
    # Mechanism, order-witness and closed jobs per arm, and the decisions each arm paid for.
    JOB_LOOP: ({"fixed": (2, 2, 9), "model": (2, 2, 9)}, {"fixed": 0, "model": 25}),
    JOB_LOOP_SEARCH: ({"fixed": (3, 10, 0), "model": (2, 11, 0)}, {"fixed": 0, "model": 6}),
}


def _jobs(results: Path) -> list[dict[str, Any]]:
    jobs: list[dict[str, Any]] = json.loads((results / "jobs.json").read_text())["jobs"]
    return jobs


def _job_report(results: Path, arm: str, incident: str) -> JobReport:
    return JobReport.model_validate_json((results / arm / f"{incident}.json").read_text())


def _ranked_polluter(incident: str) -> str:
    """The polluter the published ranked search narrowed this incident to."""
    path = HELDOUT / f"{incident}.ranked.json"
    if not path.is_file():
        path = REPO / "results" / "search-ranked" / f"{incident}.json"
    report = SearchReport.model_validate_json(path.read_text())
    assert report.polluter is not None
    return report.polluter


@pytest.mark.parametrize("results", list(JOB_RESULTS), ids=lambda p: p.name)
def test_the_job_loop_results_are_published_as_measured(results: Path) -> None:
    recipes = {
        (source["repository"].rstrip("/"), source["revision"]): source["tree"]["sha256"]
        for source in (json.loads(p.read_text()) for p in (REPO / "recipes").glob("*/source.json"))
    }
    tally: Counter[tuple[str, str]] = Counter()
    decisions: Counter[str] = Counter()
    for job in _jobs(results):
        report = _job_report(results, job["arm"], job["incident"])
        manifest = IncidentManifest.model_validate_json(
            (REPO / "benchmark" / "public" / f"{job['incident']}.json").read_text()
        )
        assert (report.run_id, report.policy_hash, report.model_id) == (
            job["run_id"],
            job["policy_hash"],
            job["model"],
        )
        assert job["source_tree"] == recipes[(manifest.repository.rstrip("/"), manifest.revision)]
        assert (job["exit"] == 0) is (report.submission is not None)
        if report.submission is not None:
            assert report.submission.victim == manifest.victim
        level = "closed" if report.submission is None else report.submission.claim_level.value
        tally[job["arm"], level] += 1
        decisions[job["arm"]] += report.spent.decisions
    claims, paid = JOB_RESULTS[results]
    for arm, expected in claims.items():
        levels = ("mechanism", "order_witness", "closed")
        assert tuple(tally[arm, level] for level in levels) == expected
    assert decisions == paid


def test_the_searching_job_loop_narrows_to_the_ranked_search_polluter() -> None:
    for job in _jobs(JOB_LOOP_SEARCH):
        report = _job_report(JOB_LOOP_SEARCH, job["arm"], job["incident"])
        assert report.submission is not None
        assert report.submission.polluter == _ranked_polluter(job["incident"])
        assert report.references_held


@pytest.mark.parametrize(
    "candidate_path",
    sorted(
        path for results in JOB_RESULTS for path in (results / "signed").glob("*.candidate.json")
    ),
    ids=lambda p: f"{p.parents[1].name}-{p.name.split('.')[0]}",
)
def test_the_job_loop_mechanism_claims_were_verified_and_signed(candidate_path: Path) -> None:
    results = candidate_path.parents[1]
    public = load_public_key((SIGNED / "verifier.pub").read_bytes())
    candidate = Candidate.model_validate_json(candidate_path.read_bytes())
    verdict_path = candidate_path.with_name(
        candidate_path.name.replace(".candidate.json", ".verdict.json")
    )
    statement = check_verdict(verdict_path.read_text(), public, candidate=candidate).statement
    assert statement.verdict is Verdict.MECHANISM_SUPPORTED
    incident = candidate_path.name.removesuffix(".candidate.json")
    report = _job_report(results, "fixed", incident)
    job = next(j for j in _jobs(results) if (j["arm"], j["incident"]) == ("fixed", incident))
    assert report.submission is not None
    assert (report.submission.polluter, report.submission.handle) == (
        candidate.polluter,
        candidate.handle,
    )
    assert (candidate.image, candidate.project_tree) == (job["image"], job["source_tree"])


def test_every_mechanism_the_fixed_searching_policy_claimed_was_signed() -> None:
    claimed = {
        job["incident"]
        for job in _jobs(JOB_LOOP_SEARCH)
        if (report := _job_report(JOB_LOOP_SEARCH, job["arm"], job["incident"])).submission
        and report.submission.handle is not None
        and job["arm"] == "fixed"
    }
    signed = {
        path.name.removesuffix(".candidate.json")
        for path in (JOB_LOOP_SEARCH / "signed").glob("*.candidate.json")
    }
    assert claimed == signed
