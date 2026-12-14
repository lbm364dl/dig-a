"""A stand-in for Antigravity's CLI (`agy`) that replays a stream recorded from the real one (tests/data/agy/stream.jsonl, agy
1.5.21): it answers `-p=/usage` with a quota that goes down by one point a call and records how it was started."""
import json
import os
import sys
import time
from pathlib import Path

STREAM = Path(__file__).with_name("data") / "agy" / "stream.jsonl"


def usage(state: Path) -> int:
    n = int(state.read_text()) if state.is_file() else 0
    state.write_text(str(n + 1))
    left = round(0.9 - 0.01 * n, 4)
    print(json.dumps({"status": "SUCCESS", "command": {"name": "usage", "data": {"groups": [
        {"name": "Gemini Models", "buckets": [{"window": "5h", "remaining_fraction": left},
                                              {"window": "weekly", "remaining_fraction": 0.8}]}]}}}))
    return 0


def main(argv: list[str]) -> int:
    log = Path(os.environ["FAKE_AGY_LOG"])
    log.mkdir(parents=True, exist_ok=True)
    if "-p=/usage" in argv:
        return usage(log / "usage-calls")
    (log / "argv.json").write_text(json.dumps({"argv": argv, "cwd": os.getcwd(), "stdin": sys.stdin.read(),
                                               "env": {k: os.environ.get(k) for k in ("DIGA_RUN", "DIGA_BY", "GEMINI_API_KEY", "DIGA_GEMINI_KEY", "ANTHROPIC_API_KEY")}}))
    for line in STREAM.read_text(encoding="utf-8").splitlines():
        print(line, flush=True)
        time.sleep(0.01)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
