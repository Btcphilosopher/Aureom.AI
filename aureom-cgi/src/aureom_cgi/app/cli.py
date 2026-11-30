"""Headless command line: ``aureom-cgi-headless``.

  check-engine                      start a worker, print engine version and capabilities
  info PROJECT                      validate a project, list objects and missing assets
  render PROJECT --still [--frame N]
  render PROJECT --animation [--video] [--background R,G,B]
"""
from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path


def main(argv=None):
    ap = argparse.ArgumentParser(prog="aureom-cgi-headless")
    ap.add_argument("--engine")
    ap.add_argument("--engine-kind", choices=("blender", "bpy"))
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("check-engine")
    p = sub.add_parser("info")
    p.add_argument("project")
    p = sub.add_parser("render")
    p.add_argument("project")
    g = p.add_mutually_exclusive_group(required=True)
    g.add_argument("--still", action="store_true")
    g.add_argument("--animation", action="store_true")
    p.add_argument("--frame", type=int)
    p.add_argument("--video", action="store_true")
    p.add_argument("--background", help="sRGB 0..1 'r,g,b' for videos of transparent renders")
    args = ap.parse_args(argv)

    from ..engine.config import EngineConfig, _guess_kind, discover_engine, probe_version
    from .session import AppSession
    cfg = EngineConfig(args.engine_kind or _guess_kind(args.engine), args.engine) if args.engine else discover_engine()

    if args.cmd == "check-engine":
        if cfg is None:
            print("No engine configured (set AUREOM_ENGINE or use --engine)", file=sys.stderr)
            return 2
        info = probe_version(cfg)
        print(json.dumps(info, indent=2))
        return 0 if info["supported"] else 3

    s = AppSession(cfg, register_session=False)
    try:
        res = s.open_project(Path(args.project))
        if args.cmd == "info":
            d = s.doc
            print(f"{d.name}  ({d.project_id})  revision {d.revision}  format {res.manifest.get('format_version')}")
            for o in d.objects.values():
                print(f"  {o.id}  {o.type:6s}  {o.name}")
            for w in res.warnings:
                print(f"warning: {w}")
            for m in res.missing_assets:
                print(f"MISSING asset {m['name']}: {m['path']} (used by {', '.join(m['used_by'])})")
            return 1 if res.missing_assets else 0
        job = s.render_still(args.frame) if args.still else s.render_animation()
        last = None
        while not s.render.wait(job, 0.5):
            msg = f"{job.state} {len(job.completed_frames)}/{len(job.frames)} {job.message}"
            if msg != last:
                print(msg, flush=True)
                last = msg
        print(job.summary())
        if job.state != "completed":
            return 4
        if args.video:
            bg = tuple(float(x) for x in args.background.split(",")) if args.background else None
            v = s.assemble_video(job, background_srgb=bg)
            print(json.dumps({"video": str(v.path), "encoder": v.encoder, "probe": v.probe}, indent=2))
        return 0
    finally:
        s.close()


if __name__ == "__main__":
    sys.exit(main())
