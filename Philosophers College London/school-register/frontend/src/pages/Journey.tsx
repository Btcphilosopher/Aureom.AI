import { useState } from "react";
import { Link, useSearchParams } from "react-router-dom";
import { api, type Row } from "../api/client";
import { Card, ChildId, ErrorNote, Field, FilterBar, Input, Loading, PageHeader, StatusPill } from "../components/ui";
import { cls, fmtDate, fmtPct, humanise } from "../lib/format";
import { useDebounced, useLoad } from "../lib/hooks";

/**
 * The educational journey of one child: every school, academic year, year group and class,
 * built automatically from the record and never overwritten.
 */
export function Journey() {
  const [params, setParams] = useSearchParams();
  const sid = params.get("student") ?? "";
  const [q, setQ] = useState("");
  const dq = useDebounced(q);
  const results = useLoad<Row[]>(dq.trim().length >= 2 ? () => api.get<Row[]>("/students/search", { q: dq, limit: 12 }) : null, [dq]);
  const j = useLoad<Row>(sid ? () => api.get(`/students/${sid}/journey`) : null, [sid]);
  const s = useLoad<Row>(sid ? () => api.get(`/students/${sid}`) : null, [sid]);

  return (
    <div>
      <PageHeader title="Educational Journey" subtitle="A child's complete, chronological educational history across every school in the network, under one permanent Child ID." />
      <FilterBar>
        <Field label="Find a child">
          {(id) => <Input id={id} value={q} onChange={(e) => setQ(e.target.value)} placeholder="Child ID or name" className="w-80" />}
        </Field>
        {results.data && dq.length >= 2 && (
          <ul className="flex flex-wrap gap-1.5 pb-1">
            {results.data.map((r) => (
              <li key={r.student_id}>
                <button
                  type="button"
                  onClick={() => {
                    setParams({ student: r.student_id });
                    setQ("");
                  }}
                  className="rounded border border-rule bg-white px-2 py-1 text-xs hover:border-steel-600"
                >
                  <span className="child-id">{r.child_id}</span> {r.name}
                </button>
              </li>
            ))}
            {results.data.length === 0 && <li className="text-xs text-graphite-500">No matches in your scope.</li>}
          </ul>
        )}
      </FilterBar>

      {!sid && <p className="text-sm text-graphite-500">Search for a child to see their journey. Try <button type="button" className="underline" onClick={() => setQ("PCL-00000017")}>PCL-00000017</button>.</p>}
      <ErrorNote error={j.error || s.error} />
      {sid && (!j.data || !s.data) && !j.error && <Loading />}
      {j.data && s.data && (
        <div className="space-y-4">
          <div className="flex flex-wrap items-end justify-between gap-3 rounded-md border border-rule bg-table-50 px-4 py-3">
            <div>
              <ChildId id={j.data.child_id} large />
              <div className="text-lg font-semibold">
                {s.data.identity.preferred_name || s.data.identity.legal_first_name} {s.data.identity.legal_surname}
              </div>
              <div className="text-sm text-graphite-500">
                First registered {fmtDate(j.data.original_registration_date)} · {j.data.years_recorded} academic years · {(j.data.schools as Row[]).length} school(s)
              </div>
            </div>
            <Link to={`/students/${sid}`} className="text-sm text-steel-700 hover:underline">
              Open full profile →
            </Link>
          </div>

          <Card title="Schools attended">
            <ol className="flex flex-wrap items-center gap-2 text-sm">
              {(j.data.schools as Row[]).map((sc, i) => (
                <li key={sc.institution_id + sc.start_date} className="flex items-center gap-2">
                  {i > 0 && <span aria-hidden className="text-graphite-400">→</span>}
                  <span className="rounded border border-rule bg-white px-2 py-1">
                    <b>{sc.school}</b> <span className="text-graphite-500">{fmtDate(sc.start_date)} – {sc.end_date ? fmtDate(sc.end_date) : "present"}</span> <StatusPill value={sc.status} />
                  </span>
                </li>
              ))}
            </ol>
          </Card>

          <div className="grid grid-cols-1 gap-4 xl:grid-cols-3">
            <div className="xl:col-span-2">
              <ol className="relative ml-3 border-l-2 border-steel-100">
                {(j.data.timeline as Row[]).slice().reverse().map((t) => (
                  <li key={t.membership_id} className="mb-4 ml-5">
                    <span className={cls("absolute -left-[7px] mt-2 h-3 w-3 rounded-full border-2 border-white", t.status === "ACTIVE" ? "bg-steel-700" : "bg-graphite-400")} />
                    <div className="rounded-md border border-rule bg-white p-3">
                      <div className="flex flex-wrap items-baseline justify-between gap-2">
                        <div>
                          <span className="font-semibold">{t.academic_year}</span> · {t.year_group}
                          {t.class_name ? `, ${t.class_name}` : ""} <span className="text-graphite-500">at {t.school}</span>
                        </div>
                        <span className="text-xs text-graphite-500">
                          {fmtDate(t.start_date)} – {t.end_date ? fmtDate(t.end_date) : "present"}
                        </span>
                      </div>
                      <div className="mt-1 flex flex-wrap gap-x-4 text-xs text-graphite-700">
                        <span>{humanise(t.placement_reason)}</span>
                        {t.class_teacher && <span>Teacher: {t.class_teacher}</span>}
                        {!t.details_restricted && <span>Attendance {fmtPct(t.attendance_pct)}</span>}
                        {!t.details_restricted && <span>{t.assessment_count ?? 0} assessments</span>}
                        {(t.reports ?? []).map((r: Row) => (
                          <span key={r.id}>Report: {r.title}</span>
                        ))}
                        {(t.examinations ?? []).length > 0 && <span>{t.examinations.length} exam results</span>}
                        {t.details_restricted && <span className="text-graphite-500">Detail held by another school (summary only)</span>}
                      </div>
                    </div>
                  </li>
                ))}
              </ol>
            </div>
            <Card title="Key events">
              <ul className="space-y-2 text-sm">
                {(j.data.events as Row[]).slice().reverse().map((e, i) => (
                  <li key={i} className="border-b border-table-100 pb-1.5">
                    <div className="text-xs text-graphite-500">{fmtDate(e.date)} · {humanise(e.type)}</div>
                    {e.description}
                  </li>
                ))}
              </ul>
            </Card>
          </div>
        </div>
      )}
    </div>
  );
}
