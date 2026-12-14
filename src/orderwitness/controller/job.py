"""One investigation as a ledger run: the blueprint's bounded loop (§11, §16).

A job is admitted (or found again) in the ledger, then:

1. **References.** The fixed policy runs the victim alone and the captured order, each once
   more if it disagrees; two disagreements close the run as inconclusive.
2. **Search.** The policy narrows the captured order to one polluter as ranked search
   does: the static reading's suspect tiers first, then order-preserving narrowing, one pair
   probe per subset, keeping a replay in reserve for each issued state handle. Several tests
   that fail only together end the search as an interaction.
3. **State.** On the witnessed pair, the policy restores the one handle the polluter writes,
   or, with no model, each it writes in ranked order until one rescues the victim, and
   submits that mechanism. When it writes several and the job has a model, each decision is
   asked of the model instead, with the context pack and a schema holding it to restores of
   that pair on handles not yet tried; it is paid for in the ledger, checked by the
   registry and dispatched. Two decisions in a row with no new observation end it.
4. **End.** An accepted submission is frozen and the run waits for the independent
   verifier. Without one, the witnessed pair is frozen as an order witness; without a pair,
   the run closes as inconclusive, or unsupported.

Every step is derived from the incident, the static reading and the receipts committed in
the ledger, so running a job again replays everything it paid for, at no cost, and goes on
from where it stopped. A finished run replays with no lease at all: nothing can be spent.
A replay asked for as such never takes a lease either, so it needs neither a runner that
works nor a model, and it stops where the record ends.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from enum import StrEnum
from pathlib import Path

from pydantic import ValidationError

from orderwitness.context.rank import RankedTest
from orderwitness.context.writes import WriteKind
from orderwitness.controller import policy
from orderwitness.controller.pack import JobFacts, StateOption, Suspect, describe, pack
from orderwitness.controller.rules import (
    INCONSISTENT_LIMIT,
    NoProgress,
    holds,
    restored,
    witnessed_pair,
)
from orderwitness.controller.steps import OUTAGE, Actor, Step, action_key
from orderwitness.controller.submit import Submission, SubmissionDesk
from orderwitness.ledger.budget import DEFAULT_BUDGET, Budget, Charge
from orderwitness.ledger.decisions import DecisionOutcome, DecisionStore, MeteredDecisions
from orderwitness.ledger.durable import DurableStore
from orderwitness.ledger.errors import (
    BudgetExceededError,
    DeadlineExceededError,
    LedgerError,
    LedgerIntegrityError,
    UnknownRunError,
)
from orderwitness.ledger.metered import TENANT, InterveningRunner, MeteredRunner, ReceiptStore
from orderwitness.ledger.reads import MeteredReads
from orderwitness.ledger.records import (
    Admission,
    Lease,
    RunPhase,
    RunState,
    canonical_json,
    digest,
    semantic_job_key,
)
from orderwitness.ledger.resume import Binding, any_receipt, resume
from orderwitness.ledger.store import Ledger
from orderwitness.models.base import StrictModel
from orderwitness.models.enums import ProbeResult, Verdict
from orderwitness.models.handle import StateHandle, is_placebo
from orderwitness.models.incident import IncidentManifest
from orderwitness.probe.narrow import narrow
from orderwitness.probe.search import suspect_sets
from orderwitness.prompts import SYSTEM, TASK, Prompt, load
from orderwitness.providers.base import Provider
from orderwitness.tools.actions import (
    MAX_ORDER,
    Decision,
    ProbeRecipe,
    StopDecision,
    StopReason,
    Tool,
)
from orderwitness.tools.broker import Broker
from orderwitness.tools.grammar import job_schema
from orderwitness.tools.handles import HandleTable
from orderwitness.tools.observe import Observed
from orderwitness.tools.registry import Registry, ToolResult

WORKER = "ow-investigate"
LEASE_TTL_MS = 300_000
"""Longer than one model call may take, so a live worker never loses its lease mid-call."""
OUTPUT_TOKENS = 512
"""A decision's output cap: a decision is a few dozen tokens, and an order of 128 tests fits."""
TOOLS = frozenset({Tool.PROBE, Tool.EVIDENCE, Tool.SUBMIT})
"""The actions a job offers. Locate and read wait for a code index."""
MAX_STATES = 8
POLICY_VERSION = 3
"""1: one clear suspect, then the model. 2: ranked narrowing, then restores on the pair.
3: names with PASS or PWD count as credentials, so a job no longer issues them as handles (#69)."""
LIVE = frozenset({RunPhase.QUEUED, RunPhase.PREPARING, RunPhase.EXPLORING, RunPhase.INCONCLUSIVE})


