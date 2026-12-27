"""The model layer, against a local server that speaks the streaming protocol. No account is used, and no real model answers."""

import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from types import SimpleNamespace

import pytest
from pydantic import BaseModel

from genii_code.llm.base import Budget, ModelError, ModelRefusal, Tool, ToolError, check_input, run_tool

pytest.importorskip("anthropic")
from genii_code.llm.claude import Claude


def text(value):
    return {"type": "text", "text": value}


def call(name, value, id="toolu_1"):
    return {"type": "tool_use", "id": id, "name": name, "input": value}


def reply(*blocks, stop="end_turn", output=10):
    """A streamed answer. A tool input given as a string is sent as it is, so it can be broken."""
    usage = {"input_tokens": 100, "cache_creation_input_tokens": 0, "cache_read_input_tokens": 40, "output_tokens": 1}
    events = [{"type": "message_start", "message": {"id": "msg_1", "type": "message", "role": "assistant", "model": "stub", "content": [], "stop_reason": None, "stop_sequence": None, "usage": usage}}]
    for i, block in enumerate(blocks):
        if block["type"] == "text":
            start, deltas = {"type": "text", "text": ""}, [{"type": "text_delta", "text": block["text"]}]
        elif block["type"] == "thinking":
            start = {"type": "thinking", "thinking": "", "signature": ""}
            deltas = [{"type": "thinking_delta", "thinking": block["thinking"]}, {"type": "signature_delta", "signature": block["signature"]}]
        else:
            raw = block["input"] if isinstance(block["input"], str) else json.dumps(block["input"])
            start = {**block, "input": {}}
            deltas = [{"type": "input_json_delta", "partial_json": raw[k : k + 7]} for k in range(0, len(raw), 7)]
        events.append({"type": "content_block_start", "index": i, "content_block": start})
        events += [{"type": "content_block_delta", "index": i, "delta": d} for d in deltas]
        events.append({"type": "content_block_stop", "index": i})
    events += [{"type": "message_delta", "delta": {"stop_reason": stop, "stop_sequence": None}, "usage": {"output_tokens": output}}, {"type": "message_stop"}]
    return 200, "".join(f"event: {e['type']}\ndata: {json.dumps(e)}\n\n" for e in events)


def error(status, kind):
    return status, json.dumps({"type": "error", "error": {"type": kind, "message": "stub"}})


class Stub:
    def __init__(self):
        self.answers, self.requests, self.headers = [], [], []
        outer = self

        class Handler(BaseHTTPRequestHandler):
            def do_POST(self):
                outer.requests.append(json.loads(self.rfile.read(int(self.headers["content-length"]))))
                outer.headers.append(dict(self.headers))
                status, body = outer.answers.pop(0) if len(outer.answers) > 1 else outer.answers[0]
                self.send_response(status)
                self.send_header("content-type", "text/event-stream" if status == 200 else "application/json")
                self.send_header("retry-after-ms", "1")
                self.end_headers()
                self.wfile.write(body.encode())

            def log_message(self, *_):
                pass

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.url = f"http://127.0.0.1:{self.server.server_port}"
        threading.Thread(target=self.server.serve_forever, daemon=True).start()


@pytest.fixture
def stub(monkeypatch):
    for name in ("ANTHROPIC_BASE_URL", "ANTHROPIC_AUTH_TOKEN", "ANTHROPIC_API_KEY", "HTTP_PROXY", "http_proxy", "ALL_PROXY", "all_proxy"):
        monkeypatch.delenv(name, raising=False)
    made = Stub()
    yield made
    made.server.shutdown()
    made.server.server_close()


@pytest.fixture
def model(stub):
    return Claude("stub-model", effort="low", base_url=stub.url, api_key="not-a-key")


def shelf():
    """One tool that reads from a dictionary."""
    done = []

    def read(args):
        done.append(args)
        if args["path"] == "missing":
            raise ToolError("No such file: missing")
        return f"content of {args['path']}"

    schema = {"type": "object", "properties": {"path": {"type": "string"}, "line": {"type": "integer"}, "kind": {"type": "string", "enum": ["a", "b"]}}, "required": ["path"], "additionalProperties": False}
    return Tool("read_file", "Read", schema, read), done


