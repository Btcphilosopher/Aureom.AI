import { useEffect, useState, type FormEvent } from "react";
import { useNavigate, useSearchParams } from "react-router-dom";
import { api, type Row } from "../api/client";
import { DataTable } from "../components/DataTable";
import { Button, ChildId, DemoTag, ErrorNote, Field, FilterBar, Input, Notice, PageHeader, StatusPill } from "../components/ui";
import { fmtDate } from "../lib/format";
import { useLoad } from "../lib/hooks";

/**
 * Central search: Child ID (current or retired), full name, previous name, date of birth,
 * admission number, school, year group or class. Results are limited to the user's scope.
 */
export function Search() {
  const [params, setParams] = useSearchParams();
  const q = params.get("q") ?? "";
  const activeOnly = params.get("active") === "1";
  const [text, setText] = useState(q);
  const nav = useNavigate();
  useEffect(() => setText(q), [q]);

  const res = useLoad<Row[]>(q.trim().length >= 2 ? () => api.get<Row[]>("/students/search", { q, include_former: !activeOnly }) : null, [q, activeOnly]);

  const submit = (e: FormEvent) => {
    e.preventDefault();
    setParams({ q: text.trim(), ...(activeOnly ? { active: "1" } : {}) });
  };

  const retired = res.data?.find((r) => r.matched_retired_id);

  return (
    <div>
      <PageHeader title="Child ID Search" subtitle="Find a child by permanent Child ID, name, previous name, date of birth, admission number, school, year group or class." />
      <form onSubmit={submit}>
        <FilterBar>
          <Field label="Search term">
            {(id) => <Input id={id} autoFocus value={text} onChange={(e) => setText(e.target.value)} placeholder="e.g. PCL-00000017, Lindqvist, 2015-03-14, NGP-00017, Year 7" className="w-[28rem]" />}
          </Field>
          <label className="flex items-center gap-2 pb-1.5 text-sm text-graphite-700">
            <input
              type="checkbox"
              className="h-4 w-4 accent-steel-700"
              checked={activeOnly}
              onChange={(e) => setParams({ q, ...(e.target.checked ? { active: "1" } : {}) })}
            />
            Pupils currently on roll only
          </label>
          <Button type="submit" variant="primary">
            Search
          </Button>
        </FilterBar>
      </form>
      {retired && (
        <Notice tone="info">
          <span className="child-id">{retired.matched_retired_id}</span> is a retired identifier that was merged into <span className="child-id">{retired.child_id}</span>. The permanent record is shown below.
        </Notice>
      )}
      <ErrorNote error={res.error} />
      {q.trim().length >= 2 ? (
        <DataTable
          rows={res.data}
          loading={res.loading}
          rowKey={(r) => r.student_id}
          onRowClick={(r) => nav(`/students/${r.student_id}`)}
          empty="No children found within your access scope."
          columns={[
            { key: "child_id", header: "Child ID", render: (r) => <ChildId id={r.child_id} /> },
            { key: "name", header: "Name", render: (r) => <span>{r.name}{r.legal_name !== r.name && <span className="block text-xs text-graphite-500">Legal: {r.legal_name}</span>} {r.is_demo && <DemoTag />}</span> },
            { key: "date_of_birth", header: "Date of birth", render: (r) => `${fmtDate(r.date_of_birth)} (${r.age})` },
            { key: "school", header: "School", render: (r) => r.school ?? "—" },
            { key: "year_group", header: "Year group", render: (r) => r.year_group ?? "—" },
            { key: "class_name", header: "Class", render: (r) => r.class_name ?? "—" },
            { key: "admission_number", header: "Admission no.", render: (r) => <span className="child-id text-xs">{r.admission_number ?? "—"}</span> },
            { key: "status", header: "Status", render: (r) => <StatusPill value={r.status} /> },
          ]}
        />
      ) : (
        <p className="text-sm text-graphite-500">Enter at least two characters. An exact Child ID in the header search box opens the profile directly.</p>
      )}
    </div>
  );
}
