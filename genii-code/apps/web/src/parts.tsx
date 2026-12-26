import type { ReactNode } from "react";
import type { DiffRow, EvidenceRow, LevelName, Requirement, State } from "./api";
import { words } from "./format";

/** Icons are drawn here so that state never depends on colour alone. */
const PATHS: Record<string, ReactNode> = {
  proven: <path d="M3 8.5l3.2 3.2L13 5" />, done: <path d="M3 8.5l3.2 3.2L13 5" />, tested: <path d="M3 8.5l3.2 3.2L13 5" />, passed: <path d="M3 8.5l3.2 3.2L13 5" />,
  failed: <path d="M4 4l8 8M12 4l-8 8" />, failing: <path d="M4 4l8 8M12 4l-8 8" />, error: <path d="M4 4l8 8M12 4l-8 8" />,
  stale: <path d="M12.5 6A5 5 0 1 0 13 9M12.8 2.8V6H9.6" />, warning: <path d="M8 3v6M8 12v.6" />, stopped: <path d="M5 5h6v6H5z" />, none: <path d="M4.5 8h7" />, not_applicable: <path d="M7.6 8h.8" />,
  unchanged: <path d="M4 6.2h8M4 9.8h8" />, running: <circle cx="8" cy="8" r="4.6" strokeDasharray="18 12" />, implemented: <circle cx="8" cy="8" r="3.6" />, specified: <circle cx="8" cy="8" r="3.6" strokeDasharray="2 2.4" />,
  not_implemented: <path d="M4.5 8h7" />, missing: <path d="M4.5 8h7" />, blocked: <path d="M4.5 8h7" />, skipped: <path d="M4 5l4 3-4 3zM11 5v6" />,
};
const TONE: Record<string, string> = {
  proven: "good", done: "good", tested: "good", passed: "good", completed: "good", verified: "good", failed: "bad", failing: "bad", error: "bad", critical: "bad", high: "bad", stale: "warn", warning: "warn", medium: "warn", stopped: "warn",
  interrupted: "warn", needs_input: "warn", waiting: "warn", running: "busy", queued: "busy", implemented: "busy",
};
export const tone = (state: string): string => TONE[state] ?? "quiet";

export function Icon({ state, label }: { state: string; label?: string }) {
  return (
    <svg className={`icon ${tone(state)}${state === "running" ? " turning" : ""}`} viewBox="0 0 16 16" role={label ? "img" : undefined} aria-label={label} aria-hidden={label ? undefined : true}>
      {PATHS[state] ?? PATHS.none}
    </svg>
  );
}

export const LEVELS: { id: LevelName; title: string; meaning: string }[] = [
  { id: "generated", title: "Generated", meaning: "Files were written" },
  { id: "compiled", title: "Compiled", meaning: "The real compiler accepted them" },
  { id: "tested", title: "Tested", meaning: "Its tests ran and passed" },
  { id: "benchmarked", title: "Benchmarked", meaning: "Its speed was measured" },
  { id: "verified", title: "Verified", meaning: "Results were checked against known answers" },
];
const STATES: Record<State, string> = { proven: "proven", failed: "failed", stale: "out of date: files changed since", none: "not shown yet", not_applicable: "does not apply" };

/** Five steps that each need their own proof. A step is filled only while the proof belongs to the current files. */
export function Ladder({ row }: { row: EvidenceRow }) {
  return (
    <span className="ladder" role="img" aria-label={LEVELS.map((l) => `${l.title}: ${STATES[row.levels[l.id].state]}`).join(", ")}>
      {LEVELS.map((l, i) => (
        <i key={l.id} className={row.levels[l.id].state} style={{ height: `${6 + i * 3}px` }} title={`${l.title}: ${STATES[row.levels[l.id].state]}${row.levels[l.id].summary ? `. ${row.levels[l.id].summary}` : ""}`} />
      ))}
    </span>
  );
}

