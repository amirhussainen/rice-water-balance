"""CLI: run a scenario JSON file and print a per-day table.

Usage:
    python -m rice_water_balance examples/rice_field.json

Scenario format:
    {
      "field": {"total_available_water_mm": 90, "depletion_fraction": 0.2},
      "days": [
        {"label": "2026-07-01", "et0_mm": 5.2, "rainfall_mm": 0,
         "water_level_cm": -8},
        ...
      ]
    }
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

from .core import DayInput, FieldConfig, simulate


def main(argv: list[str] | None = None) -> int:
    argv = sys.argv[1:] if argv is None else argv
    if len(argv) != 1:
        print("usage: python -m rice_water_balance <scenario.json>", file=sys.stderr)
        return 2

    try:
        scenario = json.loads(Path(argv[0]).read_text(encoding="utf-8"))
        config = FieldConfig(**scenario.get("field", {}))
        days = [DayInput(**day) for day in scenario["days"]]
    except (OSError, ValueError, KeyError, TypeError, AttributeError) as exc:
        # A bad scenario file (missing, malformed JSON, unknown or
        # invalid fields -- including NaN/Infinity sensor values, which
        # json.loads accepts) is a user error, not a crash: report it
        # plainly instead of dumping a traceback on the gateway console.
        print(f"error: invalid scenario {argv[0]!r}: {exc}", file=sys.stderr)
        return 2
    result = simulate(config, days)

    print(f"{'day':<12} {'ETc':>6} {'depl.':>7} {'drain':>6}  advice")
    for day in result.days:
        advice = (
            f"IRRIGATE {day.recommended_mm:.1f} mm — {day.reason}"
            if day.irrigate
            else f"wait — {day.reason}"
        )
        print(
            f"{day.label:<12} {day.etc_mm:>6.2f} {day.depletion_end_mm:>7.2f} "
            f"{day.drainage_mm:>6.2f}  {advice}"
        )
    print(
        f"\ntotal ETc {result.total_etc_mm:.1f} mm, drainage "
        f"{result.total_drainage_mm:.1f} mm, irrigation events {result.irrigation_events}"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
