"""A protocol-faithful fake engine worker for fast, deterministic tests.

Speaks aureom.engine/1 exactly like the Blender worker (marker-prefixed
stdout, ack/progress/result/failure, cancel, shutdown) but implements the
operations with plain Python. Usage: python fake_worker.py --src <src> [--allow-debug-ops]
"""
import json
import os
import queue
import sys
import threading
import time

args = sys.argv[1:]
sys.path.insert(0, args[args.index("--src") + 1])
from aureom_cgi.core.imageio import write_png  # noqa: E402
from aureom_cgi.core.primitives import generate  # noqa: E402
from aureom_cgi.engine import protocol as P  # noqa: E402

out = os.fdopen(os.dup(1), "wb", buffering=0)
os.dup2(2, 1)
lock = threading.Lock()
cancelled = set()
inbox = queue.Queue()
allow_debug = "--allow-debug-ops" in args


def send(msg):
    with lock:
        out.write(P.encode(msg, marker=True))


def reader():
    for raw in sys.stdin.buffer:
        msg = json.loads(raw)
        if msg.get("kind") == P.CANCEL:
            cancelled.add(msg["request_id"])
        elif msg.get("kind") == P.SHUTDOWN:
            inbox.put(None)
            return
        else:
            inbox.put(msg)
    inbox.put(None)


class Cancelled(Exception):
    pass


def check(req):
    if req.request_id in cancelled:
        raise Cancelled()


def op_hello(req, p):
    return {"blender_version": [9, 9, 9], "blender_version_string": "fake", "python_version": sys.version.split()[0],
            "capabilities": {"render_engines_selectable": ["cycles"]}, "pid": os.getpid()}


def op_debug_sleep(req, p):
    end = time.time() + p["seconds"]
    while time.time() < end:
        check(req)
        time.sleep(0.01)
    return {"slept": p["seconds"]}


def op_debug_crash(req, p):
    os._exit(9)


def op_evaluate_meshes(req, p):
    time.sleep(float(p["scene"].get("_delay", 0)))
    res = []
    for item in p["objects"]:
        o = p["scene"]["objects"].get(item["id"])
        m = generate(o["mesh"]["source"]["primitive"], o["mesh"]["source"]["params"])
        import base64
        import struct
        tris = [(f[0], f[k], f[k + 1]) for f in m.faces for k in range(1, len(f) - 1)]
        pos = [c for t in tris for i in t for c in m.vertices[i]]
        res.append({"id": item["id"], "fingerprint": item["fingerprint"], "vertex_count": len(m.vertices),
                    "face_count": len(m.faces), "triangle_count": len(tris), "bounds": None,
                    "positions": base64.b64encode(struct.pack("<%df" % len(pos), *pos)).decode(),
                    "normals": base64.b64encode(struct.pack("<%df" % len(pos), *([0.0, 0.0, 1.0] * (len(pos) // 3)))).decode(),
                    "material_indices": base64.b64encode(struct.pack("<%di" % len(tris), *([0] * len(tris)))).decode()})
    return {"meshes": res, "diagnostics": []}


def op_render_frames(req, p):
    scene = json.load(open(p["scene_path"]))
    r = scene["settings"]["render"]
    w, h = int(r["resolution_x"] * r["percentage"] / 100), int(r["resolution_y"] * r["percentage"] / 100)
    delay = float(scene.get("_frame_delay", 0.05))
    skip = set(scene.get("_skip_frames", []))          # simulate a renderer that silently drops frames
    done = []
    for i, f in enumerate(p["frames"]):
        check(req)
        path = os.path.join(p["output_dir"], f"{p['file_stem']}{f:0{p['digits']}d}.png")
        if p["skip_existing"] and os.path.exists(path):
            send(P.reply(P.PROGRESS, req, fraction=(i + 1) / len(p["frames"]), message="skip",
                         data={"frame": f, "path": path, "skipped": True}))
            continue
        time.sleep(delay)
        if f not in skip:
            tmp = path + ".partial"
            ch = 4 if r["transparent_background"] else 3
            write_png(tmp, w, h, [100] * (w * h * ch), ch)
            os.replace(tmp, path)
        send(P.reply(P.PROGRESS, req, fraction=(i + 1) / len(p["frames"]), message=f"frame {f}",
                     data={"frame": f, "path": path}))
        done.append(f)
    return {"frames": done, "diagnostics": []}


HANDLERS = {"hello": op_hello, "debug_sleep": op_debug_sleep, "debug_crash": op_debug_crash,
            "evaluate_meshes": op_evaluate_meshes, "render_frames": op_render_frames}

threading.Thread(target=reader, daemon=True).start()
print("fake worker noise on stdout that must be ignored", flush=True)
send(P.event("ready", {"pid": os.getpid(), "role": "fake"}))
while True:
    msg = inbox.get()
    if msg is None:
        break
    try:
        req = P.parse_request(msg)
    except P.ProtocolError as e:
        send(P.failure(msg, e.code, str(e)))
        continue
    if req.operation in P.DEBUG_OPERATIONS and not allow_debug:
        send(P.failure(req, P.E_UNSUPPORTED, "debug op"))
        continue
    if req.operation not in HANDLERS:
        send(P.failure(req, P.E_UNSUPPORTED, f"fake worker does not implement {req.operation}"))
        continue
    send(P.reply(P.ACK, req, worker_pid=os.getpid()))
    try:
        send(P.reply(P.RESULT, req, data=HANDLERS[req.operation](req, req.params)))
    except Cancelled:
        send(P.failure(req, P.E_CANCELLED, "cancelled"))
    except Exception as e:
        send(P.failure(req, P.E_ENGINE, repr(e)))
send(P.event("bye"))
