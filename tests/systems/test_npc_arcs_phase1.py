"""Phase 1 验收测试：李振兴（npc_chenlang）跨路线危机弧线与社交门槛。

覆盖设计文档第 5 节对照组 A / B / C 以及简单安慰、日常陪伴、二次交谈、
劝退分支、关系阶段优先级与存档兼容。
"""

from __future__ import annotations

import json

import pytest

from game.core.save_manager import SaveManager
from game.core.state import GameState, npc_arc_status
from game.sim import simulator
from game.sim.strategies import FixedStrategy
from game.systems import spec_data
from game.systems.content_db import ContentError


class _TechMasterWithS5ChenlangIntervention(FixedStrategy):
    """对照组 A：主线走 tech_master，在 S5 主动找低谷期李振兴共情交心。"""

    def __init__(self) -> None:
        super().__init__("tech_master_help_chenlang", spec_data.STRATEGIES["tech_master"])
        self._intervened = False

    def next_action(self, state: GameState, services):
        if (
            not self._intervened
            and state.day_index >= spec_data.ARC_CRISIS_START_DAY
            and npc_arc_status(state, "npc_chenlang") == "wavering"
        ):
            ok, _ = services.relationships.can_talk(state, "npc_chenlang")
            if ok:
                self._intervened = True
                return "talk", "npc_chenlang"
        return super().next_action(state, services)


def test_chenlang_arc_lifecycle_on_calendar_boundaries(state, calendar):
    assert npc_arc_status(state, "npc_chenlang") == "pursuing"

    # S4 末（day_index 7 -> 8）静默进入动摇期，且不抢占学期事件
    state.day_index = 7
    res_s4 = calendar.end_day(state)
    assert res_s4.semester_event_id == "sem_4_sports_meet"
    assert state.pending_event_id == "sem_4_sports_meet"
    assert npc_arc_status(state, "npc_chenlang") == "wavering"
    assert spec_data.ARC_CHENLANG_WAVERING_FLAG in state.flags

    # 模拟结算完 sem_4 后进入 S6 末（day_index 11 -> 12）
    state.pending_event_id = None
    state.phase = "campus"
    state.day_index = 11
    res_s6 = calendar.end_day(state)
    assert res_s6.semester_event_id == "sem_6_lab_invite"
    assert npc_arc_status(state, "npc_chenlang") == "abandoned"
    assert spec_data.ARC_CHENLANG_ABANDONED_FLAG in state.flags
    assert spec_data.ARC_CHENLANG_WAVERING_FLAG not in state.flags


def test_control_group_a_cross_route_save_chenlang():
    """对照组 A：主线走 tech_master，S5 社交>=25 共情交心 -> 技术大牛 + 李振兴上岸。"""
    report = simulator.run(_TechMasterWithS5ChenlangIntervention(), seed=42)
    final = report["final"]
    assert report["ending_id"] == "ending_tech_master"
    assert spec_data.ARC_CHENLANG_PERSISTED_FLAG in final["flags"]
    assert spec_data.ARC_CHENLANG_WAVERING_FLAG not in final["flags"]
    assert "arc_chenlang_crisis:empathy" in report["event_log"]
    assert "npc_outcome:npc_chenlang:persisted" in report["highlights"]


def test_control_group_b_cross_route_ignore_chenlang():
    """对照组 B：主线同样 tech_master，S5~S6 不管李振兴 -> 技术大牛 + 李振兴放弃。"""
    report = simulator.run("tech_master", seed=42)
    final = report["final"]
    assert report["ending_id"] == "ending_tech_master"
    assert spec_data.ARC_CHENLANG_ABANDONED_FLAG in final["flags"]
    assert spec_data.ARC_CHENLANG_WAVERING_FLAG not in final["flags"]
    assert "npc_outcome:npc_chenlang:abandoned" in report["highlights"]


def test_control_group_c_social_gate_locks_empathy_option(state, events):
    """对照组 C：social < 25 且 rel < 30 时共情深谈置灰锁定；达标后解锁。"""
    state.day_index = 8
    state.stats["social"] = 18
    state.relationships["npc_chenlang"] = 10
    state.flags.add(spec_data.ARC_CHENLANG_WAVERING_FLAG)

    view = events.get_view(state, "arc_chenlang_crisis")
    choices = {c.choice_id: c for c in view.choices}
    assert choices["empathy"].enabled is False
    assert choices["empathy"].lock_reason_id == "evt.arc_chenlang_crisis.lock.empathy"
    assert choices["simple_comfort"].enabled is True
    assert choices["encourage_quit"].enabled is True

    with pytest.raises(ContentError, match="E_CHOICE_LOCKED"):
        events.choose(state, "arc_chenlang_crisis", "empathy")

    # 满足任一门槛（社交 >= 25 或 关系 >= 30）即解锁
    state.relationships["npc_chenlang"] = 30
    unlocked_view = events.get_view(state, "arc_chenlang_crisis")
    assert next(c for c in unlocked_view.choices if c.choice_id == "empathy").enabled is True


