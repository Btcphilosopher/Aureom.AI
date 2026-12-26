import { Background, Controls, Handle, MarkerType, Position, ReactFlow, type Edge, type Node, type NodeProps } from "@xyflow/react";
import "@xyflow/react/dist/style.css";
import { memo, useEffect, useMemo, useRef, useState } from "react";
import { api, blob, useData, type Checkpoint, type EvidenceRow, type GitFile, type Installation, type Project } from "./api";
import { count, when, words } from "./format";
import { arrange } from "./layout";
import { languageFor, monaco } from "./monaco";
import { EvidenceTable, Failure, Ladder, Requirements } from "./parts";

// ---------------------------------------------------------------- overview

function Previews({ slug, stamp }: { slug: string; stamp: string }) {
  const { data } = useData<{ component: string; name: string; path: string; at: number }[]>(`/projects/${slug}/previews`, (e) => e.project === slug && e.type === "job.finished");
  const [pictures, setPictures] = useState<{ name: string; url: string }[]>([]);
  useEffect(() => {
    let urls: string[] = [];
    let gone = false;
    void Promise.all((data ?? []).map(async (p) => ({ name: p.name, url: URL.createObjectURL(await blob(`/projects/${slug}/preview?path=${encodeURIComponent(p.path)}`)) }))).then((made) => {
      urls = made.map((m) => m.url);
      if (gone) urls.forEach(URL.revokeObjectURL);
      else setPictures(made);
    }, () => undefined);
    return () => {
      gone = true;
      urls.forEach(URL.revokeObjectURL);
    };
  }, [data, slug, stamp]);
  if (!pictures.length) return null;
  return (
    <section>
      <h2>The application</h2>
      <p className="lead">Rendered by the project's own code with example data.</p>
      <div className="previews">{pictures.map((p) => <figure key={p.name}><a href={p.url} target="_blank" rel="noreferrer"><img src={p.url} alt={`Screen: ${words(p.name)}`} /></a><figcaption>{words(p.name).replace(/-/g, " ")}</figcaption></figure>)}</div>
    </section>
  );
}

export function Overview({ project, onOutput }: { project: Project; onOutput: (id: string) => void }) {
  const spec = project.memory.specification;
  const { manifest, memory } = project;
  const packages = Object.values(manifest.dependencies).reduce((n, d) => n + d.length, 0);
  return (
    <div className="page">
      <section>
        <h2>What is proven</h2>
        <p className="lead">Each step needs its own proof, and a proof only counts for the exact files it was made with.</p>
        <EvidenceTable rows={project.evidence} onOutput={onOutput} />
      </section>
      <Previews slug={project.slug} stamp={memory.history.at(-1)?.at ?? ""} />
      {spec && (
        <section>
          <h2>Requirements</h2>
          <Requirements items={spec.requirements} />
        </section>
      )}
      {memory.limitations.length > 0 && <section><h2>Limitations</h2><ul className="plain">{memory.limitations.map((l) => <li key={l}>{l}</li>)}</ul></section>}
      {memory.decisions.length > 0 && <section><h2>Decisions and assumptions</h2><ul className="plain">{memory.decisions.map((d, i) => <li key={i}>{d}</li>)}</ul></section>}
      <section>
        <h2>Built with</h2>
        <dl className="facts">
          {Object.entries(manifest.toolchains).map(([tool, version]) => <div key={tool}><dt>{tool}</dt><dd>{version}</dd></div>)}
          <div><dt>Packages</dt><dd>{packages} with exact versions in genii.json</dd></div>
          <div><dt>Location</dt><dd className="mono">{project.location}</dd></div>
          {spec?.blueprint && <div><dt>Source of the code</dt><dd>{spec.analysed_by === "rules" ? (spec.blueprint === "starter" ? "Starter skeleton" : `Built-in blueprint “${words(spec.blueprint)}”, configured for this request`) : `Specification and code by ${spec.analysed_by}`}</dd></div>}
        </dl>
      </section>
    </div>
  );
}

// ---------------------------------------------------------------- architecture

interface GraphNode { id: string; label: string; kind: "component" | "file" | "table"; parent: string | null; language: string | null; detail: { role?: string; lines?: number; test?: boolean; columns?: { name: string; type: string; key: string | null }[] } }
interface GraphData { nodes: GraphNode[]; edges: { source: string; target: string; kind: string; label: string }[]; mermaid: Record<string, string> }