def work(model, tool, *, turns=8, tokens=100_000, cancelled=lambda: False):
    said, called = [], []
    outcome = model.agent("system", "task", [tool], Budget(turns, tokens), on_text=said.append, on_call=lambda n, a: called.append((n, a)), cancelled=cancelled)
    return outcome, said, called


def test_tools_run_until_the_model_is_done(stub, model):
    tool, done = shelf()
    thought = {"type": "thinking", "thinking": "", "signature": "sig-1"}
    stub.answers = [reply(thought, text("Looking."), call("read_file", {"path": "a.py"}), call("read_file", {"path": "missing"}, "toolu_2"), stop="tool_use"), reply(text("All done."))]
    outcome, said, called = work(model, tool)
    assert outcome.text == "All done." and outcome.stopped == "finished" and outcome.calls == 2
    assert said == ["Looking.", "All done."] and [a["path"] for _, a in called] == ["a.py", "missing"] == [a["path"] for a in done]
    first, second = stub.requests
    assert first["model"] == "stub-model" and first["output_config"] == {"effort": "low"} and first["stream"]
    # The conversation only grows: what was sent before is repeated unchanged, thinking blocks included.
    assert second["messages"][0] == first["messages"][0]
    assert second["messages"][1]["content"][0] == thought
    good, bad = second["messages"][2]["content"]
    assert (good["tool_use_id"], good["content"], good["is_error"]) == ("toolu_1", "content of a.py", False)
    assert (bad["tool_use_id"], bad["is_error"]) == ("toolu_2", True) and "No such file" in bad["content"]
    assert model.usage.requests == 2 and model.usage.output_tokens == 20 and model.usage.cached_tokens == 80 and model.usage.input_tokens == 280


def test_a_gateway_gets_no_fields_it_may_not_know(stub, model):
    tool, _ = shelf()
    stub.answers = [reply(text("ok"))]
    work(model, tool)
    assert "fallbacks" not in stub.requests[0] and "eager_input_streaming" not in stub.requests[0]["tools"][0]
    model._direct = True
    work(model, tool)
    assert stub.requests[1]["fallbacks"] == "default" and stub.requests[1]["tools"][0]["eager_input_streaming"] is True
    assert any(k.lower() == "anthropic-beta" and "server-side-fallback" in v for k, v in stub.headers[1].items())


def test_calls_that_were_cut_short_do_not_run(stub, model):
    tool, done = shelf()
    stub.answers = [reply(call("read_file", {"path": "a.py"}), stop="max_tokens"), reply(text("Again."), stop="max_tokens"), reply(text("Done."))]
    outcome, _, _ = work(model, tool)
    assert done == [] and outcome.text == "Done."
    assert stub.requests[1]["messages"][-1]["content"][0]["is_error"] is True and "cut off" in stub.requests[2]["messages"][-1]["content"]


def test_calls_that_break_the_schema_do_not_run(stub, model):
    tool, done = shelf()
    stub.answers = [reply(call("read_file", {"line": 3}), stop="tool_use"), reply(call("other", {}), stop="tool_use"), reply(call("read_file", {"path": "x"}), stop="schema_enforcement_failed"), reply(text("Done."))]
    outcome, _, _ = work(model, tool)
    assert done == [] and outcome.stopped == "finished"
    assert "Missing input: path" in stub.requests[1]["messages"][-1]["content"][0]["content"]
    assert "no tool named other" in stub.requests[2]["messages"][-1]["content"][0]["content"]
    assert stub.requests[3]["messages"] == stub.requests[2]["messages"]  # the unusable answer is dropped


def test_limits_and_cancelling(stub, model):
    tool, done = shelf()
    stub.answers = [reply(call("read_file", {"path": "a"}), stop="tool_use", output=50)]
    assert work(model, tool, turns=3)[0].stopped == "turns" and len(done) == 3
    assert work(model, tool, tokens=100)[0].stopped == "tokens" and len(done) == 5
    assert work(model, tool, cancelled=lambda: len(done) >= 6)[0].stopped == "cancelled" and len(done) == 6


@pytest.mark.parametrize(("status", "kind", "says", "requests"), [(401, "authentication_error", "ant auth login", 1), (404, "not_found_error", "GENII_MODEL", 1), (429, "rate_limit_error", "rate limit", 5), (400, "invalid_request_error", "status 400", 1)])
def test_failures_are_explained(stub, model, status, kind, says, requests):
    stub.answers = [error(status, kind)]
    with pytest.raises(ModelError, match=says) as caught:
        work(model, shelf()[0])
    assert len(stub.requests) == requests and "not-a-key" not in str(caught.value)


