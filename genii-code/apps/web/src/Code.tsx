import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { api, useData, useEvents, type FileRow } from "./api";
import { count, tree, type Branch } from "./format";
import { attach, diagnose, dirty, load, modelOf, monaco, type Buffer, type Marker } from "./monaco";
import { Failure } from "./parts";

export interface Target { path: string; line?: number; column?: number; n: number }
const ORIGIN = { generated: "As generated", edited: "Generated, then edited", added: "Added", maintained: "Maintained by GENII CODE" };

function Folder({ node, depth, current, onOpen, open, toggle }: { node: Branch<FileRow>; depth: number; current: string; onOpen: (p: string) => void; open: Set<string>; toggle: (p: string) => void }) {
  const pad = { paddingLeft: 10 + depth * 14 };
  if (node.leaf)
    return (
      <li>
        <button style={pad} className={`file ${node.leaf.origin}${node.path === current ? " current" : ""}`} aria-current={node.path === current || undefined} onClick={() => onOpen(node.path)} title={`${ORIGIN[node.leaf.origin]}. Responsible: ${node.leaf.owner}`}>
          {node.name}
          {node.leaf.origin === "edited" && <span aria-label="edited">•</span>}
        </button>
      </li>
    );
  const shown = open.has(node.path);
  return (
    <li>
      <button style={pad} className="folder" aria-expanded={shown} onClick={() => toggle(node.path)}>{node.name}</button>
      {shown && <ul>{node.children.map((c) => <Folder key={c.path} node={c} depth={depth + 1} current={current} onOpen={onOpen} open={open} toggle={toggle} />)}</ul>}
    </li>
  );
}

function Find({ slug, onOpen }: { slug: string; onOpen: (path: string, line?: number, column?: number) => void }) {
  const [query, setQuery] = useState("");
  const [kind, setKind] = useState<"text" | "regex" | "symbol">("text");
  const [hits, setHits] = useState<{ path: string; line: number; column?: number; text: string }[]>([]);
  const [error, setError] = useState("");
  useEffect(() => {
    if (!query.trim()) return setHits([]);
    const timer = setTimeout(() => {
      const request = kind === "symbol"
        ? api<{ path: string; line: number; name: string; kind: string }[]>("GET", `/projects/${slug}/symbols?query=${encodeURIComponent(query)}`).then((r) => r.map((s) => ({ path: s.path, line: s.line, text: `${s.kind} ${s.name}` })))
        : api<{ path: string; line: number; column: number; text: string }[]>("POST", `/projects/${slug}/search`, { query, regex: kind === "regex" });
      request.then((r) => (setHits(r), setError("")), (e: Error) => setError(e.message));
    }, 250);
    return () => clearTimeout(timer);
  }, [query, kind, slug]);
  const groups = useMemo(() => Map.groupBy(hits, (h) => h.path), [hits]);
  return (
    <div className="find">
      <div className="row">
        <input type="search" aria-label="Search the project" placeholder="Search" value={query} onChange={(e) => setQuery(e.target.value)} />
        <select aria-label="What to search" value={kind} onChange={(e) => setKind(e.target.value as typeof kind)}>
          <option value="text">Text</option><option value="regex">Pattern</option><option value="symbol">Symbols</option>
        </select>
      </div>
      <Failure text={error} />
      {query.trim() && (
        <div className="hits">
          <small>{hits.length ? `${hits.length}${hits.length >= 500 ? " or more" : ""} in ${count(groups.size, "file")}` : "Nothing found"}</small>
          {[...groups].map(([path, rows]) => (
            <div key={path}>
              <b>{path}</b>
              {rows.slice(0, 50).map((h, i) => <button key={i} onClick={() => onOpen(h.path, h.line, h.column)}><span>{h.line}</span>{h.text.trim()}</button>)}
            </div>
          ))}
        </div>
      )}
    </div>
  );
}

