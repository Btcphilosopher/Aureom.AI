"""Connected GENII systems, the second model provider, and the encoder trained on this machine."""

from __future__ import annotations

import json
import sys
from collections.abc import Iterator
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from threading import Thread
from typing import Any

import pytest
from pydantic import BaseModel, ValidationError

from genii_automater.core.errors import GeniiError, NotConfigured, PlanningFailed, TransientError
from genii_automater.intelligence.genii_adapter import GeniiIntelligence, SubsystemConnection
from genii_automater.intelligence.model_router import TASKS, GeminiProvider


class Service:
    """Answers every POST with what the test has prepared and keeps what it was sent."""

    def __init__(self) -> None:
        self.answer: tuple[int, Any] = (200, {})
        self.seen: list[tuple[str, dict[str, str], Any]] = []
        me = self

        class Handler(BaseHTTPRequestHandler):
            def do_GET(self) -> None:
                self.do_POST()

            def do_POST(self) -> None:
                body = json.loads(self.rfile.read(int(self.headers.get("content-length", 0))) or "null")
                me.seen.append((self.path, {k.lower(): v for k, v in self.headers.items()}, body))
                status, answer = me.answer
                data = json.dumps(answer(body) if callable(answer) else answer).encode()
                self.send_response(status)
                self.send_header("content-type", "application/json")
                self.send_header("content-length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            def log_message(self, *_: Any) -> None:
                pass

        self.server = HTTPServer(("127.0.0.1", 0), Handler)
        self.url = f"http://127.0.0.1:{self.server.server_port}"


@pytest.fixture
def service() -> Iterator[Service]:
    s = Service()
    Thread(target=s.server.serve_forever, daemon=True).start()
    yield s
    s.server.shutdown()
    s.server.server_close()


# --- GENII systems -------------------------------------------------------------------------------


async def test_a_connected_platform_is_used_with_its_token(service: Service, monkeypatch: pytest.MonkeyPatch) -> None:
    genii = GeniiIntelligence({}, platform_url=service.url)
    monkeypatch.delenv("GENII_PLATFORM_TOKEN", raising=False)
    with pytest.raises(NotConfigured, match="GENII_PLATFORM_TOKEN"):
        await genii.invoke("memory", "status", {})
    monkeypatch.setenv("GENII_PLATFORM_TOKEN", "a-token")
    service.answer = 200, lambda body: {"result": [len(t) / 10 for t in body["payload"]["texts"]]}
    assert await genii.rank("vat", ["VAT number", "Town"]) == [1.0, 0.4]
    path, headers, body = service.seen[-1]
    assert (path, headers["authorization"], body["operation"]) == ("/subsystems/neural_mesh", "Bearer a-token", "score")

    service.answer = 200, {"result": "stored"}
    await genii.share("Prepares the weekly report")
    assert service.seen[-1][2] == {
        "operation": "store",
        "payload": {"text": "Prepares the weekly report", "kind": "automation"},
    }
    # The platform knows best which of its parts work.
    parts = [("memory", True, "3 entries"), ("neural_mesh", False, "PyTorch is not installed"), ("curiosity", True, "")]
    service.answer = 200, [{"name": n, "connected": c, "detail": d} for n, c, d in parts]
    known = {s["name"]: s for s in await genii.statuses()}
    assert known["memory"]["connected"] and known["memory"]["detail"] == "3 entries"
    assert not known["neural_mesh"]["connected"] and "PyTorch" in known["neural_mesh"]["detail"]
    assert not known["curiosity"]["connected"] and "do not use it" in known["curiosity"]["detail"]
    assert known["creative_engine"]["detail"] == "not connected"


async def test_a_connected_system_can_fail_without_stopping_work(service: Service) -> None:
    genii = GeniiIntelligence({n: SubsystemConnection(kind="http", url=service.url) for n in ("neural_mesh", "memory")})
    service.answer = 500, {"error": "out of order"}
    assert await genii.rank("vat", ["VAT number"]) is None
    await genii.share("anything")
    service.answer = 200, {"result": [0.5, 0.5, 0.5]}  # not one score per text
    assert await genii.rank("vat", ["VAT number"]) is None
    service.answer = 401, {"error": "who are you?"}
    status = next(s for s in await genii.statuses() if s["name"] == "memory")
    assert not status["connected"] and "401" in status["detail"]
    service.server.shutdown()
    service.server.server_close()
    with pytest.raises(TransientError):
        await genii.invoke("memory", "status", {})


def test_wrong_connections_are_refused() -> None:
    with pytest.raises(NotConfigured, match="unknown GENII subsystem"):
        GeniiIntelligence({"telepathy": SubsystemConnection(kind="http", url="https://x.test")})
    with pytest.raises(ValidationError):
        SubsystemConnection(kind="process")


async def test_a_token_is_not_sent_over_plain_http(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("SOME_TOKEN", "t")
    genii = GeniiIntelligence({"memory": SubsystemConnection(kind="http", url="http://genii.test", token_env="SOME_TOKEN")})  # fmt: skip
    with pytest.raises(NotConfigured, match="https"):
        await genii.invoke("memory", "status", {})


async def test_a_subsystem_can_be_a_program(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    program = tmp_path / "reasoning.py"
    program.write_text(
        "import json, os, sys, time\n"
        "r = json.loads(sys.stdin.readline())\n"
        "if r['operation'] == 'sleep': time.sleep(30)\n"
        "if r['operation'] == 'crash': sys.exit('it broke')\n"
        "print('starting up')\n"
        "ok = r['operation'] != 'refuse'\n"
        "print(json.dumps({'ok': ok, 'result': [r['payload'], sorted(os.environ)], 'error': 'not today'}))\n"
    )
    monkeypatch.setenv("ANTHROPIC_API_KEY", "must stay here")
    c = SubsystemConnection(kind="process", command=[sys.executable, str(program)], timeout_seconds=5)
    genii = GeniiIntelligence({"reasoning": c})
    payload, environment = await genii.invoke("reasoning", "explain", {"a": 1})
    assert payload == {"a": 1} and "ANTHROPIC_API_KEY" not in environment
    with pytest.raises(GeniiError, match="not today"):
        await genii.invoke("reasoning", "refuse", {})
    with pytest.raises(GeniiError, match="it broke"):
        await genii.invoke("reasoning", "crash", {})
    slow = c.model_copy(update={"timeout_seconds": 0.5})
    with pytest.raises(TransientError, match="did not answer"):
        await GeniiIntelligence({"reasoning": slow}).invoke("reasoning", "sleep", {})
    gone = SubsystemConnection(kind="process", command=[str(tmp_path / "nothing")])
    with pytest.raises(NotConfigured, match="could not be started"):
        await GeniiIntelligence({"reasoning": gone}).invoke("reasoning", "status", {})


# --- Gemini, through its own SDK and a simulated service ------------------------------------------


class Answer(BaseModel):
    kind: str
    confidence: float


async def test_the_gemini_provider_with_the_real_sdk(service: Service) -> None:
    genai = pytest.importorskip("google.genai")
    options = genai.types.HttpOptions(base_url=service.url, retry_options=genai.types.HttpRetryOptions(attempts=1))
    provider = GeminiProvider("a-model", genai.Client(api_key="k", http_options=options))

    def reply(text: str) -> tuple[int, Any]:
        part = {"content": {"role": "model", "parts": [{"text": text}]}, "finishReason": "STOP"}
        return 200, {"candidates": [part]}

    service.answer = reply('{"kind": "invoice", "confidence": 0.9}')
    out = await provider.structured(TASKS["extract"], "Say what it is.", "INVOICE 1", Answer)
    assert out == Answer(kind="invoice", confidence=0.9)
    path, _, sent = service.seen[-1]
    assert path.endswith("/models/a-model:generateContent")
    assert sent["generationConfig"]["responseMimeType"] == "application/json" and "Say what it is." in str(sent)
    service.answer = reply('{"kind": "invoice"}')
    with pytest.raises(PlanningFailed):
        await provider.structured(TASKS["extract"], "", "x", Answer)
    for status, error in ((503, TransientError), (429, TransientError), (403, NotConfigured)):
        service.answer = status, {"error": {"code": status, "message": "no", "status": "X"}}
        with pytest.raises(error):
            await provider.structured(TASKS["extract"], "", "x", Answer)
    await provider.close()


# --- the encoder trained here ---------------------------------------------------------------------


@pytest.mark.neural
def test_the_label_encoder_is_trained_measured_and_used(tmp_path: Path) -> None:
    pytest.importorskip("torch")
    from genii_automater.intelligence.embeddings import HashingEncoder, LabelMatcher, choose_encoder, train

    assert isinstance(choose_encoder(tmp_path, None), HashingEncoder)
    report = train(tmp_path / "label-encoder.pt", epochs=60)
    assert report["held_out_names"] >= 20 and 0 < report["neural_accuracy"] <= 1
    chosen = choose_encoder(tmp_path, None)
    # The trained encoder is only used where it beat plain spelling on names neither had seen.
    assert (chosen.name == "neural") == (report["neural_accuracy"] > report["spelling_accuracy"])
    near, far = LabelMatcher(chosen).score("company name", ["name of company", "date of birth"])
    assert near > far
