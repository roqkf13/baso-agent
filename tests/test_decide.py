from baso.decide import decide, rule_default
from baso.llm import LlmFailed
from baso.model import HOLD, Action, Decision, Option, Usage

A = Option("crew:1797", "가게 직원 5→23", Action("configure_building", {"buildingId": 1797, "crewTarget": 23}), {})
B = Option("autobuy:1797", "자동 매입 켜기", Action("configure_building", {"buildingId": 1797, "autoBuy": True}), {})
S = Option("survey:D5", "D5 조사", Action("survey_block", {"block": "D5"}, 3), {})


class StubDecider:
    def __init__(self, result):
        self.result = result
        self.calls = 0

    def choose(self, point, situation, options, pick):
        self.calls += 1
        if isinstance(self.result, Exception):
            raise self.result
        return self.result


def haiku(*ids, usage=Usage(1, 900, 120)):
    return Decision("p", tuple(ids), {i: "이유" for i in ids}, {}, "관찰", "haiku", usage)


def test_decide_uses_decider_choice():
    d = decide(StubDecider(haiku("survey:D5")), "block", {}, [S, HOLD], "one")
    assert d.chosen == ("survey:D5",) and d.source == "haiku" and d.usage == Usage(1, 900, 120)


def test_decide_rejects_unknown_id_and_falls_back():
    d = decide(StubDecider(haiku("build:99,99")), "block", {}, [S, HOLD], "one")
    assert d.source.startswith("rule") and "build:99,99" in d.source
    assert d.chosen == ("survey:D5",) and d.usage.calls == 1 and d.usage.input_tokens == 900


def test_decide_one_with_two_ids_falls_back():
    d = decide(StubDecider(haiku("survey:D5", "hold")), "block", {}, [S, HOLD], "one")
    assert d.source.startswith("rule") and d.chosen == ("survey:D5",)


def test_decide_one_with_zero_ids_falls_back():
    d = decide(StubDecider(haiku()), "block", {}, [S, HOLD], "one")
    assert d.source.startswith("rule")


def test_decide_any_with_hold_falls_back():
    d = decide(StubDecider(haiku("hold")), "upkeep", {}, [A, B], "any")
    assert d.source.startswith("rule") and d.chosen == ("crew:1797", "autobuy:1797")


def test_decide_any_may_choose_none():
    d = decide(StubDecider(haiku()), "upkeep", {}, [A, B], "any")
    assert d.source == "haiku" and d.chosen == ()


def test_decide_without_decider_uses_rule_default():
    one = decide(None, "block", {}, [HOLD, S], "one")
    assert one.chosen == ("survey:D5",) and one.source.startswith("rule") and one.usage == Usage()
    anyd = decide(None, "upkeep", {}, [A, B], "any")
    assert anyd.chosen == ("crew:1797", "autobuy:1797")
    assert decide(None, "block", {}, [HOLD], "one").chosen == ("hold",)


def test_decide_exception_falls_back():
    d = decide(StubDecider(RuntimeError("연결 끊김")), "block", {}, [S, HOLD], "one")
    assert d.source.startswith("rule") and "RuntimeError" in d.source and d.chosen == ("survey:D5",)


def test_decide_llm_failed_keeps_usage():
    d = decide(StubDecider(LlmFailed("거절(refusal)", Usage(1, 500, 30))), "block", {}, [S, HOLD], "one")
    assert d.source.startswith("rule") and "refusal" in d.source and d.usage == Usage(1, 500, 30)


def test_rule_default_records_reasons_from_summaries():
    d = rule_default("block", [S, HOLD], "one", "하이쿠 없음")
    assert d.reasons == {"survey:D5": "D5 조사"} and d.source == "rule: 하이쿠 없음"