const ComponentNode = memo(({ data }: NodeProps<Node<{ node: GraphNode; row?: EvidenceRow }>>) => (
  <div className="box component">
    <Handle type="target" position={Position.Left} />
    <div>{data.row && <Ladder row={data.row} />}<b>{data.node.label}</b></div>
    <small>{data.node.detail.role}, {data.node.language}</small>
    <Handle type="source" position={Position.Right} />
  </div>
));
const FileNode = memo(({ data }: NodeProps<Node<{ node: GraphNode }>>) => (
  <div className="box file" title={`${data.node.id}, ${data.node.detail.lines} lines`}>
    <Handle type="target" position={Position.Left} />
    {data.node.label}
    <Handle type="source" position={Position.Right} />
  </div>
));
const TableNode = memo(({ data }: NodeProps<Node<{ node: GraphNode }>>) => (
  <div className="box table">
    <Handle type="target" position={Position.Left} />
    <b>{data.node.label}</b>
    <ul>{data.node.detail.columns?.map((c) => <li key={c.name}><span>{c.name}</span><small>{c.key === "primary" ? "key" : c.key === "foreign" ? "link" : c.type.toLowerCase()}</small></li>)}</ul>
    <Handle type="source" position={Position.Right} />
  </div>
));
const GroupNode = memo(({ data }: NodeProps<Node<{ label: string }>>) => <div className="group">{data.label}</div>);
const NODES = { component: ComponentNode, file: FileNode, table: TableNode, group: GroupNode };

function flow(graph: GraphData, view: string, evidence: EvidenceRow[]): { nodes: Node[]; edges: Edge[] } {
  const shown = graph.nodes.filter((n) => n.kind === (view === "components" ? "component" : view === "files" ? "file" : "table") && !(view === "files" && n.detail.test));
  const ids = new Set(shown.map((n) => n.id));
  const links = graph.edges.filter((e) => ids.has(e.source) && ids.has(e.target));
  const edges: Edge[] = links.map((e, i) => ({ id: `${i}`, source: e.source, target: e.target, label: view === "files" ? undefined : e.label, markerEnd: { type: MarkerType.ArrowClosed } }));
  const box = (n: GraphNode) => ({ id: n.id, width: n.kind === "component" ? 230 : n.kind === "table" ? 220 : 24 + n.label.length * 7.4, height: n.kind === "component" ? 62 : n.kind === "table" ? 38 + 20 * (n.detail.columns?.length ?? 0) : 30 });
  if (view !== "files") {
    const placed = arrange(shown.map(box), links, view === "components" ? 230 : 110, 40, 4);
    return { edges, nodes: shown.map((n) => ({ id: n.id, type: n.kind, position: placed.get(n.id)!, data: { node: n, row: evidence.find((r) => r.component === n.label) } })) };
  }
  // Files are arranged inside their component, and the components below one another.
  const nodes: Node[] = [];
  let top = 0;
  for (const component of graph.nodes.filter((n) => n.kind === "component")) {
    const mine = shown.filter((n) => n.parent === component.id && links.some((l) => l.source === n.id || l.target === n.id));
    if (!mine.length) continue;
    const boxes = mine.map(box);
    const placed = arrange(boxes, links, 70, 12, 9);
    const minY = Math.min(...[...placed.values()].map((p) => p.y));
    const width = Math.max(...boxes.map((b) => placed.get(b.id)!.x + b.width)) + 32;
    const height = Math.max(...boxes.map((b) => placed.get(b.id)!.y + b.height)) - minY + 58;
    nodes.push({ id: component.id, type: "group", position: { x: 0, y: top }, data: { label: component.label }, style: { width, height }, selectable: false });
    for (const n of mine) nodes.push({ id: n.id, type: "file", parentId: component.id, extent: "parent", position: { x: placed.get(n.id)!.x + 16, y: placed.get(n.id)!.y - minY + 42 }, data: { node: n } });
    top += height + 40;
  }
  const have = new Set(nodes.map((n) => n.id));
  return { nodes, edges: edges.filter((e) => have.has(e.source) && have.has(e.target)) };
}

