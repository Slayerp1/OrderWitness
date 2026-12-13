"""Replays paid for through the ledger, with their receipts kept on disk.

Every probe is reserved at its worst case, dispatched, run, written to disk, and
only then committed with the receipt's digest. A worker that dies after running a
probe leaves a receipt behind, so the next worker commits it instead of charging
it in full.

A probe may restore one state handle at the victim's boundary, the restore recipe a search
may ask for. Sham and transfer belong to the verifier's fixed schedule and are refused here.

Search is deterministic given its probes' outcomes, so a search run again after an
interruption asks for the same probes in the same order. Each one already
committed is answered from its stored receipt, labelled as reused, and costs
nothing new. Reuse serves exploration only: a stored receipt is never counted as
an independent repetition, and the witness and verifier always run fresh trials.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Protocol

from orderwitness.context.rank import RankedTest
from orderwitness.ledger.budget import DEFAULT_BUDGET, Budget, Charge
from orderwitness.ledger.durable import DurableStore, ReceiptStoreError
from orderwitness.ledger.errors import AttemptError, LedgerError
from orderwitness.ledger.records import (
    OPEN_ATTEMPT_STATES,
    Admission,
    Attempt,
    AttemptKind,
    AttemptState,
    Lease,
    RunPhase,
    canonical_json,
    digest,
    semantic_job_key,
)
from orderwitness.ledger.resume import Binding, FoundReceipt, resume
from orderwitness.ledger.store import Ledger
from orderwitness.models.handle import is_placebo
from orderwitness.models.incident import IncidentManifest
from orderwitness.probe.search import SearchReport, Strategy, search_polluter
from orderwitness.sandbox.intervention import Intervention
from orderwitness.sandbox.receipt import RunReceipt

WORKER = "ow-search"
"""Every search on this machine works as one worker: after a crash or an interrupt, the next
search takes the lease back at once, and an older process still running is fenced out."""
LEASE_TTL_MS = 120_000
"""Renewed before every probe, so it only has to outlast one replay."""
TENANT = "local"


class InterveningRunner(Protocol):
    """A runner that can also restore one state handle at a node's boundary."""

    def run(
        self, project: Path, order: Sequence[str], intervention: Intervention | None = None
    ) -> RunReceipt: ...


class ReceiptStore(DurableStore[RunReceipt]):
    """The replays' receipts: one file per probe attempt, written durably beside the ledger."""

    def __init__(self, directory: Path) -> None:
        super().__init__(directory, RunReceipt)

    def find(self, attempt: Attempt) -> FoundReceipt | None:
        """Resumption's lookup: a probe that ran cost exactly its reservation."""
        if attempt.kind is not AttemptKind.PROBE:
            return None
        stored = self.get(attempt.key)
        return None if stored is None else FoundReceipt(digest=stored[0], actual=Charge.probe())


def probe_digest(order: Sequence[str], intervention: Intervention | None = None) -> str:
    """What one probe runs: the exact order, and the restore it applies, if any."""
    if intervention is None:
        return digest(canonical_json(list(order)))
    return digest(canonical_json({"order": list(order), "intervention": intervention.spec(None)}))


def probe_key(
    run_id: str,
    index: int,
    order: Sequence[str],
    attempt: int = 1,
    *,
    intervention: Intervention | None = None,
) -> str:
    """The dispatch key of the ``index``-th probe of a run's search, and of its retries."""
    base = f"{run_id}/probe/{index}/{probe_digest(order, intervention)[:16]}"
    return base if attempt == 1 else f"{base}#{attempt}"


class MeteredRunner:
    """A runner whose every replay is reserved, dispatched and committed in the ledger.

    Without a lease, nothing is reserved: every probe must be answered from a receipt an
    earlier run committed. That is how the report of a closed run is rebuilt.
    """

    def __init__(
        self,
        inner: InterveningRunner,
        ledger: Ledger,
        receipts: ReceiptStore,
        *,
        run_id: str,
        lease: Lease | None,
        ttl_ms: int,
    ) -> None:
        if lease is not None and lease.run_id != run_id:
            raise ValueError("the lease is for another run")
        self.inner = inner
        self.ledger = ledger
        self.receipts = receipts
        self.run_id = run_id
        self.lease = lease
        self.ttl_ms = ttl_ms
        self.reused: list[int] = []
        """Indices of the probes answered from a stored receipt."""
        self.paid: list[str] = []
        """Dispatch keys of the probes this runner reserved and ran."""
        self.last_key: str | None = None
        """The dispatch key of the probe answered last, paid for or reused."""
        self._index = 0

    def run(
        self, project: Path, order: Sequence[str], intervention: Intervention | None = None
    ) -> RunReceipt:
        if intervention is not None and (
            intervention.mode != "restore" or is_placebo(intervention.handle)
        ):
            raise ValueError(
                "a probe may only restore a handle; sham and transfer are the verifier's"
            )
        index = self._index
        self._index += 1
        attempt = 1
        while True:
            key = probe_key(self.run_id, index, order, attempt, intervention=intervention)
            try:
                existing = self.ledger.attempt(key)
            except AttemptError:
                break
            if existing.state is AttemptState.COMMITTED:
                self.last_key = key
                return self._stored(index, key, existing)
            if existing.state in OPEN_ATTEMPT_STATES:
                raise LedgerError(f"attempt {key} is still {existing.state}; resume the run first")
            attempt += 1
        if self.lease is None:
            raise ReceiptStoreError(f"probe {index} was never committed, and nothing may be spent")
        self.lease = self.ledger.renew(self.lease, ttl_ms=self.ttl_ms)
        receipt = self._paid(self.lease, project, order, intervention, key)
        self.last_key = key
        return receipt

    def _stored(self, index: int, key: str, attempt: Attempt) -> RunReceipt:
        stored = self.receipts.get(key)
        if stored is None:
            raise ReceiptStoreError(f"the receipt committed for {key} is missing")
        found, receipt = stored
        if found != attempt.receipt_digest:
            raise ReceiptStoreError(f"the receipt stored for {key} is not the one committed")
        self.reused.append(index)
        return receipt

    def _paid(
        self,
        lease: Lease,
        project: Path,
        order: Sequence[str],
        intervention: Intervention | None,
        key: str,
    ) -> RunReceipt:
        self.ledger.reserve(
            lease,
            key=key,
            kind=AttemptKind.PROBE,
            action_digest=probe_digest(order, intervention),
            worst=Charge.probe(),
        )
        self.ledger.dispatch(lease, key)
        try:
            receipt = self.inner.run(project, order, intervention)
        except BaseException:
            self.ledger.lose(lease, key)
            raise
        receipt_digest = self.receipts.put(key, receipt)
        self.ledger.commit(lease, key, actual=Charge.probe(), receipt_digest=receipt_digest)
        self.paid.append(key)
        return receipt


