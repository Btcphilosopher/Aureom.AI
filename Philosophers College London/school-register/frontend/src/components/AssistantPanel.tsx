import { useState, type FormEvent } from "react";
import { Link } from "react-router-dom";
import { api, type Row } from "../api/client";
import { useAuth } from "../lib/auth";
import { useLoad } from "../lib/hooks";
import { Button, ErrorNote, Notice } from "./ui";

interface Turn {
  prompt: string;
  result?: Row;
  error?: string;
}

/**
 * Optional administrative assistant. Read-only: it can find, summarise and flag, but every
 * consequential action (identity change, admission, transfer approval, grades, deletion,
 * safeguarding determinations) is refused and left to an authorised person.
 */
export function AssistantPanel({ onClose }: { onClose: () => void }) {
  const { institutionId } = useAuth();
  const caps = useLoad<Row>(() => api.get("/assistant/capabilities"), []);
  const [prompt, setPrompt] = useState("");
  const [turns, setTurns] = useState<Turn[]>([]);
  const [busy, setBusy] = useState(false);

  const ask = async (text: string) => {
    const p = text.trim();
    if (!p) return;
    setBusy(true);
    setPrompt("");
    try {
      const result = await api.post<Row>("/assistant/query", { prompt: p, institution_id: institutionId || null });
      setTurns((t) => [{ prompt: p, result }, ...t]);
    } catch (e) {
      setTurns((t) => [{ prompt: p, error: e instanceof Error ? e.message : String(e) }, ...t]);
    } finally {
      setBusy(false);
    }
  };

  const submit = (e: FormEvent) => {
    e.preventDefault();
    ask(prompt);
  };

  return (
    <aside aria-label="Administrative assistant" className="flex w-[380px] shrink-0 flex-col border-l border-rule bg-table-50">
      <header className="flex items-center justify-between border-b border-rule bg-white px-4 py-2.5">
        <div>
          <h2 className="text-sm font-semibold">Administrative assistant</h2>
          <p className="text-[11px] text-graphite-500">Read-only · permission-scoped · every request is logged</p>
        </div>
        <button type="button" onClick={onClose} aria-label="Close assistant" className="text-graphite-500 hover:text-graphite-900">
          ✕
        </button>
      </header>
      <form onSubmit={submit} className="border-b border-rule bg-white p-3">
        <label htmlFor="assistant-prompt" className="sr-only">
          Ask the assistant
        </label>
        <textarea
          id="assistant-prompt"
          rows={2}
          value={prompt}
          onChange={(e) => setPrompt(e.target.value)}
          onKeyDown={(e) => {
            if (e.key === "Enter" && !e.shiftKey) {
              e.preventDefault();
              ask(prompt);
            }
          }}
          placeholder="e.g. summarise PCL-00000017"
          className="w-full rounded border border-graphite-300 px-2 py-1.5 text-sm focus:border-steel-600 focus:outline-none"
        />
        <div className="mt-2 flex items-center justify-between">
          <span className="text-[11px] text-graphite-500">{caps.data ? `Model: ${caps.data.llm_provider === "none" ? "rules only (no external AI)" : caps.data.llm_provider}` : ""}</span>
          <Button type="submit" variant="primary" disabled={busy || !prompt.trim()}>
            {busy ? "Working…" : "Ask"}
          </Button>
        </div>
      </form>
      <div className="flex-1 space-y-3 overflow-y-auto p-3">
        {turns.length === 0 && caps.data && (
          <div className="space-y-3">
            <div>
              <h3 className="mb-1 text-xs font-semibold text-graphite-700">It can help to</h3>
              <ul className="space-y-1">
                {caps.data.capabilities.map((c: Row) => (
                  <li key={c.id}>
                    <button type="button" onClick={() => ask(c.example)} className="w-full rounded border border-rule bg-white px-2 py-1.5 text-left text-xs hover:border-steel-600">
                      <span className="font-medium">{c.label}</span>
                      <span className="block text-graphite-500">“{c.example}”</span>
                    </button>
                  </li>
                ))}
              </ul>
            </div>
            <div>
              <h3 className="mb-1 text-xs font-semibold text-graphite-700">It will never</h3>
              <ul className="list-disc pl-4 text-xs text-graphite-700">
                {caps.data.prohibited.map((p: string) => (
                  <li key={p}>{p}</li>
                ))}
              </ul>
            </div>
          </div>
        )}
        {turns.map((t, i) => (
          <div key={turns.length - i} className="rounded border border-rule bg-white p-3 text-sm">
            <div className="mb-1 text-xs font-semibold text-graphite-500">“{t.prompt}”</div>
            {t.error && <ErrorNote error={t.error} />}
            {t.result && <AssistantResult r={t.result} />}
          </div>
        ))}
      </div>
    </aside>
  );
}

function AssistantResult({ r }: { r: Row }) {
  return (
    <div className="space-y-2">
      {r.intent === "refused" ? <Notice tone="warning">{r.answer}</Notice> : <p className="whitespace-pre-wrap text-graphite-900">{r.answer}</p>}
      {r.requires_human_action && r.intent !== "refused" && <Notice tone="info">Human review required — the assistant has not changed any record.</Notice>}
      {r.student && (
        <Link to={`/students/${r.student.student_id}`} className="text-xs text-steel-700 underline">
          Open profile of {r.student.name} ({r.student.child_id})
        </Link>
      )}
      {Array.isArray(r.records) && r.records.length > 0 && (
        <ul className="max-h-56 space-y-1 overflow-y-auto text-xs">
          {r.records.slice(0, 40).map((rec: Row, i: number) => (
            <li key={rec.student_id ?? i} className="border-b border-table-100 pb-1">
              {rec.student_id ? (
                <Link to={`/students/${rec.student_id}`} className="child-id text-steel-800 hover:underline">
                  {rec.child_id}
                </Link>
              ) : null}{" "}
              {rec.name}
              {rec.attendance_pct !== undefined && <span className="text-graphite-500"> · {rec.attendance_pct}%</span>}
              {Array.isArray(rec.missing) && <span className="block text-graphite-500">Missing: {rec.missing.join(", ")}</span>}
              {Array.isArray(rec.observations) && <span className="block text-graphite-500">{rec.observations.join("; ")}</span>}
              {rec.school && !rec.missing && <span className="block text-graphite-500">{[rec.school, rec.year_group].filter(Boolean).join(" · ")}</span>}
            </li>
          ))}
        </ul>
      )}
      {Array.isArray(r.pairs) && r.pairs.length > 0 && (
        <ul className="max-h-56 space-y-1 overflow-y-auto text-xs">
          {r.pairs.map((p: Row, i: number) => (
            <li key={i} className="border-b border-table-100 pb-1">
              <Link to={`/students/${p.a.student_id}`} className="child-id text-steel-800 hover:underline">
                {p.a.child_id}
              </Link>{" "}
              {p.a.name} ↔{" "}
              <Link to={`/students/${p.b.student_id}`} className="child-id text-steel-800 hover:underline">
                {p.b.child_id}
              </Link>{" "}
              {p.b.name} <span className="text-graphite-500">({Math.round(p.score * 100)}%)</span>
            </li>
          ))}
        </ul>
      )}
    </div>
  );
}