export function Architecture({ project, onOpen }: { project: Project; onOpen: (path: string) => void }) {
  const { data: graph, error } = useData<GraphData>(`/projects/${project.slug}/graph`, (e) => e.project === project.slug && ["changes.applied", "files.saved"].includes(e.type));
  const [view, setView] = useState("components");
  const [copied, setCopied] = useState(false);
  const views = [["components", "Components"], ["files", "Files"], ...(graph?.nodes.some((n) => n.kind === "table") ? [["database", "Database"]] : [])] as [string, string][];
  const drawn = useMemo(() => (graph ? flow(graph, view, project.evidence) : { nodes: [], edges: [] }), [graph, view, project.evidence]);
  return (
    <div className="architecture">
      <div className="row bar">
        {views.map(([id, title]) => <button key={id} aria-pressed={view === id} onClick={() => setView(id)}>{title}</button>)}
        <small>Read from the source files. An arrow points to what is used.</small>
        <span className="space" />
        <button onClick={() => graph && void navigator.clipboard.writeText(graph.mermaid[view]!).then(() => (setCopied(true), setTimeout(() => setCopied(false), 1500)))}>{copied ? "Copied" : "Copy as Mermaid"}</button>
      </div>
      <Failure text={error} />
      <div className="canvas">
        <ReactFlow key={view} nodes={drawn.nodes} edges={drawn.edges} nodeTypes={NODES} fitView minZoom={0.15} nodesConnectable={false} onNodeClick={(_, n) => n.type === "file" && onOpen(n.id)}>
          <Background gap={20} />
          <Controls showInteractive={false} />
        </ReactFlow>
      </div>
    </div>
  );
}

// ---------------------------------------------------------------- version control

function Compare({ slug, path }: { slug: string; path: string }) {
  const host = useRef<HTMLDivElement>(null);
  const [error, setError] = useState("");
  useEffect(() => {
    const view = monaco.editor.createDiffEditor(host.current!, { readOnly: true, automaticLayout: true, renderSideBySide: true, theme: "genii", fontFamily: "'IBM Plex Mono', monospace", fontSize: 12.5, minimap: { enabled: false }, scrollBeyondLastLine: false, hideUnchangedRegions: { enabled: true } });
    let models: monaco.editor.ITextModel[] = [];
    let gone = false;
    const at = encodeURIComponent(path);
    Promise.all([api<{ content: string | null }>("GET", `/projects/${slug}/git/file?path=${at}`), api<{ content: string; language: string | null }>("GET", `/projects/${slug}/file?path=${at}`).catch(() => ({ content: "", language: null }))]).then(([old, now]) => {
      if (gone) return;
      const language = languageFor(path, now.language);
      models = [monaco.editor.createModel(old.content ?? "", language), monaco.editor.createModel(now.content, language)];
      view.setModel({ original: models[0]!, modified: models[1]! });
    }, (e: Error) => setError(e.message));
    return () => {
      gone = true;
      view.dispose();
      models.forEach((m) => m.dispose());
    };
  }, [slug, path]);
  return <><Failure text={error} /><div className="host" ref={host} /></>;
}

const REASON: Record<string, string> = { before: "Before", green: "Tests passed after" };

export function Changes({ project }: { project: Project }) {
  const slug = project.slug;
  const { data: git, reload, error } = useData<{ branch: string; head: string | null; branches: string[]; files: GitFile[]; log: { id: string; author: string; at: string; subject: string }[]; checkpoints: Checkpoint[] }>(`/projects/${slug}/git`, (e) => e.project === slug && ["changes.applied", "files.saved", "job.finished"].includes(e.type));
  const [path, setPath] = useState("");
  const [message, setMessage] = useState("");
  const [branch, setBranch] = useState("");
  const [failed, setFailed] = useState("");
  const act = (address: string, body: unknown) => api("POST", `/projects/${slug}/git/${address}`, body).then(() => (setFailed(""), reload()), (e: Error) => setFailed(e.message));
  const chosen = git?.files.some((f) => f.path === path) ? path : "";
  return (
    <div className="changes">
      <div className="side">
        <Failure text={error || failed} />
        <h3>{git?.files.length ? `${count(git.files.length, "changed file")} on ${git.branch}` : `No changes on ${git?.branch ?? ""}`}</h3>
        <ul className="files">{git?.files.map((f) => <li key={f.path}><button className={`file${f.path === chosen ? " current" : ""}`} onClick={() => setPath(f.path)}><span>{f.path.split("/").at(-1)}</span><span className="clip"><bdi>{f.path.split("/").slice(0, -1).join("/")}</bdi></span><small>{f.state === "untracked" ? "new" : f.state}</small></button></li>)}</ul>
        {!!git?.files.length && (
          <form onSubmit={(e) => (e.preventDefault(), void act("commit", { message }).then(() => setMessage("")))}>
            <label>Commit message<textarea rows={2} value={message} onChange={(e) => setMessage(e.target.value)} /></label>
            <button className="primary" disabled={!message.trim()}>Commit {count(git.files.length, "file")}</button>
          </form>
        )}
        {git?.head && (
          <form className="row" onSubmit={(e) => (e.preventDefault(), void act("branch", { name: branch, create: !git.branches.includes(branch) }).then(() => setBranch("")))}>
            <input aria-label="Branch" list="branches" placeholder="Branch name" value={branch} onChange={(e) => setBranch(e.target.value)} />
            <datalist id="branches">{git.branches.map((b) => <option key={b} value={b} />)}</datalist>
            <button disabled={!branch.trim() || branch === git.branch}>{git.branches.includes(branch) ? "Switch" : "Create branch"}</button>
          </form>
        )}
        {!!git?.log.length && <><h3>Commits</h3><ul className="history">{git.log.map((c) => <li key={c.id}><span>{c.subject}</span><small>{c.id.slice(0, 8)}, {c.author}, {when(c.at)}</small></li>)}</ul></>}
        <h3>Checkpoints</h3>
        <p className="lead">Taken before every change. They are kept apart from your commits.</p>
        <ul className="history">{git?.checkpoints.map((c) => (
          <li key={c.id}>
            <span title={c.instruction ?? undefined}>{c.instruction ? `${REASON[c.label.split("|")[0]!] ?? ""} “${c.instruction.length > 70 ? `${c.instruction.slice(0, 68)}…` : c.instruction}”` : c.label.split("|")[0] === "before" ? "Before a restore" : c.label.split("|")[0]}</span><small>{when(c.at)}</small>
            <button onClick={() => confirm("Return all files to this state? The present state is kept as a checkpoint, so you can come back.") && void act("restore", { checkpoint: c.id })}>Restore</button>
          </li>
        ))}</ul>
      </div>
      <div className="compare">{chosen ? <Compare key={chosen} slug={slug} path={chosen} /> : <div className="empty">Choose a file to compare it with the last commit.</div>}</div>
    </div>
  );
}

