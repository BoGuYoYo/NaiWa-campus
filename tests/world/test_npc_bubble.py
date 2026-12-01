"""Phase 2 交互提示、TabPanel 状态标签与 NPC 头顶感叹号气泡测试。"""

from __future__ import annotations

import pytest

from game import config
from game.app import NaiwaApp, apply_prc
from game.core.results import EndingResult
from game.core.state import OPENING_NPCS_ACTIVE, GameState
from game.sim.simulator import run
from game.ui.graduation_scene import GraduationScene
from game.ui.tab_panel import TabPanel
from game.world.interaction_service import InteractionService


def test_interaction_service_switches_prompt_when_npc_is_wavering(map_data):
    from game.world.interaction_service import E_WRONG_PHASE

    service = InteractionService(map_data)
    state = GameState(day_index=8)
    state.world.location_id = "loc_library"

    normal = service.query(state, "ia_npc_chenlang")
    assert normal.enabled
    assert normal.label_text_id == "npc.chenlang.talk_prompt"
    assert service.query(state, "ia_crisis_npc_chenlang").reason_code == E_WRONG_PHASE

    # 低谷期迁移至室外广场：室内交互点失效，室外危机交互点激活并显示关心提示
    state.flags.add("arc_chenlang_wavering")
    indoor_while_wavering = service.query(state, "ia_npc_chenlang")
    assert not indoor_while_wavering.enabled
    assert indoor_while_wavering.reason_code == E_WRONG_PHASE

    state.world.location_id = "loc_plaza"
    wavering = service.query(state, "ia_crisis_npc_chenlang")
    assert wavering.enabled
    assert wavering.label_text_id == "npc.chenlang.talk_prompt_wavering"

    # 重拾信念后退回日常室内站位
    state.flags.discard("arc_chenlang_wavering")
    state.flags.add("arc_chenlang_persisted")
    assert service.query(state, "ia_crisis_npc_chenlang").reason_code == E_WRONG_PHASE
    state.world.location_id = "loc_library"
    persisted = service.query(state, "ia_npc_chenlang")
    assert persisted.enabled
    assert persisted.label_text_id == "npc.chenlang.talk_prompt"


@pytest.fixture(scope="module")
def app(tmp_path_factory):
    config.set_user_dir(tmp_path_factory.mktemp("npc_bubble_gui"))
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
def test_npc_bubble_asset_is_registered_and_non_blocking(app):
    assert app.registry.has_texture("icon_bubble_alert")
    assert app.registry.release_blockers() == []


@pytest.mark.gui
@pytest.mark.parametrize("building_id,npc_id,wavering_flag,persisted_flag,abandoned_flag", [
    ("loc_library", "npc_chenlang", "arc_chenlang_wavering", "arc_chenlang_persisted", "arc_chenlang_abandoned"),
    ("loc_clubroom", "npc_sumo", "arc_sumo_wavering", "arc_sumo_persisted", "arc_sumo_abandoned"),
    ("loc_canteen", "npc_xiaoyou", "arc_xiaoyou_wavering", "arc_xiaoyou_persisted", "arc_xiaoyou_abandoned"),
])
def test_npc_overhead_bubble_tracks_arc_status_on_campus(
    app, building_id, npc_id, wavering_flag, persisted_flag, abandoned_flag
):
    state = app.flow.new_game(seed=42, skip_intro=True)
    _settle(app)
    state.flags.discard(OPENING_NPCS_ACTIVE)
    state.day_index = 8
    state.flags.add(wavering_flag)

    # 低谷期（wavering）室内不再出现该 NPC 与气泡
    app.scenes.change("InteriorScene", building_id=building_id, state=state)
    _settle(app)
    room = app.scenes.base_scene
    assert [bid for bid, _card, _pos in room._npc_bubbles if bid == npc_id] == []

    # 迁移到室外校园并挂出头顶感叹号气泡
    app.scenes.change("CampusScene", spawn="loc_gate", state=state)
    _settle(app)
    campus = app.scenes.base_scene

    bubble_cards = [card for bid, card, _pos in campus._npc_bubbles if bid == npc_id]
    assert len(bubble_cards) == 1
    bubble = bubble_cards[0]
    assert not bubble.is_hidden()

    # 浮动动画保持在有效位置且不写属性
    base_z = bubble.getZ()
    campus.on_update(0.3)
    assert bubble.getZ() != pytest.approx(base_z)

    # 重拾或放弃后室外气泡和危机站位同步收起
    state.flags.discard(wavering_flag)
    state.flags.add(persisted_flag)
    campus.on_update(0.3)
    assert [bid for bid, _card, _pos in campus._npc_bubbles if bid == npc_id] == []

    # 重新进入室内则恢复日常站位且无气泡
    state.flags.discard(persisted_flag)
    state.flags.add(abandoned_flag)
    app.scenes.change("InteriorScene", building_id=building_id, state=state)
    _settle(app)
    room_after = app.scenes.base_scene
    bubble_after = next(card for bid, card, _pos in room_after._npc_bubbles if bid == npc_id)
    assert bubble_after.is_hidden()