def label_reused(report: SearchReport, reused: Sequence[int]) -> SearchReport:
    """Mark the probes that were answered from a stored receipt."""
    indices = set(reused)
    probes = tuple(
        probe.model_copy(update={"reused": True}) if probe.index in indices else probe
        for probe in report.probes
    )
    return report.model_copy(update={"probes": probes})


def search_budget(replays: int) -> Budget:
    """The blueprint's job budget, with the search's replay limit as its executions."""
    limits = DEFAULT_BUDGET.limits.model_copy(
        update={
            "executions": replays,
            "tool_calls": max(replays, DEFAULT_BUDGET.limits.tool_calls),
        }
    )
    return DEFAULT_BUDGET.model_copy(update={"limits": limits})


@dataclass(frozen=True)
class MeteredSearch:
    """A search report and what the ledger says it cost."""

    report: SearchReport
    run_id: str
    resumed: bool
    paid: int
    """Probes reserved and run by this search."""
    reused: int
    """Probes answered from receipts committed earlier."""
    lost: int
    """Probes lost by earlier workers, each charged at its worst case."""
    spent: Charge
    limits: Charge


def metered_search(
    ledger: Ledger,
    receipts: ReceiptStore,
    runner: InterveningRunner,
    project: Path,
    manifest: IncidentManifest,
    *,
    source_tree: str,
    image: str,
    budget: int,
    ranking: Sequence[RankedTest] | None = None,
) -> MeteredSearch:
    """Search for the polluter as a ledger run, resuming the run if this job was started before.

    A job is the incident, on this source tree and image, under this strategy and replay
    limit. Searching the same job again reuses every probe already committed and pays only
    for the rest. A larger limit is a new job, as the blueprint requires.
    """
    strategy = Strategy.DDMIN if ranking is None else Strategy.RANKED
    policy = digest(canonical_json({"tool": "search", "strategy": strategy, "budget": budget}))
    task = digest(
        canonical_json(
            {"incident": manifest.model_dump(mode="json"), "tree": source_tree, "image": image}
        )
    )
    job_key = semantic_job_key(
        repository=manifest.repository,
        sha=manifest.revision,
        incident_digest=task,
        policy=policy,
    )
    run = ledger.admit(
        Admission(
            tenant=TENANT,
            job_key=job_key,
            task_hash=task,
            source_sha=source_tree,
            image=image,
            policy_hash=policy,
            budget=search_budget(budget),
        )
    )
    resumed = run.phase is not RunPhase.QUEUED
    if resumed:
        binding = Binding(source_sha=source_tree, image=image, policy_hash=policy)
        lease = resume(
            ledger,
            run.run_id,
            worker=WORKER,
            binding=binding,
            find_receipt=receipts.find,
            ttl_ms=LEASE_TTL_MS,
        ).lease
    else:
        lease = ledger.claim(run.run_id, WORKER, ttl_ms=LEASE_TTL_MS)
        ledger.advance(lease, RunPhase.PREPARING)
    if ledger.run(run.run_id).phase is RunPhase.PREPARING:
        ledger.advance(lease, RunPhase.EXPLORING)
    lost = len(
        [
            attempt
            for attempt in ledger.attempts(run.run_id, frozenset({AttemptState.LOST}))
            if attempt.kind is AttemptKind.PROBE
        ]
    )
    metered = MeteredRunner(
        runner, ledger, receipts, run_id=run.run_id, lease=lease, ttl_ms=LEASE_TTL_MS
    )
    report = search_polluter(
        metered,
        project,
        manifest.order,
        manifest.signature,
        budget=max(budget - lost, 2),
        ranking=ranking,
    )
    state = ledger.run(run.run_id)
    return MeteredSearch(
        report=label_reused(report, metered.reused),
        run_id=run.run_id,
        resumed=resumed,
        paid=len(metered.paid),
        reused=len(metered.reused),
        lost=lost,
        spent=state.spent,
        limits=state.limits,
    )
