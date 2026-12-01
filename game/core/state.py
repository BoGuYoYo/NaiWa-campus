"""A 维护：GameState / WorldPos（公共数据结构，全员只读依赖）。

日期以 day_index 为唯一权威字段；year / semester / day / semester_no 全部为派生属性，
禁止单独写入。数值截断由 B 的 effects.apply() 负责，本模块只做读档时的兜底钳制。
"""

from __future__ import annotations

import copy
from dataclasses import dataclass, field
from typing import Any, Iterable

from ..config import ACTIONS_PER_DAY, DAYS_PER_SEMESTER, SEMESTERS_PER_YEAR, TOTAL_DAYS

STAT_KEYS = ("academic", "stamina", "social", "interest")
RELATIONSHIP_KEYS = ("npc_sumo", "npc_chenlang", "npc_xiaoyou")
#: B 的规则系统（spec_data / content_db）按这个名字取 NPC 列表；与关系键同源
NPC_IDS = RELATIONSHIP_KEYS
ARC_STATUSES = ("pursuing", "wavering", "persisted", "abandoned")
OPENING_NPCS_ACTIVE = "opening_npcs_active"
OPENING_CEREMONY_DONE = "opening_ceremony_done"


def npc_short_id(npc_id: str) -> str:
    """Return short NPC identifier without the `npc_` prefix."""
    return str(npc_id).removeprefix("npc_")


def arc_flag(npc_id: str, status: str) -> str:
    """Return the persistent arc flag name for an NPC and status."""
    return f"arc_{npc_short_id(npc_id)}_{status}"


def npc_arc_status(state: Any, npc_id: str) -> str:
    """Derive an NPC's personal arc status purely from `state.flags`."""
    flags = getattr(state, "flags", ()) or ()
    if arc_flag(npc_id, "persisted") in flags:
        return "persisted"
    if arc_flag(npc_id, "abandoned") in flags:
        return "abandoned"
    if arc_flag(npc_id, "wavering") in flags:
        return "wavering"
    return "pursuing"
STAT_MIN = 0
STAT_MAX = 100
MOOD_MIN = 0
MOOD_MAX = 100
FACINGS = ("s", "se", "e", "ne", "n", "nw", "w", "sw")
PHASES = ("campus", "event", "graduation", "finished")

DEFAULT_SPAWN_LOCATION = "loc_gate"
DEFAULT_SPAWN_X = 40.0
DEFAULT_SPAWN_Y = 5.0


@dataclass
class WorldPos:
    """当前所在地点与世界坐标（米）。"""

    location_id: str = DEFAULT_SPAWN_LOCATION
    x: float = DEFAULT_SPAWN_X
    y: float = DEFAULT_SPAWN_Y
    facing: str = "n"

    def to_dict(self) -> dict[str, Any]:
        return {
            "location_id": self.location_id,
            "x": round(float(self.x), 4),
            "y": round(float(self.y), 4),
            "facing": self.facing if self.facing in FACINGS else "n",
        }

    @classmethod
    def from_dict(cls, raw: Any) -> "WorldPos":
        if not isinstance(raw, dict):
            return cls()
        facing = raw.get("facing", "n")
        return cls(
            location_id=str(raw.get("location_id", DEFAULT_SPAWN_LOCATION)) or DEFAULT_SPAWN_LOCATION,
            x=_as_float(raw.get("x"), DEFAULT_SPAWN_X),
            y=_as_float(raw.get("y"), DEFAULT_SPAWN_Y),
            facing=facing if facing in FACINGS else "n",
        )


def _as_int(value: Any, default: int) -> int:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return default
    return int(value)


def _as_float(value: Any, default: float) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return default
    return float(value)