def test_simple_comfort_with_followup_talk_persists(state, relationship, events):
    """低社交选择简单安慰后，S5~S6 二次交谈可触发追问并坚持考研。"""
    state.day_index = 8
    state.stats["social"] = 10
    state.relationships["npc_chenlang"] = 0
    state.flags.add(spec_data.ARC_CHENLANG_WAVERING_FLAG)

    first = relationship.talk(state, "npc_chenlang")
    assert first.triggered_event_id == "arc_chenlang_crisis"
    events.choose(state, "arc_chenlang_crisis", "simple_comfort")
    assert spec_data.ARC_CHENLANG_COMFORTED_FLAG in state.flags
    assert npc_arc_status(state, "npc_chenlang") == "wavering"

    # 次日再次交谈触发后续事件
    state.day_index = 9
    state.talked_today.clear()
    second = relationship.talk(state, "npc_chenlang")
    assert second.triggered_event_id == "arc_chenlang_followup"
    events.choose(state, "arc_chenlang_followup", "keep_going")
    assert npc_arc_status(state, "npc_chenlang") == "persisted"
    assert spec_data.ARC_CHENLANG_COMFORTED_FLAG not in state.flags


def test_simple_comfort_with_library_support_persists(state, relationship, activity, events, endings):
    """简单安慰配合日常图书馆陪伴 -> 自动扭转并避免 arc_* 污染 Top3 计数器。"""
    state.day_index = 8
    state.stats["social"] = 10
    state.flags.add(spec_data.ARC_CHENLANG_WAVERING_FLAG)

    first = relationship.talk(state, "npc_chenlang")
    assert first.triggered_event_id == "arc_chenlang_crisis"
    events.choose(state, "arc_chenlang_crisis", "simple_comfort")

    study = activity.start(state, "library_study")
    assert study.ok
    assert spec_data.ARC_CHENLANG_PERSISTED_FLAG in study.added_flags
    assert "act.library_study.arc_chenlang_persisted" in study.text_ids
    assert npc_arc_status(state, "npc_chenlang") == "persisted"

    # 内部支持计数不污染毕业 Top3 计数器展示
    state.stats["academic"] = 50
    ending = endings.evaluate(state)
    assert not any(h.startswith("arc_chenlang_support") for h in ending.highlights)
    assert "npc_outcome:npc_chenlang:persisted" in ending.highlights


def test_simple_comfort_without_followup_or_support_abandons_at_s6(state, calendar, events):
    """只做简单安慰但后续零陪伴零交谈 -> S6 末判定为放弃。"""
    state.day_index = 11
    state.flags.add(spec_data.ARC_CHENLANG_WAVERING_FLAG)
    events.choose(state, "arc_chenlang_crisis", "simple_comfort")

    calendar.end_day(state)
    assert npc_arc_status(state, "npc_chenlang") == "abandoned"


def test_encourage_quit_marks_abandoned_immediately(state, events):
    state.day_index = 8
    state.flags.add(spec_data.ARC_CHENLANG_WAVERING_FLAG)
    events.choose(state, "arc_chenlang_crisis", "encourage_quit")
    assert npc_arc_status(state, "npc_chenlang") == "abandoned"
    assert spec_data.ARC_CHENLANG_WAVERING_FLAG not in state.flags


def test_crisis_takes_priority_over_relation_stage_and_roundtrips(state, relationship):
    """动摇期交谈优先触发危机交心事件；旗标可随 save_version=2 存档无损往返。"""
    state.day_index = 8
    state.relationships["npc_chenlang"] = 35
    state.flags.update({spec_data.met_npc_flag("npc_chenlang"), spec_data.ARC_CHENLANG_WAVERING_FLAG})

    restored = GameState.from_dict(state.to_dict())
    assert restored.save_version == 2
    assert npc_arc_status(restored, "npc_chenlang") == "wavering"

    result = relationship.talk(restored, "npc_chenlang")
    assert result.ok
    assert result.triggered_event_id == "arc_chenlang_crisis"
    assert "npc_chenlang_stage1" not in restored.flags


