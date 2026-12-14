"""Command-line entry point for the ``ow`` tool."""

from __future__ import annotations

import argparse
import os
import sqlite3
import sys
from collections.abc import Callable, Sequence
from pathlib import Path

from pydantic import ValidationError

from orderwitness import __version__
from orderwitness.bundle.manifest import (
    MANIFEST_FILE,
    Bundle,
    BundleError,
    export_bundle,
    load_bundle,
)
from orderwitness.bundle.replay import ReplayReport, ReplayStatus, replay_bundle, replay_runner
from orderwitness.bundle.review import Decision, append_review, disposition, read_reviews
from orderwitness.console import (
    EXIT_INFRASTRUCTURE,
    EXIT_NEGATIVE,
    EXIT_OK,
    EXIT_USAGE,
    InputError,
    describe,
)
from orderwitness.context.rank import TIER_LABELS, RankedTest, rank_predecessors
from orderwitness.controller.job import JobEnd, JobReport, JobStores, investigate
from orderwitness.controller.summary import summarize
from orderwitness.ledger.errors import LedgerError
from orderwitness.ledger.metered import MeteredSearch, ReceiptStore, metered_search
from orderwitness.ledger.records import digest
from orderwitness.ledger.store import Ledger
from orderwitness.model_smoke import describe as describe_smoke
from orderwitness.model_smoke import smoke_local_model
from orderwitness.models.candidate import Candidate
from orderwitness.models.enums import ProbeResult, Verdict
from orderwitness.models.handle import StateHandle
from orderwitness.models.incident import IncidentManifest, Workspace
from orderwitness.models.signature import FailureSignature
from orderwitness.probe.confirm import ConfirmationReport, confirm_incident
from orderwitness.probe.mechanism import MechanismReport, verify_mechanism
from orderwitness.probe.search import (
    DEFAULT_BUDGET,
    Probe,
    SearchReport,
    SearchStatus,
    Strategy,
    search_polluter,
)
from orderwitness.probe.witness import (
    TRIALS_PER_ARM,
    Recipe,
    Trial,
    WitnessReport,
    check_order_witness,
)
from orderwitness.providers.base import Provider
from orderwitness.providers.llama_server import LlamaServer, ServerMismatchError, ServerStartError
from orderwitness.providers.pins import PINS, QWEN_CODER_1_5B, WeightsError
from orderwitness.providers.recorded import RecordedOnly
from orderwitness.sandbox import ContainerRunner, ContainerRunnerError, LocalRunner
from orderwitness.tree import tree_digest
from orderwitness.verifier.manifest import VerdictRejectedError, check_verdict
from orderwitness.verifier.signing import key_id, load_public_key

_EXIT_HELP = (
    "Exit status 2 means the input was rejected and 3 means the replay infrastructure failed."
)
_CHOOSE_ISOLATION = (
    "choose how replays run. --container IMAGE runs each replay in an isolated "
    "container built from IMAGE. --unsandboxed-local runs them on this machine with your user, "
    "files and network, for trusted projects only."
)

AnyRunner = ContainerRunner | LocalRunner


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="ow",
        description=(
            "Explain an order-dependent pytest failure: find the earlier test that "
            "changed shared state and verify the mechanism with controlled replays."
        ),
    )
    parser.add_argument("--version", action="version", version=f"%(prog)s {__version__}")
    commands = parser.add_subparsers(dest="command", metavar="COMMAND")
    _add_collect_parser(commands)
    _add_confirm_parser(commands)
    _add_search_parser(commands)
    _add_investigate_parser(commands)
    _add_witness_parser(commands)
    _add_verify_parser(commands)
    _add_freeze_parser(commands)
    _add_check_parser(commands)
    _add_export_parser(commands)
    _add_replay_parser(commands)
    _add_review_parser(commands)
    _add_model_smoke_parser(commands)
    return parser


