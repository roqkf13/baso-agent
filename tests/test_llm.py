import json
from types import SimpleNamespace

import pytest

from baso.llm import MODEL, HaikuDecider, LlmFailed, make_decider
from baso.model import HOLD, Action, Option, Usage

S = Option("survey:D5", "D5 조사 — 평균 유동 낮 205 · 밤 100", Action("survey_block", {"block": "D5"}, 3), {"avgDay": 205})


class FakeMessages:
    def __init__(self, response):
        self.response = response
        self.kwargs = None

    def create(self, **kwargs):
        self.kwargs = kwargs
        if isinstance(self.response, Exception):
            raise self.response
        return self.response


def response(payload, stop="end_turn", inp=1200, out=300):
    text = payload if isinstance(payload, str) else json.dumps(payload, ensure_ascii=False)
    return SimpleNamespace(stop_reason=stop, content=[SimpleNamespace(type="thinking", thinking=""), SimpleNamespace(type="text", text=text)],
                           usage=SimpleNamespace(input_tokens=inp, output_tokens=out))


def decider(resp):
    msgs = FakeMessages(resp)
    return HaikuDecider("sk-ant-api03-SECRETKEY", client=SimpleNamespace(messages=msgs)), msgs


GOOD = {"observation": "현금 2,500만, 행동력 10",
        "chosen": [{"reason": "유동 305로 가장 많다", "id": "survey:D5"}],
        "rejected": [{"reason": "지금은 넓힐 때", "id": "hold"}]}


def test_haiku_decider_sends_model_schema_and_counts_tokens():
    d, msgs = decider(response(GOOD))
    out = d.choose("block", {"현금": 25_000_000}, [S, HOLD], "one")
    k = msgs.kwargs
    assert k["model"] == MODEL == "claude-haiku-5-5"
    assert k["output_config"]["effort"] == "medium" and k["output_config"]["format"]["type"] == "json_schema"
    schema = k["output_config"]["format"]["schema"]
    assert schema["additionalProperties"] is False
    assert schema["properties"]["chosen"]["items"]["properties"]["id"]["enum"] == ["survey:D5", "hold"]
    assert "temperature" not in k and k["max_tokens"] == 8000
    body = k["messages"][0]["content"]
    assert "survey:D5" in body and "25000000" in body and "하나만" in body
    assert out.chosen == ("survey:D5",) and out.reasons == {"survey:D5": "유동 305로 가장 많다"}
    assert out.rejected == {"hold": "지금은 넓힐 때"} and out.observation.startswith("현금")
    assert out.source == "haiku" and out.usage == Usage(1, 1200, 300)


def test_haiku_decider_any_prompt_and_enum_excludes_hold():
    d, msgs = decider(response({**GOOD, "chosen": [], "rejected": []}))
    d.choose("upkeep", {}, [S], "any")
    k = msgs.kwargs
    assert k["output_config"]["format"]["schema"]["properties"]["chosen"]["items"]["properties"]["id"]["enum"] == ["survey:D5"]
    assert "0개 이상" in k["messages"][0]["content"]


@pytest.mark.parametrize("stop", ["refusal", "max_tokens"])
def test_haiku_decider_raises_llm_failed_with_usage_on_bad_stop(stop):
    d, _ = decider(response(GOOD, stop=stop, inp=700, out=8000))
    with pytest.raises(LlmFailed) as e:
        d.choose("block", {}, [S, HOLD], "one")
    assert stop in e.value.why and e.value.usage == Usage(1, 700, 8000)


def test_haiku_decider_raises_llm_failed_on_bad_json():
    d, _ = decider(response("{이건 JSON 아님"))
    with pytest.raises(LlmFailed) as e:
        d.choose("block", {}, [S, HOLD], "one")
    assert "JSON" in e.value.why and e.value.usage.calls == 1


def test_haiku_decider_masks_api_key_in_errors():
    d, _ = decider(RuntimeError("bad key sk-ant-api03-SECRETKEY rejected"))
    with pytest.raises(LlmFailed) as e:
        d.choose("block", {}, [S, HOLD], "one")
    assert "SECRETKEY" not in e.value.why and "RuntimeError" in e.value.why and e.value.usage == Usage()


def test_make_decider_none_without_key():
    assert make_decider({}) is None
    assert make_decider({"CLAUDE_API_KEY": "  "}) is None
    assert isinstance(make_decider({"CLAUDE_API_KEY": "sk-ant-x"}), HaikuDecider)


def test_system_prompt_says_land_is_value_neutral():
    from baso.llm import SYSTEM
    assert "땅은 산 값" in SYSTEM and "NPC" in SYSTEM


def test_system_prompt_says_upkeep_costs_no_action_points():
    from baso.llm import SYSTEM
    assert "행동력이 들지 않" in SYSTEM


def test_system_prompt_explains_investment_choice():
    # 투자처는 에이전트가 고른다 — 실측 월 수익률로 견주고, 시장이 이미 채워졌는지 · 인력 · 한 수익원 쏠림을 본다
    from baso.llm import SYSTEM
    for phrase in ("투자처", "월 수익률", "시장 조사", "도시 밖으로 감", "한 가지 수익원", "작은 규모"):
        assert phrase in SYSTEM, phrase
    assert "AI 전용" not in SYSTEM     # 실제 회사에는 주인이 있다


def test_system_prompt_weighs_idle_cash_against_build_loss():
    # 첫 실전(2026-12-17): 「유휴 현금은 가치를 늘리지 않는다」만 보고 남는 수요 17명인 성형외과를 지었다 — 반대쪽 무게도 적는다
    from baso.llm import SYSTEM
    assert "현금으로 두는 것보다 나쁘다" in SYSTEM and "관망도" in SYSTEM


def test_write_uses_given_system_prompt_for_review():
    from baso.llm import OWNER_SYSTEM, REVIEW_SYSTEM
    d, msgs = decider(response({"observation": "o", "lessons": []}))
    out, usage = d.write("되돌아보기", {"오늘(게임 일)": 230}, {"type": "object"}, system=REVIEW_SYSTEM)
    assert out == {"observation": "o", "lessons": []} and usage.calls == 1
    assert msgs.kwargs["system"] == REVIEW_SYSTEM and msgs.kwargs["model"] == MODEL
    d.write("보고서", {}, {"type": "object"})
    assert msgs.kwargs["system"] == OWNER_SYSTEM            # 안 주면 주인 응대용 그대로


def test_prompts_explain_lessons_and_adjustment_history():
    # 같은 가게 직원을 늘렸다 줄였다 되풀이했다(2026-12-17) — 이력과 교훈을 읽는 법을 지침에 적는다
    from baso.llm import REVIEW_SYSTEM, SYSTEM
    assert "내가 남긴 교훈" in SYSTEM and "최근 조정과 실적" in SYSTEM
    assert "목표" in REVIEW_SYSTEM and "교훈" in REVIEW_SYSTEM
