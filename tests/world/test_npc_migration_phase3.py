"""Phase 3 验收测试：低谷期 NPC 室外迁移、动态交互点与场景切换联动。"""

from __future__ import annotations

import pytest

from game import config
from game.app import NaiwaApp, apply_prc
from game.core.event_bus import TOPIC_DAY_ENDED, TOPIC_EVENT_FINISHED
from game.core.state import NPC_IDS, OPENING_NPCS_ACTIVE, GameState, npc_arc_status
from game.systems import spec_data
from game.world.collision import PLAYER_HALF
from game.world.interaction_service import E_WRONG_PHASE, InteractionService
from game.world.map_data import CAMPUS_SCENE, MapData, MapDataError
from game.world.trigger_zone import candidate_distance, make_candidates


NPC_BUILDING = {
    "npc_chenlang": ("loc_library", "ia_npc_chenlang", spec_data.ARC_CHENLANG_WAVERING_FLAG, spec_data.ARC_CHENLANG_PERSISTED_FLAG),
    "npc_sumo": ("loc_clubroom", "ia_npc_sumo", spec_data.ARC_SUMO_WAVERING_FLAG, spec_data.ARC_SUMO_PERSISTED_FLAG),
    "npc_xiaoyou": ("loc_canteen", "ia_npc_xiaoyou", spec_data.ARC_XIAOYOU_WAVERING_FLAG, spec_data.ARC_XIAOYOU_PERSISTED_FLAG),
}


def test_outdoor_crisis_spots_loaded_from_map_and_walkable(map_data):
    spots = {spot.npc_id: spot for spot in map_data.outdoor_crisis_spots}
    assert set(spots) == set(NPC_IDS)

    static_campus = map_data.interactables_for(CAMPUS_SCENE)
    for npc_id, spot in spots.items():
        # 站位在室外地图可通行区（不卡进建筑/道具碰撞体）
        assert not map_data.is_blocked(CAMPUS_SCENE, spot.x, spot.y, half=PLAYER_HALF), npc_id
        # 周围至少多个方向留有玩家接近空间（<= 交互半径）
        walkable_approaches = sum(
            not map_data.is_blocked(CAMPUS_SCENE, spot.x + dx, spot.y + dy, half=PLAYER_HALF)
            for dx, dy in ((0.0, -0.9), (0.0, 0.9), (-0.9, 0.0), (0.9, 0.0))
        )
        assert walkable_approaches >= 3, f"{npc_id} 周围缺乏可执行接近路线"
        # 不与室外静态交互点（建筑门/活动/检视/存档点）重叠触发范围
        for ia in static_campus:
            dist = ((spot.x - ia.x) ** 2 + (spot.y - ia.y) ** 2) ** 0.5
            assert dist > max(spot.radius, ia.radius), f"{npc_id} 与 {ia.id} 触发圈重叠"

    # 静态 interactables 保持原契约（室外零静态 NPC）
    assert all(ia.type != "npc" for ia in static_campus)


def test_map_data_rejects_invalid_crisis_spots():
    import json

    content_dir = config.resource_root() / "content"
    raw_map = json.loads((content_dir / "world" / "map.json").read_text(encoding="utf-8"))
    raw_ia = json.loads((content_dir / "world" / "interactables.json").read_text(encoding="utf-8"))

    # 越界坐标
    bad = json.loads(json.dumps(raw_map))
    bad["outdoor"]["crisis_npc_marks"][0]["x"] = -1.0
    with pytest.raises(MapDataError, match="室外地图之外"):
        MapData(bad, raw_ia)

    # 非正数半径
    bad = json.loads(json.dumps(raw_map))
    bad["outdoor"]["crisis_npc_marks"][0]["radius"] = 0.0
    with pytest.raises(MapDataError, match="必须为正数"):
        MapData(bad, raw_ia)

    # 重复 npc_id
    bad = json.loads(json.dumps(raw_map))
    bad["outdoor"]["crisis_npc_marks"].append(dict(bad["outdoor"]["crisis_npc_marks"][0]))
    with pytest.raises(MapDataError, match="重复"):
        MapData(bad, raw_ia)


