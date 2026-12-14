"""Ragent A/B benchmarks. Offline summaries need only Python 3.10+."""

import argparse
import json
import os
import signal
import subprocess
import sys
import tempfile
from pathlib import Path

from metrics import summarize, write_json

TASKS = ("retrieval", "transaction", "agent")


def main():
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    commands = parser.add_subparsers(dest="action", required=True)
    for action in ("summarize", "check", "run"):
        cmd = commands.add_parser(action, allow_abbrev=False)
        choices = (*TASKS, "all") + (("simulation",) if action == "summarize" else ())
        cmd.add_argument("task", nargs="?", choices=choices, default="all")
        cmd.add_argument("--out", type=Path, help="Parent for a new, unique result directory")
        if action == "summarize":
            cmd.add_argument("--records", type=Path, required=True)
        else:
            cmd.add_argument("--offline-build", action="store_true", help="Use Maven offline mode")
            if action == "run":
                cmd.add_argument(
                    "--live", action="store_true", required=True, help="Permit paid Bailian requests"
                )
                cmd.add_argument("--data", type=Path, required=True)
            else:
                cmd.add_argument(
                    "--data", type=Path, help="Validate external inputs before the synthetic check"
                )
    if len(sys.argv) == 1:
        parser.print_help()
        return
    args = parser.parse_args()
    tasks = TASKS if args.task == "all" else (args.task,)
    if args.action == "run" and not os.environ.get("BAILIAN_API_KEY", "").strip():
        parser.error("run --live requires BAILIAN_API_KEY")
    os.umask(0o077)
    if args.out is None:
        args.out = Path(__file__).resolve().parent / "results"
    args.out.mkdir(mode=0o700, parents=True, exist_ok=True)
    out = Path(tempfile.mkdtemp(prefix="ragent-" + args.action + "-", dir=args.out)).resolve()
    print(f"Results: {out}", flush=True)
    if args.action == "summarize":
        records = args.records.resolve(strict=True)
        manifest = records / "run.json"
        mode = json.loads(manifest.read_text())["mode"] if manifest.exists() else "external-records"
        if args.task == "simulation":
            mode = "historical-simulation"
        write_json(out / "run.json", {"mode": mode, "tasks": tasks, "action": args.action})
        for task in tasks:
            summarize(task, records, out, smoke=mode == "simulation")
        return
    if args.action == "check":
        os.environ.pop("BAILIAN_API_KEY", None)
        if args.data:
            import fixtures

            fixtures.load(tasks, args.data.resolve(strict=True))
            print("External inputs validated", flush=True)
    from runtime import run

    run(tasks, out, args.data.resolve(strict=True) if args.action == "run" else None, args.offline_build)


if __name__ == "__main__":
    signal.signal(signal.SIGTERM, signal.default_int_handler)
    try:
        main()
    except (KeyError, ValueError, OSError, RuntimeError, subprocess.CalledProcessError) as exc:
        sys.exit(f"Benchmark failed: {exc}")