// ---------------------------------------------------------------- team and settings

interface Message { id: string; at: string; sender: string; recipient: string; kind: string; subject: string; body: string; paths: string[] }
export function Team({ project, state }: { project: Project; state: Installation }) {
  const { data: messages } = useData<Message[]>(`/projects/${project.slug}/messages`, (e) => e.project === project.slug && e.type === "agent.message");
  const { data: files } = useData<{ path: string; owner: string }[]>(`/projects/${project.slug}/files`);
  const [policy, setPolicy] = useState(project.policy);
  const [error, setError] = useState("");
  const name = (id: string) => state.agents.find((a) => a.id === id)?.name ?? id;
  const owned = (id: string) => files?.filter((f) => f.owner === id).length ?? 0;
  const change = (action: string, value: string) => {
    const next = { ...policy, [action]: value };
    if (!value) delete next[action];
    api("PUT", `/projects/${project.slug}/policy`, next).then(() => (setPolicy(next), setError("")), (e: Error) => setError(e.message));
  };
  return (
    <div className="page">
      <section>
        <h2>Permissions</h2>
        <p className="lead">What GENII CODE may do in this project. Consequential actions are asked about every time, or can be forbidden.</p>
        <Failure text={error} />
        <ul className="policy">
          {state.actions.map((a) => (
            <li key={a.id}>
              <label htmlFor={`p-${a.id}`}>{a.title}</label>
              <select id={`p-${a.id}`} value={policy[a.id] ?? ""} onChange={(e) => change(a.id, e.target.value)}>
                <option value="">{a.consequential ? "Ask every time" : a.default === "allow" ? "Allow (default)" : "Ask, except in autonomous mode"}</option>
                {!a.consequential && <option value="ask">Always ask</option>}
                {!a.consequential && a.default !== "allow" && <option value="allow">Always allow</option>}
                <option value="deny">Never</option>
              </select>
            </li>
          ))}
        </ul>
      </section>
      <section>
        <h2>Agents</h2>
        <p className="lead">{state.model.available ? `Played by ${state.model.model}. Each can only change its own files and asks the others for the rest.` : "No model is configured. The roles show who is responsible for which file; the work itself is done by the built-in engine."}</p>
        <ul className="agents">{state.agents.map((a) => <li key={a.id} className={owned(a.id) ? "" : "idle"}><b>{a.name}</b><small>{a.responsibility}</small><small>{owned(a.id) ? count(owned(a.id), "file") : "no files here"}</small></li>)}</ul>
      </section>
      <section>
        <h2>Messages</h2>
        <ul className="messages">{messages?.slice(0, 80).map((m) => <li key={m.id}><small>{when(m.at)}</small><div><b>{name(m.sender)}</b> to {name(m.recipient)}: {m.subject}{m.body && m.body !== m.subject && <small>{m.body}</small>}</div><small>{words(m.kind)}</small></li>)}</ul>
      </section>
    </div>
  );
}