def test_an_overloaded_server_is_asked_again(stub, model):
    stub.answers = [error(529, "overloaded_error"), reply(text("ok"))]
    assert work(model, shelf()[0])[0].text == "ok" and len(stub.requests) == 2


def test_a_refusal_is_reported_as_one(stub, model):
    stub.answers = [reply(stop="refusal")]
    with pytest.raises(ModelRefusal):
        work(model, shelf()[0])
    with pytest.raises(ModelRefusal):
        model.structured("s", "p", Shape)


class Shape(BaseModel):
    name: str
    sides: int


def test_structured_answers_are_validated(stub, model):
    stub.answers = [reply(text('{"name": "square", "sides": "many"}')), reply(text('{"name": "square", "sides": 4}'))]
    assert model.structured("s", "p", Shape) == Shape(name="square", sides=4)
    assert stub.requests[0]["output_config"]["format"]["type"] == "json_schema" and stub.requests[0]["output_config"]["effort"] == "low"
    stub.answers = [reply(text("no json at all"))]
    with pytest.raises(ModelError):
        model.structured("s", "p", Shape)
    stub.answers = [reply(text('{"name": "square", "sides": 4}'), stop="max_tokens")]
    with pytest.raises(ModelError):
        model.structured("s", "p", Shape)


def test_tool_input_is_checked():
    tool, _ = shelf()
    assert check_input(tool, {"path": "x", "line": 1, "kind": "a"})
    for bad in ([], {"line": 1}, {"path": 3}, {"path": "x", "line": True}, {"path": "x", "line": "1"}, {"path": "x", "kind": "c"}, {"path": "x", "extra": 1}):
        with pytest.raises(ToolError):
            check_input(tool, bad)
    assert run_tool({"read_file": tool}, "read_file", {"path": "missing"}) == ("No such file: missing", True)


# --------------------------------------------------------------------------- Gemini


@pytest.fixture
def gemini():
    pytest.importorskip("google.genai")
    from google.genai import types

    from genii_code.llm.gemini import Gemini

    answers, requests = [], []

    def generate_content(*, model, contents, config):
        types.GenerateContentConfig.model_validate(config)  # the SDK accepts what is sent
        requests.append({"model": model, "contents": list(contents) if isinstance(contents, list) else contents, "config": config})
        return types.GenerateContentResponse.model_validate(answers.pop(0))

    made = Gemini("some-model", client=SimpleNamespace(models=SimpleNamespace(generate_content=generate_content)))
    return SimpleNamespace(model=made, answers=answers, requests=requests)


def part(*parts):
    return {"candidates": [{"content": {"role": "model", "parts": list(parts)}, "finish_reason": "STOP"}], "usage_metadata": {"prompt_token_count": 10, "candidates_token_count": 5, "thoughts_token_count": 2}}


def test_gemini_uses_the_same_tools(gemini):
    tool, done = shelf()
    gemini.answers += [part({"text": "thinking", "thought": True}, {"function_call": {"id": "1", "name": "read_file", "args": {"path": "a"}}}, {"function_call": {"id": "2", "name": "read_file", "args": {}}}), part({"text": "Done."})]
    outcome, said, _ = work(gemini.model, tool)
    assert outcome.text == "Done." and said == ["Done."] and done == [{"path": "a"}] and gemini.model.usage.output_tokens == 14
    first, second = (p["function_response"] for p in gemini.requests[1]["contents"][-1]["parts"])
    assert first["response"] == {"output": "content of a"} and "Missing input" in second["response"]["error"]


def test_gemini_structured_answers_and_refusals(gemini):
    gemini.answers += [part({"text": '{"name": "square", "sides": 4}'}), part({"text": "?"}), {"candidates": []}]
    assert gemini.model.structured("s", "p", Shape).sides == 4
    with pytest.raises(ModelError):
        gemini.model.structured("s", "p", Shape)
    with pytest.raises(ModelRefusal):
        gemini.model.structured("s", "p", Shape)


def test_gemini_needs_a_named_model():
    pytest.importorskip("google.genai")
    from genii_code.llm.gemini import Gemini

    with pytest.raises(ModelError, match="GENII_MODEL"):
        Gemini(None)