class JobUnfinishedError(LedgerError):
    """A replay reached the end of the record of a job that has not finished."""

    code = "UNFINISHED"


class JobEnd(StrEnum):
    SUBMITTED = "submitted"
    """A claim was frozen; the run waits for the independent verifier."""
    CLOSED = "closed"
    """No claim: the run closed as inconclusive or unsupported."""


class SubmissionStore(DurableStore[Submission]):
    """The claim each run froze, one file per run, written before the run moves on."""

    def __init__(self, directory: Path) -> None:
        super().__init__(directory, Submission)


@dataclass(frozen=True)
class JobStores:
    receipts: ReceiptStore
    decisions: DecisionStore
    submissions: SubmissionStore

    @classmethod
    def beside(cls, ledger: Path) -> JobStores:
        """The stores of the ledger at ``ledger``, in directories named after it."""
        return cls(
            receipts=ReceiptStore(Path(f"{ledger}.receipts")),
            decisions=DecisionStore(Path(f"{ledger}.decisions")),
            submissions=SubmissionStore(Path(f"{ledger}.submissions")),
        )


class JobReport(StrictModel):
    """What one pass over a job did, and where the run stands."""

    run_id: str
    resumed: bool
    policy_hash: str
    model_id: str | None
    end: JobEnd
    references_held: bool
    submission: Submission | None
    decided_by: Actor | None
    """Who made the accepted submission: the fixed policy or the model."""
    stop: StopReason | None
    verdict: Verdict | None
    steps: tuple[str, ...]
    decisions_paid: int
    decisions_reused: int
    probes_paid: int
    probes_reused: int
    spent: Charge
    limits: Charge


def job_policy(model_id: str | None, budget: Budget, system: Prompt, task: Prompt) -> str:
    """Everything that decides a job's choices; changing any part makes a new job."""
    return digest(
        canonical_json(
            {
                "tool": "investigate",
                "version": POLICY_VERSION,
                "model": model_id,
                "prompts": {system.name: system.sha256, task.name: task.sha256},
                "tools": sorted(TOOLS),
                "output_tokens": OUTPUT_TOKENS,
                "budget": budget.model_dump(mode="json"),
            }
        )
    )


def issue(
    job: str, manifest: IncidentManifest, ranking: Sequence[RankedTest], budget: Budget
) -> tuple[HandleTable, JobFacts]:
    """The job's handles and facts, issued in a fixed order from the incident and the reading.

    Tests get their captured positions, the victim last. State handles are the literal
    environment keys the suspects write, the strongest suspect's first; names that look
    like credentials and the sham's placebo are never issued.
    """
    predecessors = list(manifest.predecessors)
    if [test.nodeid for test in ranking] != predecessors:
        raise ValueError("the ranking must cover the victim's predecessors, in captured order")
    handles = HandleTable(job)
    for nodeid in manifest.order:
        handles.test(nodeid)
    suspects = sorted(
        (
            Suspect(test=index, score=test.score, reasons=test.reasons)
            for index, test in enumerate(ranking)
            if test.score > 0
        ),
        key=lambda suspect: (-suspect.score, suspect.test),
    )
    writers: dict[StateHandle, list[int]] = {}
    for suspect in suspects:
        for write in ranking[suspect.test].writes:
            if write.kind is not WriteKind.ENV_KEY or write.target is None:
                continue
            try:
                handle = StateHandle(kind="env", name=write.target)
            except ValidationError:
                continue
            if is_placebo(handle) or (handle not in writers and len(writers) == MAX_STATES):
                continue
            tests = writers.setdefault(handle, [])
            if suspect.test not in tests:
                tests.append(suspect.test)
    states = tuple(
        StateOption(id=handles.state(handle), handle=handle, writers=tuple(tests))
        for handle, tests in writers.items()
    )
    facts = JobFacts(
        victim=handles.test(manifest.victim),
        predecessors=len(predecessors),
        failure_phase=manifest.signature.phase,
        exception_type=manifest.signature.exception_type,
        suspects=tuple(suspects),
        states=states,
        decisions=max(1, budget.limits.decisions),
        executions=max(1, budget.limits.executions),
    )
    return handles, facts