def _write_legacy_v2_save(saves: SaveManager, slot: str, *, day_index: int,
                          flags: list[str] | None = None,
                          social: int = 30) -> GameState:
    raw = GameState(day_index=day_index).to_dict()
    raw["flags"] = list(flags or [])
    raw["stats"]["social"] = social
    payload = {
        "save_version": 2,
        "saved_at": "2026-11-25T12:00:00+08:00",
        "game_version": "0.1.8",
        "reason": "manual",
        "flow_checkpoint": 1,
        "summary": {},
        "state": raw,
    }
    saves.path_for(slot).write_text(
        json.dumps(payload, ensure_ascii=False),
        encoding="utf-8",
    )
    return saves.load(slot)


@pytest.mark.parametrize("day_index", [8, 11])
def test_legacy_v2_save_in_crisis_window_normalizes_and_triggers_crisis(
    tmp_path, day_index, relationship, events, calendar, endings
):
    """旧版 v2 存档在 day_index == 8 / 11 载入时自动补齐 wavering 并可触发危机。"""
    saves = SaveManager(saves_root=tmp_path / "saves")
    loaded = _write_legacy_v2_save(saves, "slot_1", day_index=day_index, flags=["club_member"])

    assert npc_arc_status(loaded, "npc_chenlang") == "wavering"
    assert spec_data.ARC_CHENLANG_WAVERING_FLAG in loaded.flags
    assert GameState.from_dict(loaded.to_dict()).to_dict() == loaded.to_dict()

    talk_res = relationship.talk(loaded, "npc_chenlang")
    assert talk_res.ok
    assert talk_res.triggered_event_id == "arc_chenlang_crisis"

    events.choose(loaded, "arc_chenlang_crisis", "empathy")
    assert npc_arc_status(loaded, "npc_chenlang") == "persisted"

    # day_index == 11 结算进入 S7 时，已重拾状态不会被覆盖成 abandoned
    if day_index == 11:
        calendar.end_day(loaded)
        assert npc_arc_status(loaded, "npc_chenlang") == "persisted"

    loaded.stats["academic"] = 50
    ending = endings.evaluate(loaded)
    assert "npc_outcome:npc_chenlang:persisted" in ending.highlights


def test_legacy_v2_save_at_day_11_without_intervention_abandons_at_s6_end(
    tmp_path, calendar, endings
):
    """旧版 v2 存档在 day_index == 11 载入但不干预，S6 末自动转为 abandoned。"""
    saves = SaveManager(saves_root=tmp_path / "saves")
    loaded = _write_legacy_v2_save(saves, "slot_1", day_index=11)
    assert npc_arc_status(loaded, "npc_chenlang") == "wavering"

    calendar.end_day(loaded)
    assert loaded.day_index == 12
    assert npc_arc_status(loaded, "npc_chenlang") == "abandoned"
    loaded.stats["academic"] = 50
    assert "npc_outcome:npc_chenlang:abandoned" in endings.evaluate(loaded).highlights


def test_legacy_v2_save_at_day_12_normalizes_to_abandoned_consistently(
    tmp_path, relationship, endings
):
    """旧版 v2 存档在 day_index == 12 载入时直接补齐 abandoned，状态与毕业总结一致。"""
    saves = SaveManager(saves_root=tmp_path / "saves")
    loaded = _write_legacy_v2_save(saves, "slot_1", day_index=12)

    assert npc_arc_status(loaded, "npc_chenlang") == "abandoned"
    assert spec_data.ARC_CHENLANG_ABANDONED_FLAG in loaded.flags
    assert relationship.talk(loaded, "npc_chenlang").triggered_event_id is None

    loaded.stats["academic"] = 50
    ending = endings.evaluate(loaded)
    assert "npc_outcome:npc_chenlang:abandoned" in ending.highlights
    assert GameState.from_dict(loaded.to_dict()).to_dict() == loaded.to_dict()

    # 若存档已显式带有 persisted 终态旗标，归一化保持幂等不覆盖
    persisted = _write_legacy_v2_save(
        saves, "slot_2", day_index=12, flags=[spec_data.ARC_CHENLANG_PERSISTED_FLAG]
    )
    assert npc_arc_status(persisted, "npc_chenlang") == "persisted"
    assert "npc_outcome:npc_chenlang:persisted" in endings.evaluate(persisted).highlights
