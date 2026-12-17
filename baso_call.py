"""BASO MCP 도구 한 번 부르기: python baso_call.py <도구> '<JSON 인자>' [저장파일]
결과 text 를 출력(또는 저장). 토큰은 출력하지 않는다.
토큰: 환경변수 BASO_MCP_TOKEN → 이 폴더의 .env → 상위 폴더의 .env 순서로 찾는다."""
import json
import pathlib
import sys
import urllib.request

URL = "https://cap.bluestar.games/mcp"
def _load_token():
    import os
    if os.environ.get("BASO_MCP_TOKEN"):
        return os.environ["BASO_MCP_TOKEN"].strip()
    here = pathlib.Path(__file__).resolve().parent
    for env in (here / ".env", here.parent / ".env"):
        if env.exists():
            for line in env.read_text().splitlines():
                if line.startswith("BASO_MCP_TOKEN="):
                    return line.split("=", 1)[1].strip()
    raise SystemExit("BASO_MCP_TOKEN 이 없습니다(환경변수 또는 .env)")


tok = _load_token()
session = None
_id = 0


def rpc(method, params=None, notify=False):
    global session, _id
    body = {"jsonrpc": "2.0", "method": method}
    if params is not None:
        body["params"] = params
    if not notify:
        _id += 1
        body["id"] = _id
    h = {"Authorization": f"Bearer {tok}", "Content-Type": "application/json",
         "Accept": "application/json, text/event-stream", "MCP-Protocol-Version": "2025-06-18",
         "User-Agent": "baso-agent/0.1"}
    if session:
        h["Mcp-Session-Id"] = session
    req = urllib.request.Request(URL, data=json.dumps(body).encode(), headers=h, method="POST")
    with urllib.request.urlopen(req, timeout=60) as r:
        if r.headers.get("Mcp-Session-Id"):
            session = r.headers["Mcp-Session-Id"]
        raw = r.read().decode("utf-8")
        ctype = r.headers.get("Content-Type", "")
    if notify or not raw.strip():
        return None
    if "text/event-stream" in ctype:
        msgs = [json.loads(l[5:].strip()) for l in raw.splitlines() if l.startswith("data:")]
        return next((m for m in msgs if m.get("id") == body.get("id")), msgs[-1] if msgs else None)
    return json.loads(raw)


rpc("initialize", {"protocolVersion": "2025-06-18", "capabilities": {},
                   "clientInfo": {"name": "baso-cli", "version": "0.1"}})
rpc("notifications/initialized", notify=True)
name = sys.argv[1]
args = json.loads(sys.argv[2]) if len(sys.argv) > 2 else {}
res = rpc("tools/call", {"name": name, "arguments": args})
if "error" in res:
    out = "RPC 오류: " + json.dumps(res["error"], ensure_ascii=False)
else:
    r = res["result"]
    out = ("[isError] " if r.get("isError") else "") + "\n".join(c.get("text", "") for c in r.get("content", []))
if len(sys.argv) > 3:
    pathlib.Path(sys.argv[3]).write_text(out)
    print(f"{name}: {len(out)}글자 → {sys.argv[3]}")
else:
    print(out)
