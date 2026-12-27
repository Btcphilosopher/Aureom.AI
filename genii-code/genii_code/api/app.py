"""HTTP and WebSocket interface for the web IDE.

The server listens on this computer only. Every request needs the access token from
`<GENII_HOME>/token`; the Host and Origin headers are checked as well, so that other web pages open in
the same browser cannot reach it.
"""

# Without `from __future__ import annotations`: FastAPI could not resolve the dependencies that `create_app` defines.
import asyncio
import contextlib
import hmac
import json
import os
import secrets
import threading
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Annotated, Any, Literal

from fastapi import Depends, FastAPI, HTTPException, Request, WebSocket, WebSocketDisconnect
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from genii_code import __version__
from genii_code.agents.roster import ROSTER
from genii_code.architecture.graph import build as build_graph
from genii_code.architecture.graph import mermaid
from genii_code.config import Settings
from genii_code.core.models import ChangeSet, Event, FileChange, Intent, Mode
from genii_code.editor.lsp import LanguageServers, LspError, server_for
from genii_code.editor.symbols import extract, language_of
from genii_code.execution.sandbox import SandboxUnavailable, isolation_backend
from genii_code.execution.terminal import Terminal
from genii_code.execution.toolchains import status as toolchain_status
from genii_code.execution.toolchains import verify_all
from genii_code.generation.blueprints import by_id
from genii_code.llm import describe
from genii_code.orchestration.engine import Engine
from genii_code.orchestration.policy import ACTIONS, validate_policy
from genii_code.project.dependencies import sbom
from genii_code.project.project import MANIFEST, Project, ProjectError
from genii_code.project.workspace import WorkspaceError
from genii_code.testing.evidence import Ledger, as_of_now
from genii_code.version_control.git import GitError

WEB = Path(__file__).parent / "web"
CSP = "default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; img-src 'self' data: blob:; font-src 'self' data:; worker-src 'self' blob:; connect-src 'self' ws://127.0.0.1:* ws://localhost:*; frame-ancestors 'none'; base-uri 'none'; form-action 'none'"


def token_for(settings: Settings) -> str:
    """The access token of this installation, readable by its owner only."""
    path = settings.home / "token"
    if not path.exists():
        with contextlib.suppress(FileExistsError):
            descriptor = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
            with os.fdopen(descriptor, "w") as handle:
                handle.write(secrets.token_urlsafe(32))
    return path.read_text().strip()


class NewJob(BaseModel):
    instruction: str = Field(min_length=1, max_length=20_000)
    project: str | None = None
    mode: Mode = Mode.ASSISTED


class Answer(BaseModel):
    approved: bool


class SaveFile(BaseModel):
    path: str
    content: str = Field(max_length=2_000_000)
    base_sha: str | None = None


class FileSaves(BaseModel):
    files: list[SaveFile] = Field(min_length=1, max_length=200)


class DeleteFile(BaseModel):
    path: str
    base_sha: str


class Search(BaseModel):
    query: str = Field(min_length=1, max_length=500)
    regex: bool = False
    case: bool = False
    glob: str | None = None


class LspQuery(BaseModel):
    method: Literal["definition", "references", "hover", "completion", "diagnostics", "rename"]
    path: str
    text: str = Field(max_length=2_000_000)
    line: int = Field(1, ge=1)
    column: int = Field(1, ge=1)
    new_name: str = Field("", pattern=r"^\w*$", max_length=200)


class Commit(BaseModel):
    message: str = Field(min_length=1, max_length=5000)


class Branch(BaseModel):
    name: str
    create: bool = False


class Restore(BaseModel):
    checkpoint: str = Field(pattern=r"^[0-9a-f]{40}$")


