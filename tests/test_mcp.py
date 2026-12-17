import json

import pytest

from baso.mcp import AuthError, McpClient, ResultUnknown, ServerUnavailable, ToolError, load_token

TOKEN = "lnk_SECRET0123456789abcdef"


def ok(obj):
    return 200, {"result": {"content": [{"type": "text", "text": json.dumps(obj)}]}}


def tool_err(msg):
    return 200, {"result": {"isError": True, "content": [{"type": "text", "text": msg}]}}


class FakePost:
    """initialize · initialized 는 늘 성공시키고, tools/call 응답은 주어진 순서대로 돌려준다."""

    def __init__(self, tool_responses, sse=False):
        self.tool_responses = list(tool_responses)
        self.sse = sse
        self.methods = []

    def __call__(self, url, body, headers, timeout):
        msg = json.loads(body)
        self.methods.append(msg["method"])
        if msg["method"] == "initialize":
            return 200, {"mcp-session-id": f"s{self.methods.count('initialize')}", "content-type": "application/json"}, \
                json.dumps({"jsonrpc": "2.0", "id": msg["id"], "result": {}}).encode()
        if msg["method"] == "notifications/initialized":
            return 202, {}, b""
        status, payload = self.tool_responses.pop(0)
        if status != 200:
            return status, {"content-type": "text/plain"}, b"error page"
        payload = {"jsonrpc": "2.0", "id": msg["id"], **payload}
        if self.sse:
            return 200, {"content-type": "text/event-stream"}, f"event: message\ndata: {json.dumps(payload)}\n\n".encode()
        return 200, {"content-type": "application/json"}, json.dumps(payload).encode()

    @property
    def tool_calls(self):
        return self.methods.count("tools/call")


def client(post, sleeps=None):
    return McpClient(TOKEN, post=post, sleep=(sleeps.append if sleeps is not None else (lambda s: None)))


def test_read_call_retries_on_502_then_succeeds():
    sleeps = []
    post = FakePost([(502, None), (502, None), ok({"cash": 1})])
    assert client(post, sleeps).call("get_status") == {"cash": 1}
    assert sleeps == [5, 15]


def test_read_call_gives_up_raises_server_unavailable():
    sleeps = []
    post = FakePost([(502, None)] * 4)
    with pytest.raises(ServerUnavailable):
        client(post, sleeps).call("get_status")
    assert sleeps == [5, 15, 45] and post.tool_calls == 4


def test_mutating_call_not_retried_on_502():
    post = FakePost([(502, None), ok({"id": 1})])
    with pytest.raises(ResultUnknown):
        client(post).call("buy_land", {"x": 1, "y": 2}, mutating=True)
    assert post.tool_calls == 1


def test_mutating_call_not_retried_on_timeout():
    class TimeoutPost(FakePost):
        def __call__(self, url, body, headers, timeout):
            if json.loads(body)["method"] == "tools/call":
                self.methods.append("tools/call")
                raise TimeoutError("timed out")
            return super().__call__(url, body, headers, timeout)

    post = TimeoutPost([])
    with pytest.raises(ResultUnknown):
        client(post).call("build", {"x": 1}, mutating=True)
    assert post.tool_calls == 1


def test_401_raises_auth_error_without_retry():
    post = FakePost([(401, None), ok({})])
    with pytest.raises(AuthError):
        client(post).call("get_status")
    assert post.tool_calls == 1


def test_is_error_raises_tool_error():
    post = FakePost([tool_err("행동력이 모자랍니다")])
    with pytest.raises(ToolError) as e:
        client(post).call("survey_block", {"block": "D3"}, mutating=True)
    assert e.value.tool == "survey_block" and "행동력" in e.value.message


def test_parses_sse_data_lines():
    post = FakePost([ok({"a": [1, 2]})], sse=True)
    assert client(post).call("get_status") == {"a": [1, 2]}


def test_returns_plain_text_when_not_json():
    post = FakePost([(200, {"result": {"content": [{"type": "text", "text": "그냥 글"}]}})])
    assert client(post).call("get_guide", {"topic": "rules"}) == "그냥 글"


def test_initializes_once_for_many_calls():
    post = FakePost([ok({}), ok({})])
    c = client(post)
    c.call("get_status")
    c.call("get_economy")
    assert post.methods.count("initialize") == 1


def test_reinitializes_session_once_on_404():
    post = FakePost([(404, None), ok({"x": 1})])
    assert client(post).call("get_status") == {"x": 1}
    assert post.methods.count("initialize") == 2


def test_errors_do_not_contain_token():
    cases = [
        ([(401, None)], AuthError, False),
        ([(502, None)] * 4, ServerUnavailable, False),
        ([(502, None)], ResultUnknown, True),
        ([tool_err("거절")], ToolError, False),
    ]
    for responses, exc, mutating in cases:
        with pytest.raises(exc) as e:
            client(FakePost(responses)).call("x", mutating=mutating)
        assert "SECRET" not in str(e.value) and "SECRET" not in repr(e.value)


def test_load_token_prefers_environ(tmp_path):
    env = tmp_path / ".env"
    env.write_text("OTHER=1\nBASO_MCP_TOKEN=from_file\n")
    assert load_token({"BASO_MCP_TOKEN": " from_env "}, [env]) == "from_env"
    assert load_token({}, [tmp_path / "none", env]) == "from_file"
    assert load_token({"X": "agt_1"}, [env], name="X") == "agt_1"
    with pytest.raises(SystemExit):
        load_token({}, [tmp_path / "none"])
