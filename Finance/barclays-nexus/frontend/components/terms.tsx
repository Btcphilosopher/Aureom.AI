"use client";

import { Button, Input } from "@/components/ui";
import { label } from "@/lib/format";

/** One editable term. Non-string values (numbers, lists, objects) round-trip as JSON so nothing is silently coerced. */
export interface TermRow {
  key: string;
  value: string;
  json: boolean;
}

export function termsToRows(terms: Record<string, unknown>): TermRow[] {
  return Object.entries(terms).map(([key, v]) =>
    typeof v === "string" ? { key, value: v, json: false } : { key, value: JSON.stringify(v), json: true },
  );
}

/** Returns the terms object, or an error message naming the first bad row. */
export function rowsToTerms(rows: TermRow[]): { terms: Record<string, unknown> } | { error: string } {
  const terms: Record<string, unknown> = {};
  for (const r of rows) {
    const key = r.key.trim();
    if (!key && !r.value.trim()) continue;
    if (!key) return { error: "Every term needs a name." };
    if (key in terms) return { error: `Duplicate term "${key}".` };
    if (r.json) {
      try {
        terms[key] = JSON.parse(r.value);
      } catch {
        return { error: `Term "${key}" must be valid JSON.` };
      }
    } else {
      terms[key] = r.value;
    }
  }
  return { terms };
}

export function TermsEditor({ rows, onChange }: { rows: TermRow[]; onChange: (rows: TermRow[]) => void }) {
  const set = (i: number, patch: Partial<TermRow>) => onChange(rows.map((r, j) => (j === i ? { ...r, ...patch } : r)));
  return (
    <div className="space-y-1.5">
      {rows.length === 0 && <div className="text-[12px] text-steel-2">No terms yet.</div>}
      {rows.map((r, i) => (
        <div key={i} className="grid grid-cols-[180px_1fr_auto] gap-1.5">
          <Input aria-label="Term name" placeholder="name, e.g. strike" value={r.key} onChange={(e) => set(i, { key: e.target.value })} className="font-mono text-[12px]" />
          <Input
            aria-label={`Value of ${r.key || "term"}`}
            placeholder={r.json ? "JSON value" : "value"}
            value={r.value}
            onChange={(e) => set(i, { value: e.target.value })}
            className={r.json ? "font-mono text-[12px]" : undefined}
            title={r.json ? "Structured value, edited as JSON" : undefined}
          />
          <Button type="button" size="md" variant="ghost" aria-label={`Remove ${r.key || "term"}`} onClick={() => onChange(rows.filter((_, j) => j !== i))}>
            ✕
          </Button>
        </div>
      ))}
      <Button type="button" size="sm" variant="ghost" onClick={() => onChange([...rows, { key: "", value: "", json: false }])}>
        + Add term
      </Button>
    </div>
  );
}

export function TermsView({ terms }: { terms: Record<string, unknown> }) {
  const entries = Object.entries(terms);
  if (entries.length === 0) return <div className="text-[12px] text-steel-2">No structured terms recorded.</div>;
  return (
    <dl className="grid grid-cols-[170px_1fr] gap-x-4 gap-y-1.5">
      {entries.map(([k, v]) => (
        <div key={k} className="contents">
          <dt className="truncate text-[12px] text-steel" title={k}>
            {label(k)}
          </dt>
          <dd className="min-w-0 break-words text-fog">{typeof v === "string" ? v : <code className="font-mono text-[12px]">{JSON.stringify(v)}</code>}</dd>
        </div>
      ))}
    </dl>
  );
}