def create_app(settings: Settings, engine: Engine | None = None) -> FastAPI:
    engine = engine or Engine(settings)
    token = token_for(settings)
    servers = LanguageServers()
    terminals: set[Terminal] = set()

    # Language servers read compile commands and installed packages once, so a build makes them out of date.
    rebuilt: set[str] = set()

    def refresh(event: Event) -> None:
        if event.type == "exec.finished" and event.data.get("phase") in ("resolve", "compile") and event.project:
            rebuilt.add(event.project)
        elif event.type == "job.finished" and event.project in rebuilt:
            rebuilt.discard(event.project)
            servers.stop(event.project)

    unsubscribe = engine.bus.subscribe(refresh)

    def checkpoints(found: Project) -> list[dict]:
        """With the instruction that each one belongs to. The empty state before the project existed is left out."""
        jobs = {j.id: j for j in engine.store.jobs(found.slug, limit=500)}
        rows = []
        for checkpoint in found.git.checkpoints()[:50]:
            kind, _, name = checkpoint["label"].partition("|")
            job = jobs.get(name)
            if not (kind == "before" and job and job.intent is Intent.CREATE_PROJECT):
                rows.append({**checkpoint, "instruction": job.instruction if job else None})
        return rows

    @asynccontextmanager
    async def lifespan(_app: FastAPI):
        yield
        unsubscribe()
        for terminal in list(terminals):
            terminal.close()
        servers.stop()
        engine.close()

    app = FastAPI(title="GENII CODE", version=__version__, lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None)
    app.state.engine = engine

    # ------------------------------------------------------------------ protection

    def local(host: str | None) -> bool:
        return (host or "").rsplit(":", 1)[0] in ("127.0.0.1", "localhost", "testserver")

    def same_origin(headers) -> bool:
        origin = headers.get("origin")
        return origin is None or origin.split("://", 1)[-1] == headers.get("host")

    def valid(given: str | None) -> bool:
        return given is not None and hmac.compare_digest(given.encode(), token.encode())

    @app.middleware("http")
    async def protect(request: Request, call_next):
        if not local(request.headers.get("host")) or not same_origin(request.headers):
            return JSONResponse({"detail": "This server only answers its own pages."}, 403)
        if request.url.path.startswith("/api/") and not valid(request.headers.get("authorization", "").removeprefix("Bearer ") or None):
            return JSONResponse({"detail": "The access token is missing or wrong. Open the address that `genii-code serve` printed."}, 401)
        response = await call_next(request)
        response.headers.update({"Content-Security-Policy": CSP, "X-Content-Type-Options": "nosniff", "Referrer-Policy": "no-referrer", "Cross-Origin-Resource-Policy": "same-origin"})
        if request.url.path.startswith("/api/"):
            response.headers["Cache-Control"] = "no-store"
        return response

    def failure(status: int):
        async def handler(_request: Request, exc: Exception) -> JSONResponse:
            return JSONResponse({"detail": str(exc)}, status)

        return handler

    app.add_exception_handler(ProjectError, failure(404))
    for kind in (WorkspaceError, GitError, LspError):
        app.add_exception_handler(kind, failure(422))
    app.add_exception_handler(SandboxUnavailable, failure(503))

    def opened(slug: str) -> Project:
        return engine.project(slug)

    Opened = Annotated[Project, Depends(opened)]

    def free(slug: str):
        """Direct changes wait for nobody: while a job works on the project they are refused."""
        lock = engine.lock(slug)
        if not lock.acquire(blocking=False):
            raise HTTPException(409, "A job is working on this project. Wait for it, or cancel it.")
        try:
            yield
        finally:
            lock.release()

    Free = Depends(free)

    # ------------------------------------------------------------------ installation

    @app.get("/api/state")
    def state() -> dict:
        languages = [vars(c) for c in toolchain_status(settings)]
        return {
            "version": __version__, "isolation": isolation_backend(settings), "model": describe(settings), "languages": languages,
            "agents": [{"id": a.id, "name": a.name, "responsibility": a.responsibility} for a in ROSTER], "modes": [m.value for m in Mode],
            "actions": [{"id": a.id, "title": a.title, "consequential": a.consequential, "default": a.default} for a in ACTIONS.values()],
            "limits": {"job_seconds": settings.max_job_seconds, "repair_rounds": settings.max_repair_rounds, "agent_turns": settings.max_agent_turns, "agent_output_tokens": settings.max_agent_output_tokens},
        }  # fmt: skip

    verifying = threading.Lock()

    @app.post("/api/languages/verify", status_code=202)
    def verify_languages() -> dict:
        """Build and test a small project in every installed language. Results arrive as events."""
        if not verifying.acquire(blocking=False):
            raise HTTPException(409, "The check is already running.")

        def work() -> None:
            try:
                verify_all(settings, on_result=lambda c: engine.bus.publish(Event(type="language.checked", message=f"{c.name}: {c.status}", data=vars(c))))
            finally:
                verifying.release()
                engine.bus.publish(Event(type="language.done", message="All languages were checked"))

        threading.Thread(target=work, daemon=True).start()
        return {"started": True}

    # ------------------------------------------------------------------ jobs and approvals

    @app.post("/api/jobs", status_code=202)
    def submit(body: NewJob) -> dict:
        try:
            return engine.submit(body.instruction, body.project, body.mode).model_dump(mode="json")
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from exc

    @app.get("/api/jobs")
    def jobs(project: str | None = None) -> list[dict]:
        return [{**j.model_dump(mode="json", exclude={"result"}), "checkpoints": j.result.get("checkpoints", [])} for j in engine.store.jobs(project, limit=100)]

    @app.get("/api/jobs/{job_id}")
    def job(job_id: str) -> dict:
        found = engine.store.job(job_id)
        if found is None:
            raise HTTPException(404, "No such job.")
        return {**found.model_dump(mode="json"), "approvals": [a.model_dump(mode="json") for a in engine.store.approvals(job_id=job_id)]}

    @app.get("/api/jobs/{job_id}/events")
    def job_events(job_id: str) -> list[dict]:
        return [e.model_dump(mode="json") for e in engine.store.events(job_id=job_id)]

    @app.post("/api/jobs/{job_id}/cancel")
    def cancel(job_id: str) -> dict:
        try:
            engine.cancel(job_id)
        except KeyError as exc:
            raise HTTPException(409, "This job is not running.") from exc
        return {"cancelled": True}

    @app.get("/api/approvals")
    def approvals() -> list[dict]:
        return [a.model_dump(mode="json") for a in engine.store.approvals(status="pending")]

    @app.post("/api/approvals/{approval_id}")
    def answer(approval_id: str, body: Answer) -> dict:
        try:
            return engine.approvals.answer(approval_id, body.approved).model_dump(mode="json", exclude={"payload"})
        except KeyError as exc:
            raise HTTPException(404, "No such request.") from exc
        except ValueError as exc:
            raise HTTPException(409, str(exc)) from exc

    # ------------------------------------------------------------------ projects

    @app.get("/api/projects")
    def projects() -> list[dict]:
        return engine.store.projects()

    @app.get("/api/projects/{slug}")
    def project(slug: str, found: Opened) -> dict:
        memory, evidence = found.memory, Ledger(found, engine.store).status()
        if memory.specification:
            memory.specification.requirements = as_of_now(memory.specification.requirements, evidence)
        return {
            "slug": slug, "manifest": found.manifest.model_dump(mode="json"), "memory": memory.model_dump(mode="json"), "evidence": evidence,
            "git": found.git.status_dict(), "checkpoints": checkpoints(found), "busy": engine.busy(slug), "policy": engine.store.policy(slug), "location": str(found.repo),
        }  # fmt: skip

    @app.delete("/api/projects/{slug}")
    def delete_project(slug: str, confirm: str = "") -> dict:
        if confirm != slug:
            raise HTTPException(422, "Repeat the project's name to delete it with all its files.")
        servers.stop(slug)
        engine.delete_project(slug)
        return {"deleted": slug}

    @app.put("/api/projects/{slug}/policy")
    def policy(slug: str, body: dict[str, str], found: Opened) -> dict:
        try:
            engine.store.set_policy(slug, validate_policy(body))
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from exc
        return body

    # ------------------------------------------------------------------ files

    @app.get("/api/projects/{slug}/files")
    def files(found: Opened) -> list[dict]:
        manifest, memory = found.manifest, found.memory
        blueprint = by_id(memory.specification.blueprint if memory.specification else None) or by_id("starter")
        assert blueprint is not None
        generated = {}
        for line in found.git.run("ls-tree", "-r", "refs/genii/generated", check=False).splitlines():
            info, path = line.split("\t", 1)
            generated[path] = info.split()[2]
        present = [p for p in generated if found.workspace.exists(p)]
        hashes = dict(zip(present, found.git.run("hash-object", "--stdin-paths", stdin="\n".join(present)).split(), strict=True)) if present else {}
        rows = []
        for path in found.workspace.files():
            origin = "generated" if path in generated and hashes.get(path) == generated[path] else "edited" if path in generated else "maintained" if path == MANIFEST or path.startswith(".genii/") or path == "docs/diagrams.md" else "added"
            rows.append({"path": path, "language": language_of(path), "owner": blueprint.owner(path, manifest), "origin": origin, "size": (found.repo / path).stat().st_size})
        return rows

    @app.get("/api/projects/{slug}/file")
    def read_file(path: str, found: Opened) -> dict:
        return {"path": path, "content": found.workspace.read(path), "sha": found.workspace.sha(path), "language": language_of(path), "symbols": [{**vars(s), "qualified": s.qualified} for s in extract(path, found.workspace.read(path))], "server": bool(server_for(path))}

    @app.put("/api/projects/{slug}/files", dependencies=[Free])
    def save_files(body: FileSaves, found: Opened) -> dict:
        """Save the user's edits. A file that changed since it was opened is not overwritten."""
        changes = [FileChange(path=f.path, action="create" if f.base_sha is None else "modify", content=f.content, base_sha=f.base_sha, agent="user") for f in body.files]
        conflicts = found.workspace.apply(ChangeSet(summary="Edited by hand", changes=changes))
        if conflicts:
            raise HTTPException(409, "; ".join(f"{c.path}: {c.reason}" for c in conflicts))
        saved = {f.path: found.workspace.sha(f.path) for f in body.files}
        engine.bus.publish(Event(project=found.slug, type="files.saved", message=", ".join(saved), data={"paths": list(saved)}))
        return {"saved": saved}

    @app.delete("/api/projects/{slug}/files", dependencies=[Free])
    def delete_file(body: DeleteFile, found: Opened) -> dict:
        found.git.checkpoint(f"before|delete {body.path}")
        conflicts = found.workspace.apply(ChangeSet(summary="Deleted by hand", changes=[FileChange(path=body.path, action="delete", base_sha=body.base_sha, agent="user")]))
        if conflicts:
            raise HTTPException(409, conflicts[0].reason)
        engine.bus.publish(Event(project=found.slug, type="files.saved", message=body.path, data={"paths": [body.path]}))
        return {"deleted": body.path}

    @app.post("/api/projects/{slug}/search")
    def search(body: Search, found: Opened) -> list[dict]:
        return found.workspace.search(body.query, regex=body.regex, case=body.case, glob=body.glob)

    @app.get("/api/projects/{slug}/symbols")
    def symbols(found: Opened, query: str = "") -> list[dict]:
        wanted, rows = query.lower(), []
        for path in found.workspace.files():
            if language_of(path):
                with contextlib.suppress(WorkspaceError):
                    rows += [{"path": path, "name": s.qualified, "kind": s.kind, "line": s.line} for s in extract(path, found.workspace.read(path)) if wanted in s.qualified.lower()]
        return sorted(rows, key=lambda r: (not r["name"].lower().startswith(wanted), len(r["name"]), r["name"]))[:200]

    @app.post("/api/projects/{slug}/lsp")
    def lsp(body: LspQuery, found: Opened) -> Any:
        return servers.query(found, body.method, body.path, body.text, body.line, body.column, body.new_name)

    @app.get("/api/projects/{slug}/previews")
    def previews(found: Opened) -> list[dict]:
        """Pictures rendered by the project's own preview command."""
        rows = []
        for component in found.manifest.components:
            for path in sorted((found.repo / component.path / "build" / "snapshots").glob("*.png")):
                rows.append({"component": component.name, "name": path.stem, "path": path.relative_to(found.repo).as_posix(), "at": path.stat().st_mtime})
        return rows

    @app.get("/api/projects/{slug}/preview")
    def preview(path: str, found: Opened) -> FileResponse:
        target = found.workspace.resolve(path)
        if target.suffix != ".png" or target.parent.name != "snapshots" or not target.is_file():
            raise HTTPException(404, "No such picture.")
        return FileResponse(target, media_type="image/png")

    # ------------------------------------------------------------------ results

    @app.get("/api/projects/{slug}/executions")
    def executions(slug: str, component: str | None = None) -> list[dict]:
        return [{k: v for k, v in r.items() if k != "output"} for r in engine.store.records("execution", slug, component=component, limit=100)]

    @app.get("/api/executions/{execution_id}")
    def execution(execution_id: str) -> dict:
        found = engine.store.record(execution_id)
        if found is None or "command" not in found:
            raise HTTPException(404, "No such execution.")
        return found

    @app.get("/api/projects/{slug}/tests")
    def tests(found: Opened) -> list[dict]:
        reports = Ledger(found, engine.store).reports()
        return [{**r.model_dump(mode="json"), "passed": r.passed, "failed": r.failed, "skipped": r.skipped} for r in reports.values() if any(c.name == r.component for c in found.manifest.components)]

    @app.get("/api/projects/{slug}/benchmarks")
    def benchmarks(slug: str) -> list[dict]:
        return engine.store.records("benchmark", slug, limit=100)

    @app.get("/api/projects/{slug}/messages")
    def messages(slug: str) -> list[dict]:
        return engine.store.records("message", slug, limit=300)

    @app.get("/api/projects/{slug}/graph")
    def graph(found: Opened) -> dict:
        built = build_graph(found.workspace, found.manifest)
        return {**built.view(), "mermaid": {view: mermaid(built, view) for view in ("components", "files", "database")}}

    @app.get("/api/projects/{slug}/sbom")
    def bill_of_materials(found: Opened) -> dict:
        return sbom(found)

    @app.get("/api/projects/{slug}/export")
    def download(slug: str, found: Opened) -> FileResponse:
        path = settings.home / "exports" / f"{slug}.zip"
        if not path.is_file():
            raise HTTPException(404, "Nothing has been exported yet.")
        return FileResponse(path, media_type="application/zip", filename=path.name)

    # ------------------------------------------------------------------ version control: the user's own actions

    @app.get("/api/projects/{slug}/git")
    def git_state(found: Opened) -> dict:
        return {**found.git.status_dict(), "log": found.git.log(50), "checkpoints": checkpoints(found)}

    @app.get("/api/projects/{slug}/git/file")
    def git_file(path: str, found: Opened, revision: Annotated[str, Field(pattern=r"^(HEAD|[0-9a-f]{40})$")] = "HEAD") -> dict:
        found.workspace.resolve(path)
        return {"path": path, "content": found.git.show(path, revision) if found.git.head() or revision != "HEAD" else None}

    @app.get("/api/projects/{slug}/git/commits/{revision}")
    def git_commit(revision: str, found: Opened) -> dict:
        if not (len(revision) == 40 and all(c in "0123456789abcdef" for c in revision)):
            raise HTTPException(422, "Not a commit id.")
        return found.git.describe(revision)

    @app.post("/api/projects/{slug}/git/commit", dependencies=[Free])
    def commit(body: Commit, found: Opened) -> dict:
        return {"id": found.git.commit(body.message)}

    @app.post("/api/projects/{slug}/git/branch", dependencies=[Free])
    def branch(body: Branch, found: Opened) -> dict:
        found.git.create_branch(body.name) if body.create else found.git.switch(body.name)
        return {"branch": found.git.branch()}

    @app.post("/api/projects/{slug}/git/restore", dependencies=[Free])
    def restore(body: Restore, found: Opened) -> dict:
        """Return to a checkpoint. The present state is kept as a checkpoint first, so this can be undone."""
        if body.checkpoint not in {c["id"] for c in checkpoints(found)}:
            raise HTTPException(404, "No such checkpoint.")
        kept = found.git.checkpoint("before|restore")
        paths = found.git.restore(body.checkpoint)
        engine.bus.publish(Event(project=found.slug, type="files.saved", message=f"Restored {len(paths)} files", data={"paths": paths}))
        return {"restored": paths, "previous": kept}

    # ------------------------------------------------------------------ live connections

    async def admit(socket: WebSocket) -> bool:
        """The token travels as a WebSocket subprotocol, because browsers cannot set headers and addresses get logged."""
        offered = [p.strip() for p in socket.headers.get("sec-websocket-protocol", "").split(",")]
        if not local(socket.headers.get("host")) or not same_origin(socket.headers) or len(offered) != 2 or offered[0] != "genii" or not valid(offered[1]):
            await socket.close(4401)
            return False
        await socket.accept(subprotocol="genii")
        return True

    @app.websocket("/api/events")
    async def events(socket: WebSocket) -> None:
        if not await admit(socket):
            return
        loop = asyncio.get_running_loop()
        queue: asyncio.Queue[dict] = asyncio.Queue(maxsize=5000)

        def enqueue(item: dict) -> None:
            if queue.full() and item["seq"] == 0:
                return  # drop live output, never a stored event; the client reloads those if it falls behind
            with contextlib.suppress(asyncio.QueueFull):
                queue.put_nowait(item)

        unsubscribe = engine.bus.subscribe(lambda e: loop.call_soon_threadsafe(enqueue, e.model_dump(mode="json")))
        reader = asyncio.create_task(socket.receive_text())
        try:
            await socket.send_json({"type": "hello", "seq": engine.store.last_event()})
            while True:
                getter = asyncio.create_task(queue.get())
                done, _ = await asyncio.wait({getter, reader}, return_when=asyncio.FIRST_COMPLETED)
                if reader in done:
                    getter.cancel()
                    break
                await socket.send_json(getter.result())
        except (WebSocketDisconnect, RuntimeError):
            pass
        finally:
            unsubscribe()
            reader.cancel()
            with contextlib.suppress(BaseException):
                await reader

    @app.websocket("/api/projects/{slug}/terminal")
    async def terminal(socket: WebSocket, slug: str, network: bool = False) -> None:
        if not await admit(socket):
            return
        loop = asyncio.get_running_loop()
        output: asyncio.Queue[bytes | str] = asyncio.Queue()
        try:
            session = Terminal(engine.project(slug), lambda data: loop.call_soon_threadsafe(output.put_nowait, data), lambda why: loop.call_soon_threadsafe(output.put_nowait, why), network=network)
        except (ProjectError, SandboxUnavailable) as exc:
            await socket.send_text(json.dumps({"exit": str(exc)}))
            await socket.close()
            return
        terminals.add(session)

        async def forward() -> None:
            while True:
                item = await output.get()
                if isinstance(item, str):
                    await socket.send_text(json.dumps({"exit": item}))
                    await socket.close()
                    return
                await socket.send_bytes(item)

        sender = asyncio.create_task(forward())
        try:
            while True:
                message = await socket.receive()
                if message["type"] == "websocket.disconnect":
                    break
                if message.get("bytes"):
                    await asyncio.to_thread(session.write, message["bytes"])
                elif message.get("text"):
                    size = json.loads(message["text"])
                    session.resize(int(size["columns"]), int(size["rows"]))
        except (WebSocketDisconnect, RuntimeError, ValueError, KeyError):
            pass
        finally:
            session.close()
            terminals.discard(session)
            sender.cancel()

    # ------------------------------------------------------------------ pages

    if (WEB / "index.html").is_file():
        app.mount("/", StaticFiles(directory=WEB, html=True), name="web")
    else:

        @app.get("/")
        def missing() -> JSONResponse:
            return JSONResponse({"detail": "The web interface has not been built. Run `npm ci && npm run build` in apps/web."}, 503)

    return app
