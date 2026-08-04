from pathlib import Path

from quant_system.risk import read_kill_switches


def test_legacy_and_new_entry_switches_allow_reduction(tmp_path: Path) -> None:
    for name in ("KILL_SWITCH", "KILL_NEW_ENTRIES", "REDUCE_ONLY"):
        path = tmp_path / name
        path.touch()
        state = read_kill_switches(tmp_path)
        assert state.blocks_new_entries is True
        assert state.blocks_all_orders is False
        path.unlink()


def test_kill_all_orders_blocks_every_automatic_order(tmp_path: Path) -> None:
    (tmp_path / "KILL_ALL_ORDERS").touch()

    state = read_kill_switches(tmp_path)

    assert state.blocks_new_entries is True
    assert state.blocks_all_orders is True
