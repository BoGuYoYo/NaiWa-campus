"""交谈与关系事件（开发者 B，手册 B4）。

每名 NPC 每天限 1 次交谈：占 1 个时段，精力 -5、心情 +2、社交 +2、关系 +6；
要求精力 ≥ 5。交谈后按阶段顺序检查关系事件，满足条件时再加 5 点关系、
写入 <npc_id>_stage<n> 旗标并返回 triggered_event_id，每次交谈最多触发 1 段。
"""

from __future__ import annotations

from game.core.results import ActivityResult
from game.core.state import GameState, arc_flag, npc_arc_status, npc_short_id
from game.systems import spec_data
from game.systems.content_db import ContentDB, get_db
from game.systems.effects import apply


class RelationshipService:
    def __init__(self, db: ContentDB | None = None) -> None:
        self.db = db or get_db()

    def can_talk(self, state: GameState, npc_id: str) -> tuple[bool, str | None]:
        if state.phase != "campus":
            return False, spec_data.E_WRONG_PHASE
        if state.action_slot >= spec_data.SLOTS_PER_DAY:
            return False, spec_data.E_NO_SLOT
        if self.db.npc(npc_id) is None:
            return False, spec_data.E_UNKNOWN_ID
        if npc_id in state.talked_today:
            return False, spec_data.E_ALREADY_TALKED
        if state.energy < spec_data.TALK_REQUIRED_ENERGY:
            return False, spec_data.E_LOW_ENERGY
        return True, None

    def check_stage(self, state: GameState, npc_id: str) -> tuple[str | None, list[str], dict[str, int]]:
        """检查并登记该 NPC 的下一段关系事件：返回 (event_id|None, added_flags, deltas)。

        这段逻辑以前只写在 talk() 里，于是"关系阈值"只在交谈这一个入口被检查：
        靠社团/活动/事件涨上去的关系永远不会触发关系事件。抽出来后
        GameFlow 可以在任意活动结算后调用，语义与交谈完全一致。
        """
        added_flags: list[str] = []
        triggered: str | None = None
        deltas: dict[str, int] = {}
        if spec_data.met_npc_flag(npc_id) not in state.flags:
            return None, added_flags, deltas
        relation = state.relationships.get(npc_id, 0)
        for stage in spec_data.REL_STAGES:
            stage_flag = f"{npc_id}_stage{stage['stage']}"
            if stage_flag in state.flags:
                continue
            require = stage["require_flag"]
            require = require.format(npc_id=npc_id) if require else None
            if require and require not in state.flags:
                continue
            if relation < int(stage["threshold"]):
                continue
            if state.semester_no < int(stage["min_semester"]):
                continue
            state.flags.add(stage_flag)
            added_flags.append(stage_flag)
            bonus = apply(state, {f"rel.{npc_id}": spec_data.REL_EVENT_BONUS})
            deltas[f"rel.{npc_id}"] = bonus[f"rel.{npc_id}"]
            triggered = f"rel_{npc_id}_{stage['stage']}"
            break
        return triggered, added_flags, deltas

    @staticmethod
    def _is_event_settled(state: GameState, event_id: str) -> bool:
        prefix = f"{event_id}:"
        return any(entry.startswith(prefix) for entry in state.event_log)

    def check_crisis(self, state: GameState, npc_id: str) -> str | None:
        """检查处于动摇期的 NPC 是否应优先触发跨路线交心事件。"""
        if npc_id not in spec_data.NPC_IDS:
            return None
        if (
            npc_arc_status(state, npc_id) != "wavering"
            or state.day_index >= spec_data.ARC_CRISIS_DEADLINE_DAY
        ):
            return None
        short = npc_short_id(npc_id)
        crisis_id = f"arc_{short}_crisis"
        if (
            not self._is_event_settled(state, crisis_id)
            and self.db.event(crisis_id) is not None
        ):
            return crisis_id
        followup_id = f"arc_{short}_followup"
        if (
            arc_flag(npc_id, "comforted") in state.flags
            and not self._is_event_settled(state, followup_id)
            and self.db.event(followup_id) is not None
        ):
            return followup_id
        return None

    def talk(self, state: GameState, npc_id: str) -> ActivityResult:
        ok, code = self.can_talk(state, npc_id)
        if not ok:
            return ActivityResult(ok=False, activity_id=f"talk.{npc_id}", error_code=code)

        met_flag = spec_data.met_npc_flag(npc_id)
        first_talk = met_flag not in state.flags
        state.flags.add(met_flag)
        added_flags: list[str] = [met_flag] if first_talk else []

        effects = dict(spec_data.TALK_EFFECTS)
        effects[f"rel.{npc_id}"] = spec_data.TALK_RELATION_GAIN
        deltas = apply(state, effects)
        state.talked_today.add(npc_id)
        state.action_slot += 1

        triggered = self.check_crisis(state, npc_id)
        if triggered is None:
            triggered, stage_flags, bonus = self.check_stage(state, npc_id)
            added_flags.extend(stage_flags)
            if triggered:
                deltas[f"rel.{npc_id}"] = deltas.get(f"rel.{npc_id}", 0) + bonus[f"rel.{npc_id}"]

        return ActivityResult(
            ok=True,
            activity_id=f"talk.{npc_id}",
            error_code=None,
            deltas=deltas,
            added_flags=added_flags,
            text_ids=[f"talk.{npc_id}.result.1"],
            triggered_event_id=triggered,
            day_finished=state.action_slot >= spec_data.SLOTS_PER_DAY,
        )