@pytest.mark.parametrize("npc_id", NPC_IDS)
def test_candidates_and_interaction_migrate_between_indoor_and_campus(map_data, npc_id):
    building_id, indoor_ia_id, wavering_flag, persisted_flag = NPC_BUILDING[npc_id]
    crisis_ia_id = f"ia_crisis_{npc_id}"
    calls: list[str] = []

    class _FakeRel:
        @staticmethod
        def can_talk(_state, _target):
            return True, None

        @staticmethod
        def preview(_state, _target):
            return {"energy": -10}

        @staticmethod
        def talk(_state, target):
            calls.append(target)
            return {"target": target}

    service = InteractionService(map_data, relationship_service=_FakeRel())
    state = GameState(day_index=8)

    # 未进入动摇期：只在室内，不在室外
    assert indoor_ia_id in {c.id for c in make_candidates(map_data, building_id, state)}
    assert crisis_ia_id not in {c.id for c in make_candidates(map_data, CAMPUS_SCENE, state)}

    # 进入低谷期：从室内撤出，出现在室外危机站位并可正常触发 talk
    state.flags.add(wavering_flag)
    assert indoor_ia_id not in {c.id for c in make_candidates(map_data, building_id, state)}
    campus_cands = {c.id: c for c in make_candidates(map_data, CAMPUS_SCENE, state)}
    assert crisis_ia_id in campus_cands
    spot = map_data.crisis_spot_for_npc(npc_id)
    assert candidate_distance(campus_cands[crisis_ia_id], spot.x, spot.y) == pytest.approx(0.0)

    state.world.location_id = building_id
    blocked = service.interact(state, indoor_ia_id)
    assert blocked.kind == "blocked"
    assert blocked.payload == E_WRONG_PHASE

    state.world.location_id = campus_cands[crisis_ia_id].interactable.location_id
    view = service.query(state, crisis_ia_id)
    assert view.enabled
    assert view.label_text_id == f"npc.{npc_id.removeprefix('npc_')}.talk_prompt_wavering"
    ok = service.interact(state, crisis_ia_id)
    assert ok.kind == "npc"
    assert calls == [npc_id]

    # 解决后退出室外危机站位，室内恢复
    state.flags.discard(wavering_flag)
    state.flags.add(persisted_flag)
    assert crisis_ia_id not in {c.id for c in make_candidates(map_data, CAMPUS_SCENE, state)}
    assert indoor_ia_id in {c.id for c in make_candidates(map_data, building_id, state)}


def test_multiple_wavering_npcs_all_appear_on_campus_simultaneously(map_data):
    state = GameState(day_index=8)
    state.flags.update({
        spec_data.ARC_CHENLANG_WAVERING_FLAG,
        spec_data.ARC_SUMO_WAVERING_FLAG,
        spec_data.ARC_XIAOYOU_WAVERING_FLAG,
    })
    ids = {c.id for c in make_candidates(map_data, CAMPUS_SCENE, state)}
    assert {f"ia_crisis_{npc_id}" for npc_id in NPC_IDS}.issubset(ids)


@pytest.fixture(scope="module")
def app(tmp_path_factory):
    config.set_user_dir(tmp_path_factory.mktemp("npc_migration_phase3"))
    options = config.Options(offscreen=True, windowed=(1280, 600))
    apply_prc(options, config.Settings())
    instance = NaiwaApp(options)
    _settle(instance)
    try:
        yield instance
    finally:
        instance.scenes.pop_all()
        if instance.scenes.base_scene is not None:
            instance.scenes._exit(instance.scenes.base_scene)
        instance.stop_audio()
        instance.destroy()
        config.set_user_dir(None)


def _settle(app):
    for _ in range(4):
        if not app.scenes.is_transitioning():
            return
        app.scenes.update(0.3)
    raise AssertionError("场景切换没有结束")


@pytest.mark.gui
def test_day0_opening_npcs_remain_separate_from_crisis_migration(app):
    state = app.flow.new_game(seed=42, skip_intro=True)
    _settle(app)
    assert OPENING_NPCS_ACTIVE in state.flags
    campus = app.scenes.base_scene
    assert campus.scene_id == CAMPUS_SCENE
    assert len(campus._npc_cards) == 2
    assert all(card.is_hidden() for _bid, card, _pos in campus._npc_bubbles)
    assert not any(c.id.startswith("ia_crisis_") for c in campus.candidates)