@dataclass
class GameState:
    save_version: int = 2
    seed: int = 42
    day_index: int = 0
    action_slot: int = 0
    stats: dict[str, int] = field(
        default_factory=lambda: {"academic": 10, "stamina": 20, "social": 10, "interest": 10}
    )
    mood: int = 60
    energy: int = 84
    relationships: dict[str, int] = field(
        default_factory=lambda: {key: 0 for key in RELATIONSHIP_KEYS}
    )
    flags: set[str] = field(default_factory=set)
    counters: dict[str, int] = field(default_factory=dict)
    today_counts: dict[str, int] = field(default_factory=dict)
    talked_today: set[str] = field(default_factory=set)
    event_log: list[str] = field(default_factory=list)
    pending_event_id: str | None = None
    phase: str = "campus"
    ending_id: str | None = None
    world: WorldPos = field(default_factory=WorldPos)
    tutorial_done: set[str] = field(default_factory=set)
    play_seconds: float = 0.0
    # 放在原字段之后，保持旧版位置参数顺序；旧存档缺少时使用默认值。
    today_activities: list[str] = field(default_factory=list)
    pending_day_start: bool = False

    # ------------------------------------------------------------------ #
    # 派生属性（只读）
    # ------------------------------------------------------------------ #
    @property
    def year(self) -> int:
        return self.day_index // (DAYS_PER_SEMESTER * SEMESTERS_PER_YEAR) + 1

    @property
    def semester(self) -> int:
        return (self.day_index // DAYS_PER_SEMESTER) % SEMESTERS_PER_YEAR + 1

    @property
    def day(self) -> int:
        return self.day_index % DAYS_PER_SEMESTER + 1

    @property
    def semester_no(self) -> int:
        return self.day_index // DAYS_PER_SEMESTER + 1

    @property
    def actions_left(self) -> int:
        return max(0, ACTIONS_PER_DAY - self.action_slot)

    @property
    def day_finished(self) -> bool:
        return self.action_slot >= ACTIONS_PER_DAY

    @property
    def is_last_day(self) -> bool:
        return self.day_index >= TOTAL_DAYS - 1

    def max_energy(self) -> int:
        return 80 + self.stats.get("stamina", 0) // 5

    def snapshot(self) -> "GameState":
        return copy.deepcopy(self)

    def copy(self) -> "GameState":
        """B 的规则系统/模拟器用的名字（存档回放、批量模拟）；别名到 snapshot。"""
        return self.snapshot()

    def validate(self) -> None:
        """校验不变量，非法抛 ValueError（B 的模拟器在结局判定前调用）。

        与 clamp() 的分工：clamp() 是读档兜底（尽量修好），validate() 是
        「不该发生」的断言 —— 规则系统算错就立刻炸，而不是静默漂移。
        """
        for key in STAT_KEYS:
            value = self.stats.get(key)
            if not isinstance(value, int) or isinstance(value, bool) or not STAT_MIN <= value <= STAT_MAX:
                raise ValueError(f"stats.{key}={value!r}（允许 {STAT_MIN}..{STAT_MAX}）")
        if not MOOD_MIN <= self.mood <= MOOD_MAX:
            raise ValueError(f"mood={self.mood}（允许 {MOOD_MIN}..{MOOD_MAX}）")
        upper = self.max_energy()
        if not 0 <= self.energy <= upper:
            raise ValueError(f"energy={self.energy}（允许 0..{upper}）")
        for npc_id, value in self.relationships.items():
            if not STAT_MIN <= value <= STAT_MAX:
                raise ValueError(f"relationships.{npc_id}={value}（允许 {STAT_MIN}..{STAT_MAX}）")
        if not 0 <= self.action_slot <= ACTIONS_PER_DAY:
            raise ValueError(f"action_slot={self.action_slot}（允许 0..{ACTIONS_PER_DAY}）")
        if not 0 <= self.day_index <= TOTAL_DAYS:
            raise ValueError(f"day_index={self.day_index}（允许 0..{TOTAL_DAYS}）")
        if self.phase not in PHASES:
            raise ValueError(f"phase={self.phase!r}（允许 {', '.join(PHASES)}）")

    def clamp(self) -> None:
        """读档/外部写入后的兜底钳制；正常流程由 B 的 effects 处理。"""
        self.save_version = _as_int(self.save_version, 2)
        # 第 16 天结束时 B 的 calendar 会把 day_index 推到 TOTAL_DAYS（"已读完"），
        # 这个值必须原样保存：旧版钳到 TOTAL_DAYS-1 会让读档把人送回最后一天，
        # 再结算一次就是重复触发第 8 学期事件（幂等保护报错 → 卡死）。
        self.day_index = max(0, min(TOTAL_DAYS, _as_int(self.day_index, 0)))
        self.action_slot = max(0, min(ACTIONS_PER_DAY, _as_int(self.action_slot, 0)))
        for key in STAT_KEYS:
            self.stats[key] = max(STAT_MIN, min(STAT_MAX, _as_int(self.stats.get(key), 10)))
        for key in RELATIONSHIP_KEYS:
            self.relationships[key] = max(0, min(STAT_MAX, _as_int(self.relationships.get(key), 0)))
        self.mood = max(MOOD_MIN, min(MOOD_MAX, _as_int(self.mood, 60)))
        self.energy = max(0, min(self.max_energy(), _as_int(self.energy, self.max_energy())))
        self.play_seconds = max(0.0, _as_float(self.play_seconds, 0.0))
        if self.phase not in PHASES:
            self.phase = "campus"

    def normalize_npc_arcs(
        self,
        *,
        crisis_start_day: int = 8,
        crisis_deadline_day: int = 12,
        support_counter: str | None = None,
        support_threshold: int = 1,
        npc_ids: Iterable[str] = NPC_IDS,
    ) -> None:
        """Idempotently synchronize NPC personal arc flags with `day_index`.

        Ensures legacy v2 saves loaded mid-playthrough (S5..S6 or S7+) enter
        `wavering` or resolve to `abandoned` consistently with `npc_arc_status`.
        """
        for npc_id in npc_ids:
            short = npc_short_id(npc_id)
            status = npc_arc_status(self, npc_id)
            wavering_flag = arc_flag(npc_id, "wavering")
            comforted_flag = arc_flag(npc_id, "comforted")
            persisted_flag = arc_flag(npc_id, "persisted")
            abandoned_flag = arc_flag(npc_id, "abandoned")

            if status in ("persisted", "abandoned"):
                self.flags.discard(wavering_flag)
                self.flags.discard(comforted_flag)
                continue

            if crisis_start_day <= self.day_index < crisis_deadline_day:
                if status == "pursuing":
                    self.flags.add(wavering_flag)
                continue

            if self.day_index >= crisis_deadline_day:
                counter_key = (
                    support_counter
                    if support_counter and npc_id == "npc_chenlang"
                    else f"arc_{short}_support"
                )
                support = self.counters.get(counter_key, 0)
                if comforted_flag in self.flags and support >= support_threshold:
                    self.flags.add(persisted_flag)
                else:
                    self.flags.add(abandoned_flag)
                self.flags.discard(wavering_flag)
                self.flags.discard(comforted_flag)

    # ------------------------------------------------------------------ #
    # 序列化：set 序列化为排序后的 list
    # ------------------------------------------------------------------ #
    def to_dict(self) -> dict[str, Any]:
        payload = {
            "save_version": int(self.save_version),
            "seed": int(self.seed),
            "day_index": int(self.day_index),
            "action_slot": int(self.action_slot),
            "stats": {key: int(self.stats.get(key, 0)) for key in STAT_KEYS},
            "mood": int(self.mood),
            "energy": int(self.energy),
            "relationships": {key: int(self.relationships.get(key, 0)) for key in RELATIONSHIP_KEYS},
            "flags": sorted(self.flags),
            "counters": {k: int(v) for k, v in sorted(self.counters.items())},
            "today_counts": {k: int(v) for k, v in sorted(self.today_counts.items())},
            "talked_today": sorted(self.talked_today),
            "event_log": list(self.event_log),
            "pending_event_id": self.pending_event_id,
            "phase": self.phase,
            "ending_id": self.ending_id,
            "world": self.world.to_dict(),
            "tutorial_done": sorted(self.tutorial_done),
            "play_seconds": round(float(self.play_seconds), 3),
        }
        # 两个扩展字段缺省时不写出，以保持既有 v2 存档的序列化兼容。
        if self.today_activities:
            payload["today_activities"] = list(self.today_activities)
        if self.pending_day_start:
            payload["pending_day_start"] = True
        return payload

    @classmethod
    def from_dict(cls, raw: dict[str, Any]) -> "GameState":
        if not isinstance(raw, dict):
            raise ValueError("state 必须是 JSON 对象")
        state = cls()
        state.save_version = _as_int(raw.get("save_version"), 2)
        state.seed = _as_int(raw.get("seed"), 42)
        state.day_index = _as_int(raw.get("day_index"), 0)
        state.action_slot = _as_int(raw.get("action_slot"), 0)
        stats = raw.get("stats") if isinstance(raw.get("stats"), dict) else {}
        state.stats = {key: _as_int(stats.get(key), {"academic": 10, "stamina": 20, "social": 10, "interest": 10}[key]) for key in STAT_KEYS}
        state.mood = _as_int(raw.get("mood"), 60)
        state.energy = _as_int(raw.get("energy"), 84)
        rel = raw.get("relationships") if isinstance(raw.get("relationships"), dict) else {}
        state.relationships = {key: _as_int(rel.get(key), 0) for key in RELATIONSHIP_KEYS}
        state.flags = _as_str_set(raw.get("flags"))
        counters = raw.get("counters") if isinstance(raw.get("counters"), dict) else {}
        state.counters = {str(k): _as_int(v, 0) for k, v in counters.items()}
        today = raw.get("today_counts") if isinstance(raw.get("today_counts"), dict) else {}
        state.today_counts = {str(k): _as_int(v, 0) for k, v in today.items()}
        state.talked_today = _as_str_set(raw.get("talked_today"))
        state.today_activities = _as_str_list(raw.get("today_activities"))[:ACTIONS_PER_DAY]
        state.pending_day_start = raw.get("pending_day_start") is True
        state.event_log = _as_str_list(raw.get("event_log"))
        pending = raw.get("pending_event_id")
        state.pending_event_id = str(pending) if pending else None
        phase = raw.get("phase", "campus")
        state.phase = phase if phase in PHASES else "campus"
        ending = raw.get("ending_id")
        state.ending_id = str(ending) if ending else None
        state.world = WorldPos.from_dict(raw.get("world"))
        state.tutorial_done = _as_str_set(raw.get("tutorial_done"))
        state.play_seconds = _as_float(raw.get("play_seconds"), 0.0)
        state.clamp()
        state.normalize_npc_arcs()
        return state

    def summary(self) -> dict[str, Any]:
        """读档界面直接显示的摘要；与 state 分离，便于快速渲染。"""
        return {
            "year": self.year,
            "semester": self.semester,
            "day": self.day,
            "semester_no": self.semester_no,
            "day_index": self.day_index,
            "play_seconds": round(self.play_seconds, 1),
            "stats": {key: int(self.stats.get(key, 0)) for key in STAT_KEYS},
            "mood": int(self.mood),
            "energy": int(self.energy),
            "phase": self.phase,
            "ending_id": self.ending_id,
        }


def _as_str_set(value: Any) -> set[str]:
    if not isinstance(value, Iterable) or isinstance(value, (str, bytes)):
        return set()
    return {str(item) for item in value if item is not None}


def _as_str_list(value: Any) -> list[str]:
    if not isinstance(value, Iterable) or isinstance(value, (str, bytes)):
        return []
    return [str(item) for item in value if item is not None]


def new_state(seed: int = 42) -> GameState:
    """新游戏初始状态：day_index=0，slot=0，出生于 loc_gate (40, 5)。"""
    state = GameState(seed=int(seed))
    state.world = WorldPos()
    state.clamp()
    state.energy = state.max_energy()
    return state