def investigate(
    ledger: Ledger,
    stores: JobStores,
    runner: InterveningRunner,
    manifest: IncidentManifest,
    project: Path,
    *,
    source_tree: str,
    image: str,
    ranking: Sequence[RankedTest],
    provider: Provider | None = None,
    budget: Budget = DEFAULT_BUDGET,
    replay: bool = False,
) -> JobReport:
    """Run the job for this incident, tree, image and policy, or resume or replay it.

    Without a provider, only the fixed policy decides. A job is the incident on this source
    tree and image under this policy, which names the model: a different model is a
    different job, as the blueprint requires. With ``replay``, the job must already be in
    the ledger, and is shown from its record without spending anything.
    """
    system, task = load(SYSTEM), load(TASK)
    model_id = None if provider is None else provider.model_id
    policy_hash = job_policy(model_id, budget, system, task)
    task_hash = digest(
        canonical_json(
            {"incident": manifest.model_dump(mode="json"), "tree": source_tree, "image": image}
        )
    )
    job_key = semantic_job_key(
        repository=manifest.repository,
        sha=manifest.revision,
        incident_digest=task_hash,
        policy=policy_hash,
    )
    if replay:
        run = next((r for r in ledger.runs() if r.job_key == job_key), None)
        if run is None:
            raise UnknownRunError("this ledger holds no such job to replay")
        lease = None
    else:
        run = ledger.admit(
            Admission(
                tenant=TENANT,
                job_key=job_key,
                task_hash=task_hash,
                source_sha=source_tree,
                image=image,
                policy_hash=policy_hash,
                budget=budget,
            )
        )
        binding = Binding(source_sha=source_tree, image=image, policy_hash=policy_hash)
        lease = _take(ledger, run, stores, binding)
    job = Investigation(
        ledger,
        stores,
        runner,
        manifest,
        project,
        ranking,
        provider,
        run_id=run.run_id,
        lease=lease,
        budget=budget,
        prompts=(system, task),
    )
    job.explore()
    return job.finish(resumed=run.phase is not RunPhase.QUEUED, policy_hash=policy_hash)


def _take(ledger: Ledger, run: RunState, stores: JobStores, binding: Binding) -> Lease | None:
    """The lease to work under, or None when the run is past exploring and may only replay."""
    if run.phase is RunPhase.QUEUED:
        lease = ledger.claim(run.run_id, WORKER, ttl_ms=LEASE_TTL_MS)
        ledger.advance(lease, RunPhase.PREPARING)
    elif run.phase in LIVE:
        lease = resume(
            ledger,
            run.run_id,
            worker=WORKER,
            binding=binding,
            find_receipt=any_receipt(stores.receipts.find, stores.decisions.find),
            ttl_ms=LEASE_TTL_MS,
        ).lease
    else:
        return None
    if ledger.run(run.run_id).phase is RunPhase.PREPARING:
        ledger.advance(lease, RunPhase.EXPLORING)
    return lease