@pytest.mark.gui
def test_campus_crisis_talk_event_choice_refreshes_npc_and_candidates_live(app):
    state = app.flow.new_game(seed=42, skip_intro=True)
    _settle(app)
    state.flags.discard(OPENING_NPCS_ACTIVE)
    state.day_index = 8
    state.energy = 100
    state.stats["social"] = 40
    state.relationships["npc_chenlang"] = 40
    state.flags.add(spec_data.ARC_CHENLANG_WAVERING_FLAG)

    spot = app.map_data.crisis_spot_for_npc("npc_chenlang")
    app.scenes.change("CampusScene", spawn="loc_plaza", state=state, position=(spot.x, spot.y - 0.6, "n"))
    _settle(app)
    campus = app.scenes.base_scene

    assert len(campus._npc_cards) == 1
    assert any(bid == "npc_chenlang" and not card.is_hidden() for bid, card, _pos in campus._npc_bubbles)
    assert campus.tracker.active_id == "ia_crisis_npc_chenlang"
    assert campus.prompt.visible

    # 按 E 交谈 -> ResultPanel -> 关闭后进入危机事件 EventScene
    campus._on_interact()
    assert app.scenes.overlays[-1][0] == "ResultPanel"
    app.scenes.overlays[-1][1]._close()
    assert app.scenes.overlays[-1][0] == "EventScene"
    event_adapter = app.scenes.overlays[-1][1]
    assert event_adapter._event_id == "arc_chenlang_crisis"

    # 先选 simple_comfort：仍处于 wavering，室外立牌与气泡保留
    event_adapter._choose("arc_chenlang_crisis", "simple_comfort")
    event_adapter._finished("arc_chenlang_crisis")
    assert npc_arc_status(state, "npc_chenlang") == "wavering"
    assert len(campus._npc_cards) == 1
    assert any(bid == "npc_chenlang" and not card.is_hidden() for bid, card, _pos in campus._npc_bubbles)
    assert any(c.id == "ia_crisis_npc_chenlang" for c in campus.candidates)

    # 再推进到次日并在原地点交谈 -> 触发后续追问事件并选 keep_going：同场转入 persisted，立牌/气泡/交互点当场清场
    state.day_index = 9
    state.talked_today.clear()
    state.energy = 100
    campus.interaction._last_interact = -10.0
    campus._on_interact()
    assert app.scenes.overlays[-1][0] == "ResultPanel"
    app.scenes.overlays[-1][1]._close()
    assert app.scenes.overlays[-1][0] == "EventScene"
    event_adapter_2 = app.scenes.overlays[-1][1]
    assert event_adapter_2._event_id == "arc_chenlang_followup"
    event_adapter_2._choose("arc_chenlang_followup", "keep_going")
    event_adapter_2._finished("arc_chenlang_followup")

    assert npc_arc_status(state, "npc_chenlang") == "persisted"
    assert campus._npc_cards == []
    assert campus._npc_bubbles == []
    assert not any(c.id == "ia_crisis_npc_chenlang" for c in campus.candidates)
    assert campus.tracker.active_id is None
    assert not campus.prompt.visible

    # 回到图书馆：李振兴已返回室内常规站位且无感叹号气泡
    app.scenes.change("InteriorScene", building_id="loc_library", state=state)
    _settle(app)
    room = app.scenes.base_scene
    assert len(room._npc_cards) == 1
    assert all(card.is_hidden() for _bid, card, _pos in room._npc_bubbles)


@pytest.mark.gui
def test_bus_events_resync_campus_migration_state(app):
    state = app.flow.new_game(seed=42, skip_intro=True)
    _settle(app)
    state.flags.discard(OPENING_NPCS_ACTIVE)

    app.scenes.change("CampusScene", spawn="loc_gate", state=state)
    _settle(app)
    campus = app.scenes.base_scene
    assert campus._npc_cards == []

    # 模拟在室外场景期间迎来第 8 天（进入动摇期）
    state.day_index = 8
    state.flags.add(spec_data.ARC_SUMO_WAVERING_FLAG)
    app.bus.emit(TOPIC_DAY_ENDED, day=8)
    assert len(campus._npc_cards) == 1
    assert any(bid == "npc_sumo" and not card.is_hidden() for bid, card, _pos in campus._npc_bubbles)
    assert any(c.id == "ia_crisis_npc_sumo" for c in campus.candidates)

    # 模拟事件结束转为放弃，室外危机站位即时撤销
    state.flags.discard(spec_data.ARC_SUMO_WAVERING_FLAG)
    state.flags.add(spec_data.ARC_SUMO_ABANDONED_FLAG)
    app.bus.emit(TOPIC_EVENT_FINISHED, event_id="arc_sumo_crisis")
    assert campus._npc_cards == []
    assert not any(c.id == "ia_crisis_npc_sumo" for c in campus.candidates)


@pytest.mark.gui
def test_support_activity_inside_building_immediately_restores_npc_on_result(app):
    state = app.flow.new_game(seed=42, skip_intro=True)
    _settle(app)
    state.flags.discard(OPENING_NPCS_ACTIVE)
    state.day_index = 8
    state.energy = 100
    state.flags.update({spec_data.ARC_CHENLANG_WAVERING_FLAG, spec_data.ARC_CHENLANG_COMFORTED_FLAG})

    # 进图书馆时李振兴仍在室外低谷站位；就地自习达成支持后，TOPIC_ACTIVITY_DONE 应立即将其恢复回室内
    app.scenes.change("InteriorScene", building_id="loc_library", state=state)
    _settle(app)
    room = app.scenes.base_scene
    assert room._npc_cards == []
    assert not any(c.id == "ia_npc_chenlang" for c in room.candidates)

    ox, oy = app.map_data.interior("loc_library").origin
    desk = app.map_data.interactable("ia_reading_desk")
    room.player.teleport(ox + desk.x, oy + desk.y)
    room._refresh_prompt(force=True)
    room._on_interact()

    assert npc_arc_status(state, "npc_chenlang") == "persisted"
    assert len(room._npc_cards) == 1
    assert any(c.id == "ia_npc_chenlang" for c in room.candidates)
    assert all(card.is_hidden() for _bid, card, _pos in room._npc_bubbles)
    app.scenes.overlays[-1][1]._close()