@pytest.mark.gui
def test_npc_bubble_survives_legacy_save_load(app, tmp_path):
    state = app.flow.new_game(seed=7, skip_intro=True)
    _settle(app)
    state.day_index = 8
    state.flags.clear()
    app.flow.saves.save(state, "slot_1")

    loaded = app.flow.load_game("slot_1")
    _settle(app)
    assert "arc_chenlang_wavering" in loaded.flags

    # 室外可见低谷迁移的李振兴与感叹号气泡，室内图书馆则不再重复出现
    campus = app.scenes.base_scene
    assert campus.scene_id == "campus"
    bubble = next(card for bid, card, _pos in campus._npc_bubbles if bid == "npc_chenlang")
    assert not bubble.is_hidden()

    app.scenes.change("InteriorScene", building_id="loc_library", state=loaded)
    _settle(app)
    room = app.scenes.base_scene
    assert [bid for bid, _card, _pos in room._npc_bubbles if bid == "npc_chenlang"] == []


@pytest.mark.gui
def test_npc_bubble_degrades_silently_when_texture_missing(app, monkeypatch):
    state = app.flow.new_game(seed=42, skip_intro=True)
    _settle(app)
    state.flags.discard(OPENING_NPCS_ACTIVE)
    state.day_index = 8
    state.flags.add("arc_chenlang_wavering")

    orig_has = app.registry.has_texture
    monkeypatch.setattr(
        app.registry,
        "has_texture",
        lambda asset_id: False if asset_id == "icon_bubble_alert" else orig_has(asset_id),
    )
    app.scenes.change("CampusScene", spawn="loc_gate", state=state)
    _settle(app)
    campus = app.scenes.base_scene
    assert len(campus._npc_cards) == 1
    assert campus._npc_bubbles == []


@pytest.mark.gui
def test_tab_panel_displays_npc_arc_status_tags(app):
    tab = TabPanel(app.ui_root, app.ui_transform, app.text, app.registry)
    try:
        state = GameState(day_index=8)
        state.relationships["npc_sumo"] = 20
        state.relationships["npc_chenlang"] = 35
        state.flags.update({"arc_sumo_wavering", "arc_chenlang_persisted", "arc_xiaoyou_abandoned"})
        tab.update_state(state)

        assert tab.rel_status_labels["npc_sumo"].get_text() == "[动摇!]"
        assert tab.rel_status_labels["npc_sumo"].visible
        assert tab.rel_status_labels["npc_chenlang"].get_text() == "[已重拾]"
        assert tab.rel_status_labels["npc_chenlang"].visible
        assert tab.rel_status_labels["npc_xiaoyou"].get_text() == "[已放弃]"
        assert tab.rel_status_labels["npc_xiaoyou"].visible

        # pursuing 状态不显示状态标签，但仍正确更新本学期剩余天数
        state.flags.clear()
        tab.update_state(state)
        assert not tab.rel_status_labels["npc_sumo"].visible
        assert tab.semester_left_label.get_text() == app.text.get("ui.tab.semester_left", days=2)
    finally:
        tab.destroy()


@pytest.mark.gui
def test_tab_panel_updates_semester_left_under_default_pursuing_state(app):
    tab = TabPanel(app.ui_root, app.ui_transform, app.text, app.registry)
    try:
        day1_state = GameState(day_index=0)
        tab.update_state(day1_state)
        assert tab.semester_left_label.get_text() == "本学期剩余 2 天"

        day2_state = GameState(day_index=1)
        tab.update_state(day2_state)
        assert tab.semester_left_label.get_text() == "本学期剩余 1 天"
    finally:
        tab.destroy()


@pytest.mark.gui
def test_graduation_review_renders_all_three_npc_outcomes_above_hint(app):
    report = run("tech_master", seed=42)
    ending = EndingResult(ending_id=report["ending_id"], highlights=report["highlights"])
    widget = GraduationScene(app.ui_root, app.ui_transform, app.text, app.registry)
    try:
        widget.open(ending, report["final"])
        widget.on_space()
        joined = "".join(label.get_text() for label in widget.npc_outcome_body.labels if label.visible)
        assert "符闹吃" in joined
        assert "李振兴" in joined
        assert "奈珑" in joined
        visible_labels = [label for label in widget.npc_outcome_body.labels if label.visible]
        assert visible_labels[-1].text_node.get_z() > widget.page_hint.text_node.get_z()

        # 无亮点回顾回退为 no_highlight 时左列必须折行避开右列 x=248（不重叠）
        widget.open(
            EndingResult(ending_id="ending_mediocre", highlights=["npc_outcome:npc_chenlang:abandoned"]),
            report["final"],
        )
        widget.on_space()
        left_lines = [label.get_text() for label in widget.content.labels if label.visible]
        assert len(left_lines) >= 2
        for label in widget.content.labels:
            if not label.visible:
                continue
            assert label.node.get_width() * label._size <= (248.0 - 60.0)
    finally:
        widget.destroy()
