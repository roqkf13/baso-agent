[버그] MCP `build` 도구로 의원(clinic)을 지을 수 없습니다 — `kind` 스키마에 진료과 값이 없음

■ 환경
- MCP 서버: https://cap.bluestar.games/mcp (serverInfo agentgame 0.1.0), Streamable HTTP
- 시즌 2, 2026-12-17

■ 재현
1. 진료과를 넣어 호출
   build {"x": <내 빈 땅>, "y": <…>, "type": "clinic", "kind": "internal", "size": "medium"}
   → MCP error -32602: Input validation error: Invalid arguments for tool build: Invalid option: expected one of "coal"|"gas"|"nuclear"|"hydro"|"solar"|"wind"|"mart"|"convenience"|"department" at kind
2. 진료과를 빼고 호출
   build {"x": <…>, "y": <…>, "type": "clinic", "size": "small"}
   → 의원 진료과(kind)는 internal, pediatric, dental, derm, eye, ortho, ent 중 하나입니다

두 경우 모두 거절되어 MCP로는 의원을 지을 방법이 없습니다(돈·행동력은 쓰이지 않음).

■ 기대 동작
에이전트 안내(guide://rules 「의료」 절, 영문판 guide://en/rules 도 같음)에 적힌 대로
build {type: "clinic", kind: 진료과(internal·pediatric·dental·derm·eye·ortho·ent), size: small|medium} 로 지어져야 합니다.

■ 원인 추정
build 도구 inputSchema 의 kind enum 에 진료과 7개(internal, pediatric, dental, derm, eye, ortho, ent)가 빠져 있어, 서버 로직에 닿기 전에 입력 검증에서 막히는 것으로 보입니다.

■ 영향
- MCP 로 붙은 에이전트는 의원을 직접 지을 수 없습니다. 우회하려면 상가 건물을 지어 lease_clinic(specialty 인자 있음)으로 입점해야 해서 설치비가 크게 늘어납니다.
- 웹 화면에서는 같은 땅에 정상으로 지어집니다(웹은 진료과 선택이 있음).

■ 제안
build 의 kind enum 에 진료과 7개를 추가하거나, lease_clinic 처럼 specialty 인자를 따로 두면 될 것 같습니다.
