from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True)
class KillSwitchState:
    legacy: bool
    kill_new_entries: bool
    reduce_only: bool
    kill_all_orders: bool

    @property
    def blocks_new_entries(self) -> bool:
        return self.legacy or self.kill_new_entries or self.reduce_only or self.kill_all_orders

    @property
    def blocks_all_orders(self) -> bool:
        return self.kill_all_orders

    def to_dict(self) -> dict[str, bool]:
        return {
            "legacy": self.legacy,
            "kill_new_entries": self.kill_new_entries,
            "reduce_only": self.reduce_only,
            "kill_all_orders": self.kill_all_orders,
            "blocks_new_entries": self.blocks_new_entries,
            "blocks_all_orders": self.blocks_all_orders,
        }


def read_kill_switches(runtime_dir: Path) -> KillSwitchState:
    return KillSwitchState(
        legacy=(runtime_dir / "KILL_SWITCH").exists(),
        kill_new_entries=(runtime_dir / "KILL_NEW_ENTRIES").exists(),
        reduce_only=(runtime_dir / "REDUCE_ONLY").exists(),
        kill_all_orders=(runtime_dir / "KILL_ALL_ORDERS").exists(),
    )