export function EvidenceTable({ rows, onOutput }: { rows: EvidenceRow[]; onOutput: (id: string) => void }) {
  return (
    <div className="scroll">
      <table className="evidence">
        <thead>
          <tr>
            <th scope="col">Component</th>
            {LEVELS.map((l) => <th scope="col" key={l.id} title={l.meaning}>{l.title}</th>)}
          </tr>
        </thead>
        <tbody>
          {rows.map((row) => (
            <tr key={row.component}>
              <th scope="row">
                <div><Ladder row={row} /><span>{row.component}<small>{row.role}</small></span></div>
              </th>
              {LEVELS.map(({ id }) => {
                const level = row.levels[id];
                const body = (
                  <>
                    <Icon state={level.state} label={STATES[level.state]} />
                    <span>{level.state === "proven" || level.state === "failed" ? level.summary || STATES[level.state] : level.state === "stale" ? "Out of date" : level.state === "none" ? "Not shown yet" : "Does not apply"}</span>
                  </>
                );
                return <td key={id} className={level.state}>{level.execution_id ? <button className="cell" onClick={() => onOutput(level.execution_id!)} title="Show the output this is based on">{body}</button> : <span className="cell">{body}</span>}</td>;
              })}
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

export function Requirements({ items }: { items: Requirement[] }) {
  return (
    <ul className="requirements">
      {items.map((r) => (
        <li key={r.id}>
          <Icon state={r.status} label={words(r.status)} />
          <div>
            <p><b>{r.id}</b> {r.text}</p>
            <small>{r.status === "tested" ? r.note : `${words(r.status)[0]!.toUpperCase()}${words(r.status).slice(1)}. ${r.note ?? ""}`}</small>
          </div>
        </li>
      ))}
    </ul>
  );
}

export function Diff({ text }: { text: string }) {
  const lines = text.split("\n").filter((l) => !l.startsWith("---") && !l.startsWith("+++"));
  return (
    <pre className="diff" tabIndex={0}>
      {lines.map((line, i) => <span key={i} className={line.startsWith("@@") ? "at" : line[0] === "+" ? "add" : line[0] === "-" ? "del" : ""}>{line || " "}{"\n"}</span>)}
    </pre>
  );
}

const ACTION = { create: "new", modify: "changed", delete: "deleted" };
export function DiffList({ rows }: { rows: DiffRow[] }) {
  return (
    <div className="difflist">
      {rows.map((row) => (
        <details key={row.path}>
          <summary>
            <span className="path">{row.path}</span>
            <small>{ACTION[row.action]}{row.merge === "merged" ? ", merged with your edits" : ""}</small>
            <span className="count"><ins>+{row.added}</ins> <del>−{row.removed}</del></span>
          </summary>
          <Diff text={row.diff} />
        </details>
      ))}
    </div>
  );
}

/** The few Markdown forms that answers use: paragraphs, lists, code, bold. Text never becomes HTML. */
export function Prose({ text }: { text: string }) {
  const inline = (line: string) => line.split(/(`[^`]+`|\*\*[^*]+\*\*)/).map((part, i) => (part.startsWith("`") ? <code key={i}>{part.slice(1, -1)}</code> : part.startsWith("**") ? <b key={i}>{part.slice(2, -2)}</b> : part));
  return (
    <div className="prose">
      {text.split(/(```[\s\S]*?```)/).map((part, i) =>
        part.startsWith("```") ? <pre key={i} tabIndex={0}>{part.replace(/^```\w*\n?|\n?```$/g, "")}</pre>
        : part.split(/\n{2,}/).filter((p) => p.trim()).map((p, j) => {
            const rows = p.trim().split("\n");
            return rows.every((r) => /^[-*] /.test(r)) ? <ul key={`${i}.${j}`}>{rows.map((r, k) => <li key={k}>{inline(r.slice(2))}</li>)}</ul> : <p key={`${i}.${j}`}>{inline(p.trim())}</p>;
          }),
      )}
    </div>
  );
}

export const Failure = ({ text }: { text: string }) => (text ? <p className="failure" role="alert"><Icon state="failed" /> {text}</p> : null);
