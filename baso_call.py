"""BASO MCP 도구 한 번 부르기: python baso_call.py <도구> '<JSON 인자>' [저장파일]
결과 text 를 출력(또는 저장). 토큰은 출력하지 않는다.
토큰: 환경변수 BASO_MCP_TOKEN → 이 폴더의 .env → 상위 폴더의 .env 순서로 찾는다.
도구 이름이 get_ · survey_facility · wait_ 로 시작하지 않으면 「바꾸는 호출」로 보고 실패해도 다시 보내지 않는다."""
import json
import pathlib
import sys

from baso.mcp import McpClient, ToolError, load_token

READ_PREFIXES = ("get_", "list_", "wait_", "read_")


def main(argv: list[str]) -> int:
    if len(argv) < 2:
        print(__doc__)
        return 1
    name = argv[1]
    args = json.loads(argv[2]) if len(argv) > 2 else {}
    client = McpClient(load_token())
    try:
        res = client.call(name, args, mutating=not name.startswith(READ_PREFIXES))
        out = res if isinstance(res, str) else json.dumps(res, ensure_ascii=False)
    except ToolError as e:
        out = "[isError] " + e.message
    if len(argv) > 3:
        pathlib.Path(argv[3]).write_text(out)
        print(f"{name}: {len(out)}글자 → {argv[3]}")
    else:
        print(out)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
