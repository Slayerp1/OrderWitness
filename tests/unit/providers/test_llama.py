"""The llama.cpp adapter against a fake server: what it sends, what it believes, how it fails."""

import json
from collections.abc import Iterator, Mapping
from pathlib import Path
from typing import Any

import pytest

from orderwitness.ledger.budget import Charge
from orderwitness.ledger.decisions import (
    DecisionOutcome,
    DecisionStore,
    MeteredDecisions,
    ModelSwitchedError,
)
from orderwitness.ledger.records import AttemptState
from orderwitness.ledger.store import Ledger
from orderwitness.providers.base import FinishReason, Pricing, TransientProviderError
from orderwitness.providers.llama import (
    HttpReply,
    LlamaProvider,
    NotSentError,
    ProviderRequestError,
    ProviderResponseError,
)
from orderwitness.providers.pins import QWEN_CODER_1_5B
from tests.unit.ledger.helpers import FakeClock
from tests.unit.ledger.test_decision_retries import Waits
from tests.unit.ledger.test_decisions import TTL, started
from tests.unit.providers.test_scripted import LIMITS, MESSAGES, SCHEMA, STOP, check_contract

Answer = HttpReply | Exception
TEMPLATED = "<|im_start|>system\nPick one permitted action.<|im_end|>\n<|im_start|>assistant\n"


def ok(data: Any) -> HttpReply:
    return HttpReply(status=200, body=json.dumps(data).encode())


def completion(
    text: str = STOP,
    *,
    prompt_tokens: int = 40,
    completion_tokens: int = 12,
    finish: str = "stop",
    model: str = QWEN_CODER_1_5B.model_id,
) -> HttpReply:
    return ok(
        {
            "id": "chatcmpl-1",
            "model": model,
            "choices": [
                {"message": {"role": "assistant", "content": text}, "finish_reason": finish}
            ],
            "usage": {"prompt_tokens": prompt_tokens, "completion_tokens": completion_tokens},
        }
    )


class FakeServer:
    """Answers each path from its own queue and records every request."""

    def __init__(self, answers: Mapping[str, list[Answer]]) -> None:
        self.answers: dict[str, list[Answer]] = {
            "/apply-template": [ok({"prompt": TEMPLATED})] * 8,
            "/tokenize": [ok({"tokens": list(range(40))})] * 8,
            **answers,
        }
        self.requests: list[tuple[str, Mapping[str, Any], float]] = []

    def post(self, path: str, body: Mapping[str, Any], timeout_s: float) -> HttpReply:
        self.requests.append((path, body, timeout_s))
        answer = self.answers[path].pop(0)
        if isinstance(answer, Exception):
            raise answer
        return answer


def chat(*answers: Answer) -> FakeServer:
    return FakeServer({"/v1/chat/completions": list(answers)})


def test_tokens_are_counted_by_the_server_on_its_own_templated_prompt() -> None:
    server = chat()
    assert LlamaProvider(server, QWEN_CODER_1_5B).count_tokens(MESSAGES, SCHEMA) == 40
    (template, messages, _), (tokenize, body, _) = server.requests
    assert (template, tokenize) == ("/apply-template", "/tokenize")
    assert messages == {
        "messages": [{"role": m.role.value, "content": m.content} for m in MESSAGES]
    }
    assert body == {"content": TEMPLATED, "add_special": True, "parse_special": True}


def test_a_call_sends_the_pinned_decoding_the_cap_and_the_schema_as_a_grammar() -> None:
    server = chat(completion())
    provider = LlamaProvider(server, QWEN_CODER_1_5B)
    reply = provider.decide(MESSAGES, SCHEMA, LIMITS)
    path, body, timeout_s = server.requests[0]
    assert (path, timeout_s) == ("/v1/chat/completions", LIMITS.timeout_ms / 1_000)
    assert body["max_tokens"] == LIMITS.max_output_tokens
    assert (body["temperature"], body["seed"]) == (0.0, 0)
    assert (body["cache_prompt"], body["stream"]) == (False, False)
    assert body["response_format"]["json_schema"]["schema"] == SCHEMA
    check_contract(provider, LIMITS, reply, cut=False)
    assert (reply.text, reply.usage.input_tokens, reply.usage.output_tokens) == (STOP, 40, 12)
    assert provider.pricing == Pricing()


def test_a_reply_cut_by_the_cap_says_so() -> None:
    provider = LlamaProvider(chat(completion('{"action": "st', finish="length")), QWEN_CODER_1_5B)
    assert provider.decide(MESSAGES, SCHEMA, LIMITS).finish is FinishReason.LENGTH


def test_the_model_the_server_reports_is_passed_on_unchanged() -> None:
    provider = LlamaProvider(chat(completion(model="probe-model")), QWEN_CODER_1_5B)
    assert provider.decide(MESSAGES, SCHEMA, LIMITS).model_id == "probe-model"


@pytest.mark.parametrize(
    ("answer", "retry_after_ms"),
    [
        (HttpReply(status=503, body=b'{"error": "Loading model"}'), None),
        (HttpReply(status=503, body=b"", headers={"retry-after": "3"}), 3_000),
        (HttpReply(status=429, body=b"", headers={"retry-after": "soon"}), None),
        (NotSentError("connection refused"), None),
    ],
)
def test_a_server_that_did_not_process_the_request_is_a_transient_error(
    answer: Answer, retry_after_ms: int | None
) -> None:
    with pytest.raises(TransientProviderError) as raised:
        LlamaProvider(chat(answer), QWEN_CODER_1_5B).decide(MESSAGES, SCHEMA, LIMITS)
    assert raised.value.retry_after_ms == retry_after_ms