export function Code({ slug, target, visible, onProblems }: { slug: string; target: Target | null; visible: boolean; onProblems: (rows: Marker[]) => void }) {
  const buffers = useRef(new Map<string, Buffer>());
  const host = useRef<HTMLDivElement>(null);
  const editor = useRef<monaco.editor.IStandaloneCodeEditor>(undefined);
  const states = useRef(new Map<string, monaco.editor.ICodeEditorViewState | null>());
  const problems = useRef(new Map<string, Marker[]>());
  const [tabs, setTabs] = useState<string[]>([]);
  const [current, setCurrent] = useState("");
  const [, redraw] = useState(0);
  const [error, setError] = useState("");
  const [folders, setFolders] = useState(new Set<string>());
  const { data: files, error: listing } = useData<FileRow[]>(`/projects/${slug}/files`, (e) => e.project === slug && ["changes.applied", "files.saved", "job.finished"].includes(e.type));
  const branches = useMemo(() => tree(files ?? []), [files]);

  const check = useCallback(async (path: string) => {
    const model = modelOf(slug, path);
    const found = model && (await diagnose(model));
    if (found) {
      problems.current.set(path, found);
      onProblems([...problems.current.values()].flat());
    }
  }, [slug, onProblems]);

  useEvents((e) => {
    if (e.type === "job.finished" && e.project === slug && current) void check(current);
  });

  const open = useCallback(async (path: string, line?: number, column?: number) => {
    try {
      const model = await load(slug, path, buffers.current);
      const view = editor.current!;
      const before = view.getModel();
      if (before && before !== model) states.current.set(before.uri.path.slice(1), view.saveViewState());
      setTabs((t) => (t.includes(path) ? t : [...t, path]));
      setCurrent(path);
      setFolders((f) => new Set([...f, ...path.split("/").slice(0, -1).map((_, i, all) => all.slice(0, i + 1).join("/"))]));
      setError("");
      if (before !== model) {
        view.setModel(model);
        view.restoreViewState(states.current.get(path) ?? null);
      }
      if (line) {
        view.revealLineInCenter(line);
        view.setPosition({ lineNumber: line, column: column ?? 1 });
      }
      view.focus();
      void check(path);
    } catch (e) {
      setError((e as Error).message);
    }
  }, [slug, check]);

  const save = useCallback(async () => {
    const changed = [...buffers.current.values()].filter((b) => dirty(slug, b));
    if (!changed.length) return;
    const texts = changed.map((b) => modelOf(slug, b.path)!.getValue());
    try {
      const { saved } = await api<{ saved: Record<string, string> }>("PUT", `/projects/${slug}/files`, { files: changed.map((b, i) => ({ path: b.path, content: texts[i], base_sha: b.sha })) });
      changed.forEach((b, i) => Object.assign(b, { sha: saved[b.path], saved: texts[i] }));
      setError("");
      redraw((n) => n + 1);
    } catch (e) {
      setError(`Not saved. ${(e as Error).message}`);
    }
  }, [slug]);

  useEffect(() => {
    const view = monaco.editor.create(host.current!, {
      model: null, theme: "genii", automaticLayout: true, fontFamily: "'IBM Plex Mono', monospace", fontSize: 13, lineHeight: 20, minimap: { enabled: false }, scrollBeyondLastLine: false,
      renderLineHighlight: "line", smoothScrolling: true, fixedOverflowWidgets: true, padding: { top: 8 }, bracketPairColorization: { enabled: false }, "semanticHighlighting.enabled": false,
    });
    editor.current = view;
    let timer: ReturnType<typeof setTimeout>;
    view.onDidChangeModelContent(() => {
      redraw((n) => n + 1);
      clearTimeout(timer);
      timer = setTimeout(() => view.getModel() && void check(view.getModel()!.uri.path.slice(1)), 700);
    });
    view.addCommand(monaco.KeyMod.CtrlCmd | monaco.KeyCode.KeyS, () => void save());
    attach({ slug, buffers: buffers.current, open: (p, l, c) => void open(p, l, c), changed: () => redraw((n) => n + 1) });
    return () => {
      clearTimeout(timer);
      attach(null);
      view.dispose();
      monaco.editor.getModels().filter((m) => m.uri.authority === slug).forEach((m) => m.dispose());
    };
  }, [slug, open, save, check]);

  useEffect(() => {
    if (target) void open(target.path, target.line, target.column);
  }, [target, open]);

  // Files changed by a job: reload those without unsaved edits. The others keep the text on the screen, and saving them reports the conflict.
  useEffect(() => {
    for (const buffer of buffers.current.values()) {
      if (dirty(slug, buffer)) continue;
      if (files && !files.some((f) => f.path === buffer.path)) {
        setTabs((t) => t.filter((p) => p !== buffer.path));
        continue;
      }
      void api<{ content: string; sha: string }>("GET", `/projects/${slug}/file?path=${encodeURIComponent(buffer.path)}`).then((f) => {
        if (f.sha === buffer.sha || dirty(slug, buffer)) return;
        Object.assign(buffer, { sha: f.sha, saved: f.content });
        modelOf(slug, buffer.path)?.setValue(f.content);
      }, () => undefined);
    }
  }, [files, slug]);

  const close = (path: string) => {
    const buffer = buffers.current.get(path);
    if (buffer && dirty(slug, buffer) && !confirm(`Discard the unsaved changes in ${path}?`)) return;
    const rest = tabs.filter((t) => t !== path);
    buffers.current.delete(path);
    problems.current.delete(path);
    onProblems([...problems.current.values()].flat());
    setTabs(rest);
    if (path === current) {
      if (rest.length) void open(rest.at(-1)!);
      else {
        editor.current?.setModel(null);
        setCurrent("");
      }
    }
    modelOf(slug, path)?.dispose();
  };
  const reload = async () => {
    buffers.current.delete(current);
    await open(current);
  };
  const unsaved = [...buffers.current.values()].filter((b) => dirty(slug, b)).length;
  const toggle = (path: string) => setFolders((f) => {
    const next = new Set(f);
    if (!next.delete(path)) next.add(path);
    return next;
  });
  return (
    <div className="code" hidden={!visible}>
      <nav className="explorer" aria-label="Files">
        <Find slug={slug} onOpen={(p, l, c) => void open(p, l, c)} />
        <Failure text={listing} />
        <ul className="files">{branches.map((b) => <Folder key={b.path} node={b} depth={0} current={current} onOpen={(p) => void open(p)} open={folders} toggle={toggle} />)}</ul>
      </nav>
      <div className="editor">
        <div className="tabs">
          {tabs.map((path) => {
            const buffer = buffers.current.get(path);
            return (
              <span key={path} className={path === current ? "current" : ""}>
                <button onClick={() => void open(path)} title={path}>{path.split("/").at(-1)}{buffer && dirty(slug, buffer) && <b aria-label="unsaved"> •</b>}</button>
                <button aria-label={`Close ${path}`} onClick={() => close(path)}>×</button>
              </span>
            );
          })}
          <span className="space" />
          {unsaved > 0 && <button className="primary" onClick={() => void save()}>Save {unsaved > 1 ? `${unsaved} files` : ""}</button>}
        </div>
        {error && <div className="row bar"><Failure text={error} />{error.startsWith("Not saved") && <button onClick={() => void reload()}>Load the version on disk</button>}</div>}
        <div className="host" ref={host} />
        {!current && <div className="empty">Open a file to read or edit it. F12 goes to a definition, Shift+F12 lists its uses, F2 renames.</div>}
      </div>
    </div>
  );
}
