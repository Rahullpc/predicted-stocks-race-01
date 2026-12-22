"""Sandbox entrypoint for predicted-stocks-race-01.

The make.fun grader runs this offline (env_secrets: false, no network).
It only copies the bind-by-receipt file PREDICTED.json from the repository
root to /output/PREDICTED.json, byte for byte. The live paper-trading bot
in python/bot.py runs on the entrant's own machine against predicted.gg;
nothing here trades, reads secrets, or touches the network.
"""

from pathlib import Path
import shutil


def main() -> int:
    here = Path(__file__).resolve().parent
    source = here / "PREDICTED.json"
    if not source.is_file():
        # Grader mounts the repo at /bot; fall back to that fixed location.
        source = Path("/bot/PREDICTED.json")
    out_dir = Path("/output")
    out_dir.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(source, out_dir / "PREDICTED.json")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