def test_a_refusal_is_raised_without_the_servers_words() -> None:
    echo = HttpReply(status=400, body=b'{"error": "prompt: Pick one permitted action"}')
    with pytest.raises(ProviderRequestError) as raised:
        LlamaProvider(chat(echo), QWEN_CODER_1_5B).decide(MESSAGES, SCHEMA, LIMITS)
    assert "Pick one" not in str(raised.value)
    assert "400" in str(raised.value)


@pytest.mark.parametrize(
    "answer",
    [
        HttpReply(status=200, body=b"<html>"),
        ok([1, 2]),
        ok({"choices": []}),
        completion(finish="tool_calls"),
        ok({"id": "", "model": "m", "choices": [], "usage": {}}),
        ok(
            {
                "id": "c",
                "model": "m",
                "choices": [{"message": {"content": None}, "finish_reason": "stop"}],
                "usage": {"prompt_tokens": 1, "completion_tokens": 1},
            }
        ),
        completion(prompt_tokens=-1),
    ],
)
def test_an_answer_that_is_not_a_chat_completion_is_refused(answer: HttpReply) -> None:
    with pytest.raises(ProviderResponseError):
        LlamaProvider(chat(answer), QWEN_CODER_1_5B).decide(MESSAGES, SCHEMA, LIMITS)


def test_a_count_without_a_prompt_or_tokens_is_refused() -> None:
    no_prompt = FakeServer({"/apply-template": [ok({"text": "x"})]})
    with pytest.raises(ProviderResponseError, match="templated"):
        LlamaProvider(no_prompt, QWEN_CODER_1_5B).count_tokens(MESSAGES, SCHEMA)
    no_tokens = FakeServer({"/tokenize": [ok({"n": 3})]})
    with pytest.raises(ProviderResponseError, match="no tokens"):
        LlamaProvider(no_tokens, QWEN_CODER_1_5B).count_tokens(MESSAGES, SCHEMA)


@pytest.fixture
def clock() -> FakeClock:
    return FakeClock()


@pytest.fixture
def ledger(tmp_path: Path, clock: FakeClock) -> Iterator[Ledger]:
    with Ledger.open(tmp_path / "ledger.db", clock=clock) as opened:
        yield opened


def metered_llama(
    ledger: Ledger, clock: FakeClock, tmp_path: Path, server: FakeServer
) -> tuple[MeteredDecisions, str]:
    lease = started(ledger)
    waits = Waits(clock)
    decisions = MeteredDecisions(
        LlamaProvider(server, QWEN_CODER_1_5B),
        ledger,
        DecisionStore(tmp_path / lease.run_id),
        run_id=lease.run_id,
        lease=lease,
        ttl_ms=TTL,
        sleep=waits.sleep,
        jitter=waits.jitter,
    )
    return decisions, lease.run_id


def test_a_server_still_loading_is_retried_inside_one_reservation(
    ledger: Ledger, clock: FakeClock, tmp_path: Path
) -> None:
    server = chat(HttpReply(status=503, body=b""), NotSentError("refused"), completion())
    decisions, run_id = metered_llama(ledger, clock, tmp_path, server)
    decided = decisions.decide(MESSAGES, SCHEMA)
    assert (decided.receipt.outcome, decided.receipt.retries) == (DecisionOutcome.REPLIED, 2)
    (attempt,) = ledger.attempts(run_id)
    assert attempt.state is AttemptState.COMMITTED
    assert attempt.actual == Charge(decisions=1, input_tokens=40, output_tokens=12)


def test_a_server_that_never_answers_is_an_outage(
    ledger: Ledger, clock: FakeClock, tmp_path: Path
) -> None:
    down = chat(*[NotSentError("refused")] * 3)
    decisions, run_id = metered_llama(ledger, clock, tmp_path, down)
    assert decisions.decide(MESSAGES, SCHEMA).receipt.outcome is DecisionOutcome.OUTAGE
    assert ledger.run(run_id).spent == Charge(decisions=1)


def test_a_refused_request_is_charged_its_worst_case(
    ledger: Ledger, clock: FakeClock, tmp_path: Path
) -> None:
    refused = chat(HttpReply(status=400, body=b""))
    decisions, run_id = metered_llama(ledger, clock, tmp_path, refused)
    with pytest.raises(ProviderRequestError):
        decisions.decide(MESSAGES, SCHEMA)
    (lost,) = ledger.attempts(run_id)
    assert (lost.state, ledger.run(run_id).spent) == (AttemptState.LOST, lost.worst)


def test_a_server_answering_with_another_model_is_paid_for_and_refused(
    ledger: Ledger, clock: FakeClock, tmp_path: Path
) -> None:
    server = chat(completion(model="probe-model"))
    decisions, run_id = metered_llama(ledger, clock, tmp_path, server)
    with pytest.raises(ModelSwitchedError):
        decisions.decide(MESSAGES, SCHEMA)
    (attempt,) = ledger.attempts(run_id)
    assert attempt.state is AttemptState.COMMITTED


def test_the_server_is_given_the_cap_that_was_reserved(
    ledger: Ledger, clock: FakeClock, tmp_path: Path
) -> None:
    server = chat(completion())
    decisions, run_id = metered_llama(ledger, clock, tmp_path, server)
    decisions.decide(MESSAGES, SCHEMA)
    _, body, _ = server.requests[-1]
    (attempt,) = ledger.attempts(run_id)
    assert (attempt.worst.input_tokens, attempt.worst.output_tokens) == (40, body["max_tokens"])