def _add_isolation_args(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--project", type=Path, required=True, help="project root to replay")
    parser.add_argument(
        "--python",
        help=(
            "the project's interpreter, with pytest: a host path with --unsandboxed-local, "
            "or a command inside the image with --container (default: python)"
        ),
    )
    isolation = parser.add_mutually_exclusive_group()
    isolation.add_argument(
        "--container", metavar="IMAGE", help="run each replay in an isolated container"
    )
    isolation.add_argument(
        "--unsandboxed-local",
        action="store_true",
        help="run replays on this machine without isolation (trusted projects only)",
    )


def _add_trial_args(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--incident", type=Path, required=True, help="incident manifest (JSON)")
    parser.add_argument("--seed", type=int, default=301, help="schedule seed (default: 301)")
    parser.add_argument("--trials", type=int, default=TRIALS_PER_ARM, help=argparse.SUPPRESS)
    parser.add_argument("--json", type=Path, help="also write the full report to this file")


def _add_collect_parser(commands: argparse._SubParsersAction[argparse.ArgumentParser]) -> None:
    collect = commands.add_parser(
        "collect",
        help="list a project's node IDs in pytest's natural order without running tests",
        description=(
            "Collect node IDs inside the chosen runner and print one per line. Exit status 0 "
            "means collection was complete and 1 means it had errors or found no tests. "
            + _EXIT_HELP
        ),
    )
    _add_isolation_args(collect)
    collect.add_argument("paths", nargs="*", help="project-relative paths to collect")


def _add_confirm_parser(commands: argparse._SubParsersAction[argparse.ArgumentParser]) -> None:
    confirm = commands.add_parser(
        "confirm",
        help="check that the victim passes alone and the captured order fails",
        description=(
            f"Replay the victim alone and the incident's full captured order, {TRIALS_PER_ARM} "
            "fresh trials each in a seeded order. Exit status 0 means the incident is "
            "confirmed and 1 means it is not. " + _EXIT_HELP
        ),
    )
    _add_isolation_args(confirm)
    _add_trial_args(confirm)


def _add_search_parser(commands: argparse._SubParsersAction[argparse.ArgumentParser]) -> None:
    search = commands.add_parser(
        "search",
        help="find the earlier test in the captured order that breaks the victim",
        description=(
            "Replay the captured order and the victim alone, then narrow the predecessors with "
            "order-preserving delta debugging until the failing prefix is 1-minimal. Each probe is "
            "one fresh replay. Exit status 0 means a single polluter was found and 1 means an "
            "interaction, an exhausted budget or an incident that does not reproduce. " + _EXIT_HELP
        ),
    )
    _add_isolation_args(search)
    search.add_argument("--incident", type=Path, required=True, help="incident manifest (JSON)")
    search.add_argument(
        "--budget",
        type=int,
        default=DEFAULT_BUDGET,
        help=f"maximum replays, including the two opening probes (default: {DEFAULT_BUDGET})",
    )
    search.add_argument(
        "--strategy",
        choices=[s.value for s in Strategy],
        default=Strategy.DDMIN.value,
        help=(
            "ddmin narrows the whole prefix; ranked first tests the predecessors that a static "
            "reading of the source says write shared state (default: ddmin)"
        ),
    )
    search.add_argument(
        "--ledger",
        type=Path,
        help=(
            "run the search as a job in this SQLite ledger: every replay is reserved before it "
            "starts and its receipt is kept next to the ledger, so the same search run again "
            "resumes and reuses what was already paid for"
        ),
    )
    search.add_argument("--json", type=Path, help="also write the full report to this file")


def _add_investigate_parser(
    commands: argparse._SubParsersAction[argparse.ArgumentParser],
) -> None:
    investigate = commands.add_parser(
        "investigate",
        help="find the polluter, then the state that explains it, one paid step at a time",
        description=(
            "Run one incident as a job in a ledger. The victim alone and the captured order are "
            "checked first, then the order is narrowed to one polluter as ranked search does. On "
            "that pair, the environment keys the polluter writes are restored one at a time, in "
            "ranked order; when it writes several, a pinned local model, if given, chooses which "
            "to restore instead. Every replay and model call is reserved in the ledger before it "
            "starts, so the same job run again resumes. "
            "Exit status 0 means a claim was frozen for the independent verifier and 1 means "
            "the job closed without one. " + _EXIT_HELP
        ),
    )
    _add_isolation_args(investigate)
    investigate.add_argument(
        "--incident", type=Path, required=True, help="incident manifest (JSON)"
    )
    investigate.add_argument(
        "--ledger",
        type=Path,
        required=True,
        help="the job's SQLite ledger; receipts and replies are kept in directories beside it",
    )
    investigate.add_argument(
        "--model",
        choices=sorted(PINS),
        help="ask this pinned local model which of several handles to restore (default: none)",
    )
    investigate.add_argument(
        "--weights", type=Path, help="the model's GGUF file, downloaded by you"
    )
    investigate.add_argument(
        "--server", default="llama-server", help="the llama.cpp server (default: llama-server)"
    )
    investigate.add_argument("--server-log", type=Path, help="keep the server's log in this file")
    investigate.add_argument(
        "--replay",
        action="store_true",
        help=(
            "show a job again from its ledger alone: nothing runs, nothing is spent, and no "
            "model weights are needed"
        ),
    )
    investigate.add_argument(
        "--candidate",
        type=Path,
        help="for a mechanism claim, write the candidate the independent verifier takes",
    )
    investigate.add_argument("--json", type=Path, help="also write the full report to this file")


def _add_witness_parser(commands: argparse._SubParsersAction[argparse.ArgumentParser]) -> None:
    witness = commands.add_parser(
        "witness",
        help="check whether a polluter reproducibly breaks the incident's victim",
        description=(
            "Run the victim alone and after the polluter, in fresh processes, "
            f"{TRIALS_PER_ARM} trials each in a seeded order. Exit status 0 means the order "
            "witness is established and 1 means it is not. " + _EXIT_HELP
        ),
    )
    _add_isolation_args(witness)
    _add_trial_args(witness)
    witness.add_argument("--polluter", required=True, help="node ID of the suspected polluter")


def _add_verify_parser(commands: argparse._SubParsersAction[argparse.ArgumentParser]) -> None:
    verify = commands.add_parser(
        "verify",
        help="check whether one shared value is why the polluter breaks the victim",
        description=(
            "Run five arms, three fresh trials each in a seeded order: victim alone, polluter "
            "then victim, restore of the handle, a sham restore of an untouched placebo key, and "
            "a transfer of a fresh donor's captured state into a clean victim. Exit status 0 "
            "means the mechanism is supported and 1 means it is not. " + _EXIT_HELP
        ),
    )
    _add_isolation_args(verify)
    _add_trial_args(verify)
    verify.add_argument("--polluter", required=True, help="node ID of the polluter")
    verify.add_argument(
        "--handle", required=True, help="shared state to test: env:NAME or attr:MODULE:QUALNAME"
    )


def _add_freeze_parser(commands: argparse._SubParsersAction[argparse.ArgumentParser]) -> None:
    freeze = commands.add_parser(
        "freeze",
        help="freeze a candidate for the independent verifier",
        description=(
            "Pin a claim (incident, polluter, handle) to the project's tree digest and the "
            "content-addressed ID of the container image, and write it as JSON. Only "
            "ow-verifier can turn a candidate into a verdict. " + _EXIT_HELP
        ),
    )
    freeze.add_argument("--project", type=Path, required=True, help="project root to replay")
    freeze.add_argument("--incident", type=Path, required=True, help="incident manifest (JSON)")
    freeze.add_argument("--polluter", required=True, help="node ID of the polluter")
    freeze.add_argument(
        "--handle", required=True, help="shared state to claim: env:NAME or attr:MODULE:QUALNAME"
    )
    freeze.add_argument(
        "--container", required=True, metavar="IMAGE", help="guest image the verifier must use"
    )
    freeze.add_argument("--out", type=Path, required=True, help="where to write the candidate")


def _add_check_parser(commands: argparse._SubParsersAction[argparse.ArgumentParser]) -> None:
    check = commands.add_parser(
        "check",
        help="check that a verdict was signed by the verifier and not modified",
        description=(
            "Verify a signed verdict with the verifier's public key alone. Exit status 0 means "
            "the verdict is authentic, whatever it says, and 1 means it was rejected: a "
            "different key, an edited field, a malformed document, or a different candidate "
            "than --candidate. " + _EXIT_HELP
        ),
    )
    check.add_argument("--verdict", type=Path, required=True, help="signed verdict (JSON)")
    check.add_argument(
        "--public-key", type=Path, required=True, help="the verifier's public key (PEM)"
    )
    check.add_argument("--candidate", type=Path, help="also require this exact candidate")


def _add_export_parser(commands: argparse._SubParsersAction[argparse.ArgumentParser]) -> None:
    export = commands.add_parser(
        "export",
        help="package a signed verdict as a bundle to review and replay offline",
        description=(
            "Write a bundle directory: the signed verdict, its candidate, the verifier's public "
            "key, a Markdown report and a manifest with every file's digest and the replay "
            "recipe. The verdict must check against the key. " + _EXIT_HELP
        ),
    )
    export.add_argument("--verdict", type=Path, required=True, help="signed verdict (JSON)")
    export.add_argument(
        "--public-key", type=Path, required=True, help="the verifier's public key (PEM)"
    )
    export.add_argument("--out", type=Path, required=True, help="new bundle directory")


def _add_replay_parser(commands: argparse._SubParsersAction[argparse.ArgumentParser]) -> None:
    replay = commands.add_parser(
        "replay",
        help="re-run a bundle's arms offline and compare with its signed verdict",
        description=(
            "Check the bundle's integrity and signature, confirm the project is the source tree "
            "the verdict is about, then repeat all five arms in fresh containers. Exit status 0 "
            "means the signed verdict was reproduced and 1 means it was not, or the project "
            "does not match. " + _EXIT_HELP
        ),
    )
    replay.add_argument("manifest", type=Path, help="the bundle's manifest.json")
    replay.add_argument("--project", type=Path, required=True, help="project root to replay")
    replay.add_argument(
        "--public-key",
        type=Path,
        help="require the verdict to be signed by this key (recommended)",
    )
    replay.add_argument(
        "--container",
        metavar="IMAGE",
        help="guest image to use instead of the verifier's, for example one rebuilt from a recipe",
    )
    replay.add_argument("--seed", type=int, help="schedule seed (default: the verdict's own)")
    replay.add_argument("--json", type=Path, help="also write the full replay report here")


def _add_review_parser(commands: argparse._SubParsersAction[argparse.ArgumentParser]) -> None:
    review = commands.add_parser(
        "review",
        help="record or show the owner's decision on a bundle",
        description=(
            "Append a decision to the bundle's review log, or show the log when no decision is "
            "given. Later decisions supersede earlier ones; nothing is rewritten. " + _EXIT_HELP
        ),
    )
    review.add_argument("bundle", type=Path, help="bundle directory")
    review.add_argument(
        "--decision", choices=["accepted", "rejected", "needs-more-evidence"], help="your decision"
    )
    review.add_argument("--reason", default="", help="why; required when rejecting")
    review.add_argument("--reviewer", help="optional name or role to record with the decision")
    review.add_argument("--public-key", type=Path, help="require this verifier key")


def _add_model_smoke_parser(
    commands: argparse._SubParsersAction[argparse.ArgumentParser],
) -> None:
    smoke = commands.add_parser(
        "model-smoke",
        help="ask a pinned local model fixed synthetic decisions and record how it did",
        description=(
            "Serve a pinned local model with llama.cpp on a private socket, ask it fixed "
            "synthetic decisions twice each through a throwaway ledger, and report how many "
            "replies the registry accepts, whether repeats agree, latency and server memory. "
            "Exit status 2 means the weights are not the pinned file and 3 means the model "
            "server failed."
        ),
    )
    smoke.add_argument(
        "--model",
        choices=sorted(PINS),
        default=QWEN_CODER_1_5B.name,
        help=f"which pinned model (default: {QWEN_CODER_1_5B.name})",
    )
    smoke.add_argument(
        "--weights", type=Path, required=True, help="the model's GGUF file, downloaded by you"
    )
    smoke.add_argument(
        "--server", default="llama-server", help="the llama.cpp server (default: llama-server)"
    )
    smoke.add_argument("--server-log", type=Path, help="keep the server's log in this file")
    smoke.add_argument("--json", type=Path, help="also write the full record to this file")


def main(argv: Sequence[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    handlers: dict[str, Callable[[argparse.Namespace], int]] = {
        "collect": _run_collect,
        "confirm": _run_confirm,
        "search": _run_search,
        "investigate": _run_investigate,
        "witness": _run_witness,
        "verify": _run_verify,
        "freeze": _run_freeze,
        "check": _run_check,
        "export": _run_export,
        "replay": _run_replay,
        "review": _run_review,
        "model-smoke": _run_model_smoke,
    }
    handler = handlers.get(args.command)
    if handler is None:
        parser.print_help()
        return EXIT_OK
    try:
        return handler(args)
    except InputError as error:
        print(f"ow {args.command}: {error}", file=sys.stderr)
        return EXIT_USAGE
    except ContainerRunnerError as error:
        print(f"ow {args.command}: replay infrastructure failed: {error}", file=sys.stderr)
        return EXIT_INFRASTRUCTURE
    except LedgerError as error:
        print(f"ow {args.command}: the ledger refused: {error} [{error.code}]", file=sys.stderr)
        return EXIT_USAGE


def _run_collect(args: argparse.Namespace) -> int:
    runner = _runner(args, hash_seed="0", disabled_plugins=(), environment={})
    try:
        result = runner.collect(args.project, args.paths)
    except ValueError as error:
        raise InputError(str(error)) from error
    for nodeid in result.nodeids:
        print(nodeid)
    for nodeid in result.collect_errors:
        print(f"ow collect: collection error in {nodeid}", file=sys.stderr)
    if not result.complete:
        print(f"ow collect: collection incomplete:\n{result.output_tail}", file=sys.stderr)
        return EXIT_NEGATIVE
    return EXIT_OK


def _run_confirm(args: argparse.Namespace) -> int:
    manifest = _load_incident(args.incident)
    runner = _runner(
        args,
        hash_seed=manifest.runner.hash_seed or "0",
        disabled_plugins=manifest.runner.disabled_plugins,
        environment=manifest.runner.environment,
        workspace=manifest.runner.workspace,
    )
    report = confirm_incident(
        runner, args.project, manifest, seed=args.seed, trials_per_arm=args.trials
    )
    _write_report(args.json, report)
    print(_confirm_summary(report))
    return EXIT_OK if report.confirmed else EXIT_NEGATIVE


def _run_search(args: argparse.Namespace) -> int:
    manifest = _load_incident(args.incident)
    if args.budget < 2:
        raise InputError("--budget must be at least 2")
    runner = _runner(
        args,
        hash_seed=manifest.runner.hash_seed or "0",
        disabled_plugins=manifest.runner.disabled_plugins,
        environment=manifest.runner.environment,
        workspace=manifest.runner.workspace,
    )
    ranking = None
    if args.strategy == Strategy.RANKED.value:
        ranking = rank_predecessors(args.project, manifest.order)
    metered = None
    if args.ledger is None:
        report = search_polluter(
            runner,
            args.project,
            manifest.order,
            manifest.signature,
            budget=args.budget,
            ranking=ranking,
        )
    else:
        metered = _metered_search(args, runner, manifest, ranking)
        report = metered.report
    _write_report(args.json, report)
    ledger_lines = [] if metered is None else _ledger_lines(metered, args.ledger)
    print(_search_summary(report, args.incident, ledger_lines))
    return EXIT_OK if report.status is SearchStatus.POLLUTER_FOUND else EXIT_NEGATIVE


def _metered_search(
    args: argparse.Namespace,
    runner: AnyRunner,
    manifest: IncidentManifest,
    ranking: Sequence[RankedTest] | None,
) -> MeteredSearch:
    path: Path = args.ledger
    image = _image_of(runner)
    with _open_ledger(path) as ledger:
        return metered_search(
            ledger,
            ReceiptStore(path.with_name(path.name + ".receipts")),
            runner,
            args.project,
            manifest,
            source_tree=tree_digest(args.project).sha256,
            image=image,
            budget=args.budget,
            ranking=ranking,
        )


def _image_of(runner: AnyRunner) -> str:
    """The image a job is bound to; a local runner is named by its interpreter's path."""
    if isinstance(runner, ContainerRunner):
        return runner.image_id()
    return "local:" + digest(os.path.abspath(runner.python))


def _open_ledger(path: Path) -> Ledger:
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        return Ledger.open(path)
    except (OSError, sqlite3.DatabaseError) as error:
        raise InputError(f"cannot open the ledger {path}: {error}") from error


def _run_investigate(args: argparse.Namespace) -> int:
    manifest = _load_incident(args.incident)
    if args.weights is not None and args.model is None:
        raise InputError("--weights needs --model")
    if args.model is not None and args.weights is None and not args.replay:
        raise InputError("--model needs --weights, unless the job is only replayed")
    if args.candidate is not None and args.container is None:
        raise InputError("--candidate needs --container: the verifier replays in containers")
    runner = _runner(
        args,
        hash_seed=manifest.runner.hash_seed or "0",
        disabled_plugins=manifest.runner.disabled_plugins,
        environment=manifest.runner.environment,
        workspace=manifest.runner.workspace,
    )
    image = _image_of(runner)
    tree = tree_digest(args.project).sha256
    ranking = rank_predecessors(args.project, manifest.order)

    def job(provider: Provider | None) -> JobReport:
        with _open_ledger(args.ledger) as ledger:
            return investigate(
                ledger,
                JobStores.beside(args.ledger),
                runner,
                manifest,
                args.project,
                source_tree=tree,
                image=image,
                ranking=ranking,
                provider=provider,
                replay=args.replay,
            )

    if args.model is None:
        report = job(None)
    elif args.replay:
        report = job(RecordedOnly(PINS[args.model].model_id))
    else:
        try:
            with LlamaServer(
                PINS[args.model], args.weights, command=(args.server,), log=args.server_log
            ) as provider:
                report = job(provider)
        except WeightsError as error:
            raise InputError(str(error)) from error
        except (ServerStartError, ServerMismatchError) as error:
            print(f"ow investigate: the model server failed: {error}", file=sys.stderr)
            return EXIT_INFRASTRUCTURE
    if args.json is not None:
        args.json.write_text(report.model_dump_json(indent=2) + "\n", encoding="utf-8")
    print(summarize(report))
    for line in _investigate_next(args, manifest, report, tree, image):
        print(line)
    return EXIT_OK if report.end is JobEnd.SUBMITTED else EXIT_NEGATIVE


def _investigate_next(
    args: argparse.Namespace,
    manifest: IncidentManifest,
    report: JobReport,
    tree: str,
    image: str,
) -> list[str]:
    submission = report.submission
    if submission is None:
        return []
    if submission.handle is None:
        return [
            "next: the independent verifier checks mechanism claims; check this pair with",
            f"  ow witness --incident {args.incident} --polluter {submission.polluter} ...",
        ]
    if args.candidate is None:
        return [
            "next: freeze it for the independent verifier with --candidate, or with",
            f"  ow freeze --incident {args.incident} --polluter {submission.polluter}"
            f" --handle {submission.handle} ...",
        ]
    try:
        candidate = Candidate(
            schema_version=1,
            incident=manifest,
            polluter=submission.polluter,
            handle=submission.handle,
            project_tree=tree,
            image=image,
        )
    except ValidationError as error:
        raise InputError(f"cannot freeze this candidate:\n{describe(error)}") from error
    args.candidate.write_text(candidate.model_dump_json(indent=2) + "\n", encoding="utf-8")
    return [
        f"froze candidate {candidate.digest()[:16]} in {args.candidate}",
        "next: have the independent verifier replay and sign it:",
        f"  ow-verifier verify --candidate {args.candidate} --project {args.project}"
        " --out verdict.json",
    ]


def _run_witness(args: argparse.Namespace) -> int:
    manifest = _load_incident(args.incident)
    if args.polluter not in manifest.predecessors:
        raise InputError("--polluter must be a predecessor of the victim")
    runner = _runner(
        args,
        hash_seed=manifest.runner.hash_seed or "0",
        disabled_plugins=manifest.runner.disabled_plugins,
        environment=manifest.runner.environment,
        workspace=manifest.runner.workspace,
    )
    report = check_order_witness(
        runner,
        args.project,
        args.polluter,
        manifest.victim,
        manifest.signature,
        seed=args.seed,
        trials_per_arm=args.trials,
    )
    _write_report(args.json, report)
    print(_witness_summary(report))
    return EXIT_OK if report.established else EXIT_NEGATIVE


def _run_verify(args: argparse.Namespace) -> int:
    manifest = _load_incident(args.incident)
    if args.polluter not in manifest.predecessors:
        raise InputError("--polluter must be a predecessor of the victim")
    try:
        handle = StateHandle.parse(args.handle)
    except ValueError as error:
        raise InputError(f"invalid --handle: {describe(error)}") from error
    runner = _runner(
        args,
        hash_seed=manifest.runner.hash_seed or "0",
        disabled_plugins=manifest.runner.disabled_plugins,
        environment=manifest.runner.environment,
        workspace=manifest.runner.workspace,
    )
    report = verify_mechanism(
        runner,
        args.project,
        args.polluter,
        manifest.victim,
        manifest.signature,
        handle,
        seed=args.seed,
        trials_per_arm=args.trials,
    )
    _write_report(args.json, report)
    print(_verify_summary(report))
    return EXIT_OK if report.verdict is Verdict.MECHANISM_SUPPORTED else EXIT_NEGATIVE


def _run_freeze(args: argparse.Namespace) -> int:
    manifest = _load_incident(args.incident)
    if not args.project.is_dir():
        raise InputError(f"project directory not found: {args.project}")
    if args.polluter not in manifest.predecessors:
        raise InputError("--polluter must be a predecessor of the victim")
    try:
        handle = StateHandle.parse(args.handle)
    except ValueError as error:
        raise InputError(f"invalid --handle: {describe(error)}") from error
    image = ContainerRunner(image=args.container).image_id()
    try:
        candidate = Candidate(
            schema_version=1,
            incident=manifest,
            polluter=args.polluter,
            handle=handle,
            project_tree=tree_digest(args.project).sha256,
            image=image,
        )
    except ValidationError as error:
        raise InputError(f"cannot freeze this candidate:\n{describe(error)}") from error
    args.out.write_text(candidate.model_dump_json(indent=2) + "\n")
    print(f"froze candidate {candidate.digest()[:16]}")
    print(f"  polluter: {candidate.polluter}")
    print(f"  victim:   {manifest.victim}")
    print(f"  handle:   {handle}")
    print(f"  tree:     {candidate.project_tree[:16]}")
    print(f"  image:    {image}")
    print("next: have the independent verifier replay and sign it:")
    print(
        f"  ow-verifier verify --candidate {args.out} --project {args.project} --out verdict.json"
    )
    return EXIT_OK


def _run_check(args: argparse.Namespace) -> int:
    try:
        public = load_public_key(args.public_key.read_bytes())
        text = args.verdict.read_text()
    except OSError as error:
        raise InputError(f"cannot read input: {error}") from error
    except ValueError as error:
        raise InputError(f"not an Ed25519 public key: {args.public_key}") from error
    expected = None
    if args.candidate is not None:
        try:
            expected = Candidate.model_validate_json(args.candidate.read_bytes())
        except OSError as error:
            raise InputError(f"cannot read candidate: {error}") from error
        except ValidationError as error:
            raise InputError(f"invalid candidate:\n{describe(error)}") from error
    try:
        signed = check_verdict(text, public, candidate=expected)
    except VerdictRejectedError as error:
        print(f"check: REJECTED: {error}")
        return EXIT_NEGATIVE
    statement = signed.statement
    print(f"check: AUTHENTIC, signed by key {key_id(public)[:16]}")
    print(f"  verdict:   {statement.verdict.value}")
    print(f"  candidate: {statement.candidate_digest[:16]}")
    print(f"  issued:    {statement.issued_at} by uid {statement.verifier.os_uid}")
    if statement.verifier.os_uid == os.getuid():
        print(
            "  note: signed under your own account, so the verifier was not separated from "
            "the controller by operating-system identity"
        )
    return EXIT_OK


def _run_export(args: argparse.Namespace) -> int:
    try:
        text, pem = args.verdict.read_text(), args.public_key.read_bytes()
    except OSError as error:
        raise InputError(f"cannot read input: {error}") from error
    try:
        bundle = export_bundle(text, pem, args.out)
    except BundleError as error:
        raise InputError(str(error)) from error
    print(f"exported bundle {bundle.manifest.name}: {bundle.manifest.verdict.value}")
    for entry in bundle.manifest.files:
        print(f"  {entry.path:<15}{entry.sha256[:16]}  {entry.size} bytes")
    print(f"  {MANIFEST_FILE}")
    print(f"next: read {args.out / 'report.md'}, then replay it:")
    print(f"  ow replay {args.out / MANIFEST_FILE} --project PATH --public-key {args.public_key}")
    return EXIT_OK


def _load_bundle(manifest: Path, public_key: Path | None) -> tuple[Bundle, str | None]:
    trusted = None
    if public_key is not None:
        try:
            trusted = load_public_key(public_key.read_bytes())
        except OSError as error:
            raise InputError(f"cannot read public key: {error}") from error
        except ValueError as error:
            raise InputError(f"not an Ed25519 public key: {public_key}") from error
    try:
        bundle = load_bundle(manifest, trusted_key=trusted)
    except BundleError as error:
        raise InputError(f"bundle rejected: {error}") from error
    note = None
    if trusted is None:
        note = (
            f"checked against the bundle's own key {bundle.manifest.verifier_key_id[:16]}; "
            "pass --public-key to require a verifier you trust"
        )
    return bundle, note


def _run_replay(args: argparse.Namespace) -> int:
    bundle, note = _load_bundle(args.manifest, args.public_key)
    if not args.project.is_dir():
        raise InputError(f"project directory not found: {args.project}")
    recipe = bundle.manifest.replay
    image = args.container or (recipe.image if recipe is not None else "unused")
    runner = replay_runner(recipe, image) if recipe is not None else None
    report = replay_bundle(bundle, args.project, runner, seed=args.seed)
    _write_report(args.json, report)
    print(_replay_summary(report, note))
    return EXIT_OK if report.status is ReplayStatus.REPRODUCED else EXIT_NEGATIVE


def _run_review(args: argparse.Namespace) -> int:
    bundle, note = _load_bundle(args.bundle / MANIFEST_FILE, args.public_key)
    if args.decision is not None:
        try:
            append_review(
                bundle, Decision(args.decision.replace("-", "_")), args.reason, args.reviewer
            )
        except ValidationError as error:
            raise InputError(describe(error)) from error
    try:
        reviews = read_reviews(bundle)
    except BundleError as error:
        raise InputError(f"review log rejected: {error}") from error
    current = disposition(reviews)
    print(f"bundle {bundle.manifest.name}: verdict {bundle.manifest.verdict.value}")
    if current is None:
        print("  no decision recorded yet")
    for review in reviews:
        marker = "*" if review is current else " "
        who = f" by {review.reviewer}" if review.reviewer else ""
        reason = f": {review.reason}" if review.reason else ""
        print(f" {marker} {review.recorded_at}  {review.decision.value}{who}{reason}")
    if note:
        print(f"  note: {note}")
    return EXIT_OK


def _load_incident(path: Path) -> IncidentManifest:
    try:
        return IncidentManifest.model_validate_json(path.read_bytes())
    except OSError as error:
        raise InputError(f"cannot read incident: {error}") from error
    except ValidationError as error:
        raise InputError(f"invalid incident manifest:\n{describe(error)}") from error


def _runner(
    args: argparse.Namespace,
    *,
    hash_seed: str,
    disabled_plugins: tuple[str, ...],
    environment: dict[str, str],
    workspace: Workspace = Workspace.READ_ONLY,
) -> AnyRunner:
    if not args.unsandboxed_local and args.container is None:
        raise InputError(_CHOOSE_ISOLATION)
    if not args.project.is_dir():
        raise InputError(f"project directory not found: {args.project}")
    if args.container is not None:
        return ContainerRunner(
            image=args.container,
            hash_seed=hash_seed,
            disabled_plugins=disabled_plugins,
            python=args.python or "python",
            project_environment=environment,
            scratch_copy=workspace is Workspace.SCRATCH_COPY,
        )
    if args.python is None:
        raise InputError("--unsandboxed-local needs --python")
    python = Path(args.python)
    if not (python.is_file() and os.access(python, os.X_OK)):
        raise InputError(f"interpreter not found or not executable: {python}")
    return LocalRunner(
        python=python,
        hash_seed=hash_seed,
        disabled_plugins=disabled_plugins,
        project_environment=environment,
        scratch_copy=workspace is Workspace.SCRATCH_COPY,
    )


def _run_model_smoke(args: argparse.Namespace) -> int:
    pin = PINS[args.model]
    try:
        record = smoke_local_model(pin, args.weights, command=(args.server,), log=args.server_log)
    except WeightsError as error:
        raise InputError(str(error)) from error
    except (ServerStartError, ServerMismatchError) as error:
        print(f"ow model-smoke: the model server failed: {error}", file=sys.stderr)
        return EXIT_INFRASTRUCTURE
    if args.json is not None:
        args.json.write_text(record.model_dump_json(indent=2) + "\n", encoding="utf-8")
    print(describe_smoke(record))
    return EXIT_OK


def _write_report(
    path: Path | None,
    report: WitnessReport | ConfirmationReport | MechanismReport | SearchReport | ReplayReport,
) -> None:
    if path is not None:
        path.write_text(report.model_dump_json(indent=2) + "\n", encoding="utf-8")


def _witness_summary(report: WitnessReport) -> str:
    verdict = "ESTABLISHED" if report.established else "NOT ESTABLISHED"
    return "\n".join(
        [
            f"order witness: {verdict}",
            f"  polluter: {report.polluter}",
            f"  victim:   {report.victim}",
            _target_line(report.target),
            f"  victim alone:      {_results(report.results(Recipe.ALONE))}",
            f"  polluter, victim:  {_results(report.results(Recipe.PAIR))}",
            f"  seed: {report.seed}",
            f"  runner: {_runner_label(report.trials)}",
            *_invalid_line(report.trials),
        ]
    )


def _confirm_summary(report: ConfirmationReport) -> str:
    verdict = "CONFIRMED" if report.confirmed else "NOT CONFIRMED"
    return "\n".join(
        [
            f"incident: {verdict}",
            f"  victim:   {report.victim}",
            f"  captured order: {len(report.order)} tests",
            _target_line(report.target),
            f"  victim alone:      {_results(report.results(Recipe.ALONE))}",
            f"  captured order:    {_results(report.results(Recipe.PREFIX))}",
            f"  seed: {report.seed}",
            f"  runner: {_runner_label(report.trials)}",
            *_invalid_line(report.trials),
        ]
    )


def _replay_summary(report: ReplayReport, note: str | None) -> str:
    lines = [
        f"replay: {report.status.value.replace('_', ' ').upper()}",
        f"  bundle:         {report.bundle}",
        f"  signed verdict: {report.signed_verdict.value}",
    ]
    if report.replayed_verdict is not None:
        lines.append(f"  replayed:       {report.replayed_verdict.value} (seed {report.seed})")
        for arm in report.arms:
            signed = sum(r is arm.expected for r in arm.signed)
            replayed = sum(r is arm.expected for r in arm.replayed)
            lines.append(
                f"    {arm.arm.value:<9}signed {signed}/{len(arm.signed)}, "
                f"replayed {replayed}/{len(arm.replayed)} {arm.expected.value}"
            )
        if report.same_image is False:
            lines.append(
                "  note: replayed in a different image than the verifier used: "
                + ", ".join(report.images)
            )
    if report.status is ReplayStatus.PROJECT_MISMATCH:
        lines.append(
            f"  the project's tree digest {report.project_tree[:16]} is not the one the verdict "
            "is about; nothing ran"
        )
    if report.status is ReplayStatus.NOTHING_TO_REPLAY:
        lines.append("  a stale verdict has no trials to repeat")
    if note:
        lines.append(f"  note: {note}")
    return "\n".join(lines)


def _search_summary(report: SearchReport, incident: Path, ledger: Sequence[str] = ()) -> str:
    lines = [
        f"search: {report.status.value.replace('_', ' ').upper()}",
        f"  victim:   {report.victim}",
        f"  captured order: {len(report.captured)} tests",
        f"  strategy: {report.strategy.value}",
    ]
    if report.strategy is Strategy.RANKED:
        writers = sum(1 for ranked in report.ranking if ranked.score > 0)
        lines.append(
            f"  ranking: {writers} of {len(report.ranking)} predecessors write shared state"
        )
        for number, hypothesis in enumerate(report.hypotheses, start=1):
            count = len(hypothesis.suspects)
            outcome = "held" if hypothesis.held else "did not hold"
            lines.append(
                f"  hypothesis {number}: {TIER_LABELS[hypothesis.threshold]} "
                f"({count} suspect{'s' if count != 1 else ''}): {outcome}"
            )
    if report.polluter is not None:
        lines.append(f"  polluter: {report.polluter}")
    elif report.minimal:
        lines.append("  minimal failing prefix:")
        lines += [f"    {nodeid}" for nodeid in report.minimal]
    lines += [
        f"  probes: {len(report.probes)} of {report.budget}",
        f"  runner: {_runner_label(report.probes)}",
        *_invalid_line(report.probes),
        *ledger,
    ]
    if report.polluter is not None:
        lines.append(
            "  next: confirm with three fresh trials per arm:\n"
            f"    ow witness --incident {incident} --polluter {report.polluter} ..."
        )
    return "\n".join(lines)


def _ledger_lines(result: MeteredSearch, path: Path) -> list[str]:
    how = "resumed" if result.resumed else "new"
    lines = [
        f"  ledger: run {result.run_id} ({how}) in {path}",
        f"    replays paid now: {result.paid}; reused from receipts: {result.reused}",
    ]
    if result.lost:
        lines.append(f"    lost earlier and charged in full: {result.lost}")
    lines.append(f"    spent: {result.spent.executions} of {result.limits.executions} replays")
    return lines


def _verify_summary(report: MechanismReport) -> str:
    verdict = report.verdict.value.replace("_", " ").upper()
    return "\n".join(
        [
            f"verdict: {verdict}",
            f"  polluter: {report.polluter}",
            f"  victim:   {report.victim}",
            f"  handle:   {report.handle}",
            _target_line(report.target),
            f"  victim alone:      {_results(report.results(Recipe.ALONE))}",
            f"  polluter, victim:  {_results(report.results(Recipe.PAIR))}",
            f"  restore:           {_results(report.results(Recipe.RESTORE))}",
            f"  sham:              {_results(report.results(Recipe.SHAM))}",
            f"  transfer:          {_results(report.results(Recipe.TRANSFER))}",
            f"  seed: {report.seed}",
            f"  runner: {_runner_label(report.trials)}",
            *_invalid_line(report.trials),
        ]
    )


def _target_line(target: FailureSignature) -> str:
    return f"  target:   {target.phase.value} {target.exception_type} at {target.location}"


def _results(results: Sequence[ProbeResult]) -> str:
    return " ".join(result.value for result in results)


def _invalid_line(trials: Sequence[Trial | Probe]) -> list[str]:
    reasons = sorted({t.observation.reason.value for t in trials if t.observation.reason})
    return [f"  invalid trials:    {', '.join(reasons)}"] if reasons else []


def _runner_label(trials: Sequence[Trial | Probe]) -> str:
    images = {t.image for t in trials}
    if images == {None}:
        return "unsandboxed local"
    return "container " + ", ".join(sorted(i for i in images if i is not None))


if __name__ == "__main__":
    raise SystemExit(main())
