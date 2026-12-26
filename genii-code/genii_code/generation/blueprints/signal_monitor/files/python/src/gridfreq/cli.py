"""Command line interface.

    gridfreq synth readings.csv
    gridfreq analyse readings.csv --report report.md
    gridfreq import readings.csv --db history.db
    gridfreq serve --db history.db
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

from gridfreq import kernels, report
from gridfreq.analysis import analyse
from gridfreq.ingest import IngestError, read_csv, write_csv
from gridfreq.store import HistoryStore
from gridfreq.synthetic import generate


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="gridfreq", description="@{title}")
    commands = parser.add_subparsers(dest="command", required=True)
    synth = commands.add_parser("synth", help="write synthetic readings with known disturbances")
    synth.add_argument("file")
    synth.add_argument("--hours", type=float, default=1.0)
    synth.add_argument("--rate", type=float, default=10.0)
    synth.add_argument("--seed", type=int, default=1)
    examine = commands.add_parser("analyse", help="analyse a CSV file")
    examine.add_argument("file")
    examine.add_argument("--report", help="write the report here (.md, .html or .json); standard output otherwise")
    load = commands.add_parser("import", help="store a CSV file in the history")
    load.add_argument("file")
    load.add_argument("--db", default="history.db")
    serve = commands.add_parser("serve", help="serve the history to the dashboard")
    serve.add_argument("--db", default="history.db")
    serve.add_argument("--host", default="127.0.0.1")
    serve.add_argument("--port", type=int, default=8100)
#% if realtime
    replay = commands.add_parser("replay", help="send a CSV file to a running server as if it were measured now")
    replay.add_argument("file")
    replay.add_argument("--url", default="http://127.0.0.1:8100")
    replay.add_argument("--speed", type=float, default=1.0, help="multiple of real time")
#% endif
    options = parser.parse_args(argv)
    try:
        return _run(options)
    except (IngestError, OSError) as exc:
        print(f"gridfreq: {exc}", file=sys.stderr)
        return 1


def _run(options: argparse.Namespace) -> int:
    if options.command == "synth":
        series, truth = generate(options.hours * 3600, options.rate, seed=options.seed)
        write_csv(series, options.file)
        print(f"{options.file}: {len(series):,} samples, {len(truth)} disturbances")
    elif options.command == "analyse":
        series, ingested = read_csv(options.file)
        analysis = analyse(series)
        suffix = Path(options.report).suffix if options.report else ".md"
        text = {".html": report.to_html, ".json": report.to_json}.get(suffix, report.to_markdown)(analysis)
        if options.report:
            Path(options.report).write_text(text, encoding="utf-8")
            print(f"{options.report}: {len(analysis.events)} events ({kernels.backend()} kernel)")
        else:
            print(text)
        unused = ingested.malformed + ingested.implausible
        if unused:
            print(f"{unused} of {ingested.rows} rows were not used.", file=sys.stderr)
    elif options.command == "import":
        series, _ = read_csv(options.file)
        print(f"{HistoryStore(options.db).append(series):,} readings stored in {options.db}")
    elif options.command == "serve":
        import uvicorn

        from gridfreq.api import create_app

        uvicorn.run(create_app(HistoryStore(options.db)), host=options.host, port=options.port)
#% if realtime
    elif options.command == "replay":
        from gridfreq.realtime import replay

        series, _ = read_csv(options.file)
        print(f"{replay(series, options.url, options.speed):,} readings sent")
#% endif
    return 0


if __name__ == "__main__":
    sys.exit(main())