class Investigation:
    """One pass over a job: its handles, its registry and its transcript."""

    def __init__(
        self,
        ledger: Ledger,
        stores: JobStores,
        runner: InterveningRunner,
        manifest: IncidentManifest,
        project: Path,
        ranking: Sequence[RankedTest],
        provider: Provider | None,
        *,
        run_id: str,
        lease: Lease | None,
        budget: Budget,
        prompts: tuple[Prompt, Prompt],
    ) -> None:
        self.ledger = ledger
        self.stores = stores
        self.ranking = tuple(ranking)
        self.provider = provider
        self.run_id = run_id
        self.lease = lease
        self.system, self.task = prompts
        self.handles, self.facts = issue(run_id, manifest, ranking, budget)
        self.victim = self.facts.victim
        self.runner = MeteredRunner(
            runner, ledger, stores.receipts, run_id=run_id, lease=lease, ttl_ms=LEASE_TTL_MS
        )
        reads = MeteredReads(ledger, run_id=run_id, lease=lease, ttl_ms=LEASE_TTL_MS)
        self.broker = Broker(self.runner, reads, project, manifest.signature)
        self.desk = SubmissionDesk(run_id, self.victim, self.broker.observed)
        self.registry = Registry()
        self.broker.register(self.registry)
        self.registry.register(Tool.SUBMIT, self.desk.submit)
        self.decisions = (
            None
            if provider is None
            else MeteredDecisions(
                provider,
                ledger,
                stores.decisions,
                run_id=run_id,
                lease=lease,
                ttl_ms=LEASE_TTL_MS,
                max_output_tokens=OUTPUT_TOKENS,
            )
        )
        self.steps: list[Step] = []
        self.references_held = False
        self.stop: StopReason | None = None
        self._latest: dict[str, Step] = {}

    # Steps --------------------------------------------------------------------

    def act(self, actor: Actor, decision: Decision, *, fresh: bool = False) -> Step:
        """Dispatch a typed decision, or answer a repeated probe or read from its last step."""
        key = action_key(decision)
        earlier = None if fresh else self._latest.get(key)
        if earlier is not None:
            return self._append(
                actor,
                decision,
                earlier.result,
                repeat_of=earlier.number,
                observed=earlier.observed,
            )
        self.broker.last = None
        result = self.registry.dispatch(decision, self.handles)
        step = self._append(
            actor,
            decision,
            result,
            observed=self.broker.last if result.tool is Tool.PROBE else None,
        )
        if result.dispatched and decision.action in (Tool.PROBE, Tool.EVIDENCE):
            self._latest[key] = step
        return step

    def _append(
        self,
        actor: Actor,
        decision: Decision | None,
        result: ToolResult,
        *,
        repeat_of: int | None = None,
        observed: Observed | None = None,
    ) -> Step:
        step = Step(
            number=len(self.steps) + 1,
            actor=actor,
            decision=decision,
            result=result,
            repeat_of=repeat_of,
            observed=observed,
        )
        self.steps.append(step)
        return step

    # The loop -----------------------------------------------------------------

    def explore(self) -> None:
        try:
            self.references_held = self._references()
            if not self.references_held:
                return
            polluter = self._search()
            if polluter is not None:
                self._explain(polluter)
        except (BudgetExceededError, DeadlineExceededError):
            self.stop = StopReason.BUDGET

    def _references(self) -> bool:
        if self.facts.predecessors > MAX_ORDER:
            self.stop = StopReason.UNSUPPORTED
            return False
        inconsistent = 0
        references = (
            (ProbeResult.PASS, policy.alone(self.victim)),
            (ProbeResult.TARGET_FAIL, policy.captured(self.facts.predecessors, self.victim)),
        )
        for expected, decision in references:
            while not holds(self.act(Actor.POLICY, decision, fresh=True), expected):
                inconsistent += 1
                if inconsistent >= INCONSISTENT_LIMIT:
                    self.stop = StopReason.NOT_REPRODUCIBLE
                    return False
        return True

    def _fails_after(self, tests: tuple[int, ...]) -> bool:
        """One narrowing step: these earlier tests, then the victim, failing as the target."""
        return holds(
            self.act(Actor.POLICY, policy.subset(tests, self.victim)), ProbeResult.TARGET_FAIL
        )

    def _search(self) -> int | None:
        """The polluter, narrowed from the captured order as ranked search narrows it."""
        nodeids = tuple(test.nodeid for test in self.ranking)
        position = {nodeid: index for index, nodeid in enumerate(nodeids)}
        space = tuple(range(self.facts.predecessors))
        known: dict[tuple[int, ...], bool] = {}
        for _, suspects in suspect_sets(nodeids, self.ranking):
            tests = tuple(position[nodeid] for nodeid in suspects)
            known[tests] = self._fails_after(tests)
            if known[tests]:
                space = tests
                break
        replays = sum(step.replayed for step in self.steps)
        spare = self.facts.executions - replays - len(self.facts.states)
        narrowing = narrow(space, self._fails_after, budget=max(0, spare), known=known)
        if len(narrowing.minimal) != 1:
            self.stop = StopReason.BUDGET if narrowing.exhausted else StopReason.INTERACTION
            return None
        polluter = narrowing.minimal[0]
        if witnessed_pair(self.steps, self.victim, polluter) is None:
            self.stop = StopReason.INSEPARABLE
            return None
        return polluter

    def _explain(self, polluter: int) -> None:
        """Find which handle the polluter writes explains the failure, or leave the pair."""
        candidates = [option.id for option in self.facts.states if polluter in option.writers]
        if len(candidates) > 1 and self.decisions is not None:
            self._ask_the_model(polluter)
            return
        for handle in candidates:
            rescued = self.act(Actor.POLICY, policy.restore(polluter, self.victim, handle))
            if (
                holds(rescued, ProbeResult.PASS)
                and rescued.observed is not None
                and rescued.observed.restore_changed is True
            ):
                found = witnessed_pair(self.steps, self.victim, polluter)
                assert found is not None  # noqa: S101 - _search returned a witnessed polluter
                evidence = [found[1], rescued.observed.event]
                self.act(Actor.POLICY, policy.mechanism(polluter, self.victim, handle, evidence))
                return
        self.stop = StopReason.INSEPARABLE

    def _ask_the_model(self, polluter: int) -> None:
        assert self.decisions is not None  # noqa: S101 - only a job with a model asks one
        stalled = NoProgress()
        while self.desk.accepted is None:
            tried = restored(self.steps, polluter)
            schema = job_schema(
                self.handles,
                self.victim,
                TOOLS,
                recipes={ProbeRecipe.RESTORE},
                polluter=polluter,
                restorable=[s.id for s in self.facts.states if s.id not in tried],
                explained=True,
            )
            messages = pack(self.facts, self.steps, system=self.system, task=self.task)
            reply = self.decisions.decide(messages, schema).receipt
            if reply.outcome is DecisionOutcome.OUTAGE:
                outage = ToolResult(
                    tool=None, dispatched=False, code=OUTAGE, message="the model did not answer"
                )
                step = self._append(Actor.MODEL, None, outage)
            else:
                decision = self.registry.validate(reply.text, self.handles)
                if isinstance(decision, ToolResult):
                    step = self._append(Actor.MODEL, None, decision)
                elif isinstance(decision, StopDecision):
                    self._append(Actor.MODEL, decision, ToolResult(tool=Tool.STOP, dispatched=True))
                    self.stop = decision.args.reason
                    return
                else:
                    step = self.act(Actor.MODEL, decision)
            if self.desk.accepted is None and stalled.record(step):
                self.stop = StopReason.NO_PROGRESS
                return

    # The end ------------------------------------------------------------------

    def finish(self, *, resumed: bool, policy_hash: str) -> JobReport:
        """Freeze the claim, or the best pair, or close the run; replays change nothing."""
        decided_by = next(
            (s.actor for s in self.steps if s.result.tool is Tool.SUBMIT and s.result.ok), None
        )
        if self.desk.accepted is None and self.references_held:
            found = witnessed_pair(self.steps, self.victim)
            if found is not None:
                polluter, event = found
                self.act(Actor.POLICY, policy.witness(polluter, self.victim, [event]))
                decided_by = Actor.POLICY
        accepted = self.desk.accepted
        if accepted is not None:
            self._frozen(accepted)
            end, verdict = JobEnd.SUBMITTED, None
        else:
            verdict = self._closed()
            end = JobEnd.CLOSED
        state = self.ledger.run(self.run_id)
        return JobReport(
            run_id=self.run_id,
            resumed=resumed,
            policy_hash=policy_hash,
            model_id=None if self.provider is None else self.provider.model_id,
            end=end,
            references_held=self.references_held,
            submission=accepted,
            decided_by=decided_by if accepted is not None else None,
            stop=self.stop,
            verdict=verdict,
            steps=tuple(describe(step) for step in self.steps),
            decisions_paid=0 if self.decisions is None else len(self.decisions.paid),
            decisions_reused=0 if self.decisions is None else len(self.decisions.reused),
            probes_paid=len(self.runner.paid),
            probes_reused=len(self.runner.reused),
            spent=state.spent,
            limits=state.limits,
        )

    def _replayed(self) -> None:
        """Refuse to report a replay of a job whose record ends before its end."""
        if self.lease is None and self.ledger.run(self.run_id).phase in LIVE:
            raise JobUnfinishedError(
                f"run {self.run_id} has not finished; run it without replaying to go on"
            )

    def _frozen(self, accepted: Submission) -> None:
        self._replayed()
        stored = self.stores.submissions.get(self.run_id)
        if stored is not None and stored[1] != accepted:
            raise LedgerIntegrityError(f"run {self.run_id} froze a different claim before")
        if self.lease is None:
            if stored is None:
                raise LedgerIntegrityError(f"the claim run {self.run_id} froze is missing")
            return
        phase = self.ledger.run(self.run_id).phase
        if phase is RunPhase.INCONCLUSIVE:
            raise LedgerIntegrityError(f"run {self.run_id} was closing without a claim before")
        if stored is None:
            self.stores.submissions.put(self.run_id, accepted)
        lease = self.ledger.renew(self.lease, ttl_ms=LEASE_TTL_MS)
        if phase is RunPhase.EXPLORING:
            self.ledger.advance(lease, RunPhase.VERIFYING)

    def _closed(self) -> Verdict:
        verdict = (
            Verdict.UNSUPPORTED if self.stop is StopReason.UNSUPPORTED else Verdict.INCONCLUSIVE
        )
        self._replayed()
        if self.lease is None:
            recorded = self.ledger.run(self.run_id).verdict
            if recorded is None:
                raise LedgerIntegrityError(f"run {self.run_id} is past exploring with no claim")
            return recorded
        lease = self.ledger.renew(self.lease, ttl_ms=LEASE_TTL_MS)
        if self.ledger.run(self.run_id).phase is RunPhase.EXPLORING:
            self.ledger.advance(lease, RunPhase.INCONCLUSIVE)
        reason = "no reason" if self.stop is None else self.stop.value
        self.ledger.conclude(lease, verdict, reason=reason)
        return verdict
