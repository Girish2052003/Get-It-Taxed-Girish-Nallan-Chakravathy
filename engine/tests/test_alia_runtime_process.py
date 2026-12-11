"""Native daemon fixture with explicitly synthetic hardware headroom.

No installed runtime flag or environment variable enables this injection. This
development-only entrypoint exercises lifecycle when CI has no battery API.
"""
from __future__ import annotations

import sys
from pathlib import Path

if __package__ in {None, ""}:
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))


def main():
    from getittaxed.intelligence.alia import lifecycle, runtime
    from getittaxed.intelligence.background import ResourceProbe
    production_command = lifecycle.runtime_command
    def command(data_dir, action="supervise"):
        value = production_command(data_dir, action)
        value[4] = str(Path(__file__).absolute())
        return value
    lifecycle.runtime_command = runtime.runtime_command = command
    ResourceProbe.__call__ = lambda self, config: {"cpu_percent": 2., "available_bytes": 8 * 1024**3,
        "on_ac": True, "battery_percent": None, "battery_present": False,
        "power_source": "synthetic native-runtime acceptance fixture"}
    return runtime.main()


if __name__ == "__main__":
    import multiprocessing
    multiprocessing.freeze_support()
    raise SystemExit(main())
