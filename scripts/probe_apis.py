from pathlib import Path

from quant_system.data.api_probe import run_probe

if __name__ == "__main__":
    print(
        run_probe(
            Path("runtime/api_probe.json"),
            reports_root=Path("reports") / "link_speed",
        )
    )
