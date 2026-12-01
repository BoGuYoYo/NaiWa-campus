"""Phase 2 验收测试：全员跨路线危机弧线、日常陪伴支持度与全员毕业总结。"""

from __future__ import annotations

import pytest

from game.core.state import GameState, npc_arc_status
from game.sim import simulator
from game.sim.strategies import FixedStrategy
from game.systems import spec_data
from game.systems.content_db import ContentError


class _MediocreSaveAllThree(FixedStrategy):
    """主线走平平无奇，在 S5 主动为三位 NPC 分别共情救场。"""

    def __init__(self) -> None:
        super().__init__("mediocre_save_all", spec_data.STRATEGIES["mediocre"])
        self._targets = ["npc_sumo", "npc_chenlang", "npc_xiaoyou"]

    def next_action(self, state: GameState, services):
        if state.day_index >= spec_data.ARC_CRISIS_START_DAY:
            for npc_id in list(self._targets):
                if npc_arc_status(state, npc_id) != "wavering":
                    continue
                ok, _ = services.relationships.can_talk(state, npc_id)
                if ok:
                    self._targets.remove(npc_id)
                    return "talk", npc_id
        return super().next_action(state, services)


def test_all_three_npcs_enter_wavering_and_abandon_on_calendar_boundaries(state, calendar):
    state.day_index = 7
    calendar.end_day(state)
    for npc_id in spec_data.NPC_IDS:
        assert npc_arc_status(state, npc_id) == "wavering"

    state.pending_event_id = None
    state.phase = "campus"
    state.day_index = 11
    calendar.end_day(state)
    for npc_id in spec_data.NPC_IDS:
        assert npc_arc_status(state, npc_id) == "abandoned"


def test_sumo_social_gate_and_club_support(state, relationship, activity, events):
    state.day_index = 8
    state.stats["social"] = 20
    state.flags.add(spec_data.ARC_SUMO_WAVERING_FLAG)

    view = events.get_view(state, "arc_sumo_crisis")
    choices = {c.choice_id: c for c in view.choices}
    assert choices["empathy"].enabled is False
    assert choices["simple_comfort"].enabled is True
    assert choices["encourage_quit"].enabled is True
    with pytest.raises(ContentError, match="E_CHOICE_LOCKED"):
        events.choose(state, "arc_sumo_crisis", "empathy")

    # 选择简单安慰 + 参加社团日常陪伴 -> 重拾干劲
    talk_res = relationship.talk(state, "npc_sumo")
    assert talk_res.triggered_event_id == "arc_sumo_crisis"
    events.choose(state, "arc_sumo_crisis", "simple_comfort")
    assert npc_arc_status(state, "npc_sumo") == "wavering"

    club_res = activity.start(state, "join_club")
    assert club_res.ok
    assert spec_data.ARC_SUMO_PERSISTED_FLAG in club_res.added_flags
    assert "act.join_club.arc_sumo_persisted" in club_res.text_ids
    assert npc_arc_status(state, "npc_sumo") == "persisted"


def test_sumo_followup_talk_and_quit_branches(state, relationship, events):
    state.day_index = 8
    state.flags.add(spec_data.ARC_SUMO_WAVERING_FLAG)
    events.choose(state, "arc_sumo_crisis", "simple_comfort")

    res = relationship.talk(state, "npc_sumo")
    assert res.triggered_event_id == "arc_sumo_followup"
    events.choose(state, "arc_sumo_followup", "let_go")
    assert npc_arc_status(state, "npc_sumo") == "abandoned"


@pytest.mark.parametrize("activity_id,expected_text", [
    ("create_work", "act.create_work.arc_xiaoyou_persisted"),
    ("play_games", "act.play_games.arc_xiaoyou_persisted"),
])
def test_xiaoyou_gates_and_daily_support_activities(
    state, relationship, activity, events, activity_id, expected_text
):
    state.day_index = 8
    state.stats["social"] = 15
    state.stats["interest"] = 20
    state.flags.add(spec_data.ARC_XIAOYOU_WAVERING_FLAG)

    locked = events.get_view(state, "arc_xiaoyou_crisis")
    assert next(c for c in locked.choices if c.choice_id == "empathy").enabled is False

    # 仅兴趣 >= 25（无需社交 25+ 或恋爱线好感）也可解锁共情选项
    state.stats["interest"] = 25
    unlocked = events.get_view(state, "arc_xiaoyou_crisis")
    assert next(c for c in unlocked.choices if c.choice_id == "empathy").enabled is True

    # 改为走简单安慰 + 日常陪伴（画画 / 打游戏）
    talk_res = relationship.talk(state, "npc_xiaoyou")
    assert talk_res.triggered_event_id == "arc_xiaoyou_crisis"
    events.choose(state, "arc_xiaoyou_crisis", "simple_comfort")

    act_res = activity.start(state, activity_id)
    assert act_res.ok
    assert spec_data.ARC_XIAOYOU_PERSISTED_FLAG in act_res.added_flags
    assert expected_text in act_res.text_ids
    assert npc_arc_status(state, "npc_xiaoyou") == "persisted"


def test_xiaoyou_followup_talk_persists(state, relationship, events):
    state.day_index = 9
    state.flags.add(spec_data.ARC_XIAOYOU_WAVERING_FLAG)
    events.choose(state, "arc_xiaoyou_crisis", "simple_comfort")
    res = relationship.talk(state, "npc_xiaoyou")
    assert res.triggered_event_id == "arc_xiaoyou_followup"
    events.choose(state, "arc_xiaoyou_followup", "keep_going")
    assert npc_arc_status(state, "npc_xiaoyou") == "persisted"


def test_strategy_runs_produce_expected_cross_route_npc_outcomes():
    tech = simulator.run("tech_master", 42)
    assert tech["ending_id"] == "ending_tech_master"
    assert "npc_outcome:npc_sumo:persisted" in tech["highlights"]
    assert "npc_outcome:npc_chenlang:abandoned" in tech["highlights"]
    assert "npc_outcome:npc_xiaoyou:abandoned" in tech["highlights"]

    romance = simulator.run("romance_nailong", 42)
    assert romance["ending_id"] == "ending_romance_nailong"
    assert "npc_outcome:npc_xiaoyou:persisted" in romance["highlights"]
    assert "npc_outcome:npc_sumo:abandoned" in romance["highlights"]
    assert "npc_outcome:npc_chenlang:abandoned" in romance["highlights"]


def test_cross_route_mediocre_can_save_all_three_npcs():
    report = simulator.run(_MediocreSaveAllThree(), seed=42)
    assert report["ending_id"] == "ending_mediocre"
    for npc_id in spec_data.NPC_IDS:
        assert f"npc_outcome:{npc_id}:persisted" in report["highlights"]


def test_legacy_v2_partial_arc_flags_preserve_completed_and_normalize_missing():
    raw = GameState(day_index=12).to_dict()
    raw["flags"] = [spec_data.ARC_SUMO_PERSISTED_FLAG]
    restored = GameState.from_dict(raw)
    assert npc_arc_status(restored, "npc_sumo") == "persisted"
    assert npc_arc_status(restored, "npc_chenlang") == "abandoned"
    assert npc_arc_status(restored, "npc_xiaoyou") == "abandoned"
