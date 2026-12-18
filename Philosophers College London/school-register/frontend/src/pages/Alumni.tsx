import { useState } from "react";
import { useSearchParams } from "react-router-dom";
import { api, type Row } from "../api/client";
import { DataTable, Pager } from "../components/DataTable";
import { InstitutionSelect } from "../components/InstitutionSelect";
import { ChildId, DemoTag, ErrorNote, Field, FilterBar, Input, Notice, PageHeader, Select, StatusPill, Tabs, visibleTab } from "../components/ui";
import { useAuth } from "../lib/auth";
import { fmtDate, humanise } from "../lib/format";
import { useDebounced, useLoad } from "../lib/hooks";

type Tab = "alumni" | "leaving" | "recent";

export function Alumni() {
  const { institutionId, can } = useAuth();
  const [params, setParams] = useSearchParams();
  const tabs: { id: Tab; label: string; hidden?: boolean }[] = [
    { id: "alumni", label: "Alumni register" },
    { id: "leaving", label: "Leaving", hidden: !can("register.read") },
    { id: "recent", label: "Historical register", hidden: !can("register.read") },
  ];
  const tab = visibleTab(params.get("tab"), tabs);
  const [inst, setInst] = useState(institutionId);
  const [q, setQ] = useState("");
  const [yearLeft, setYearLeft] = useState("");
  const [page, setPage] = useState(1);
  const dq = useDebounced(q);
  const thisYear = new Date().getFullYear();

  const alumni = useLoad<Row>(tab === "alumni" ? () => api.get("/alumni", { q: dq || undefined, institution_id: inst || undefined, leaving_year: yearLeft || undefined, page, page_size: 50 }) : null, [tab, dq, inst, yearLeft, page]);
  const leaving = useLoad<Row>(tab !== "alumni" ? () => api.get("/register", { view: tab === "leaving" ? "leaving" : "historical", institution_id: inst || undefined, q: dq || undefined, page, page_size: 50, sort: "registration_date", direction: "desc" }) : null, [tab, dq, inst, page]);

  return (
    <div>
      <PageHeader title="Leaving & Alumni" subtitle="Pupils due to leave, recent leavers, and the permanent alumni register. Former pupils keep their Child ID and complete record." />
      <Tabs
        value={tab}
        onChange={(t) => { setParams({ tab: t }); setPage(1); }}
        tabs={tabs}
      />
      <FilterBar>
        <InstitutionSelect value={inst} onChange={(v) => { setInst(v); setPage(1); }} allowAll />
        <Field label="Search">{(id) => <Input id={id} value={q} onChange={(e) => { setQ(e.target.value); setPage(1); }} placeholder="Child ID or name" />}</Field>
        {tab === "alumni" && (
          <Field label="Year left">
            {(id) => <Select id={id} value={yearLeft} onChange={(e) => { setYearLeft(e.target.value); setPage(1); }} placeholder="Any" options={Array.from({ length: 10 }, (_, i) => String(thisYear - i)).map((y) => ({ value: y, label: y }))} />}
          </Field>
        )}
      </FilterBar>
      {tab === "leaving" && <Notice>Pupils in a final year group, proposed to leave in an open progression run, or who left in the last twelve months. Record leaving from the pupil's profile.</Notice>}
      {tab === "alumni" ? (
        <>
          <ErrorNote error={alumni.error} />
          <DataTable
            rows={alumni.data?.items}
            loading={alumni.loading}
            rowKey={(r) => r.alumni_id}
            columns={[
              { key: "child_id", header: "Child ID", render: (r) => <ChildId id={r.child_id} studentId={r.student_id} /> },
              { key: "name", header: "Name", render: (r) => <span>{r.name} {r.is_demo && <DemoTag />}</span> },
              { key: "school", header: "School" },
              { key: "cohort", header: "Cohort" },
              { key: "final_year_group", header: "Final year group" },
              { key: "leaving_date", header: "Left", render: (r) => fmtDate(r.leaving_date) },
              { key: "leaving_reason", header: "Reason", render: (r) => humanise(r.leaving_reason) },
              { key: "destination", header: "Destination", render: (r) => r.destination ?? "—" },
              { key: "contact_consent", header: "Contact consent", render: (r) => (r.contact_consent ? "Yes" : "No") },
            ]}
          />
          {alumni.data && <Pager page={page} pageSize={50} total={alumni.data.total} onPage={setPage} />}
        </>
      ) : (
        <>
          <ErrorNote error={leaving.error} />
          <DataTable
            rows={leaving.data?.items}
            loading={leaving.loading}
            rowKey={(r) => r.enrolment_id}
            columns={[
              { key: "child_id", header: "Child ID", render: (r) => <ChildId id={r.child_id} studentId={r.student_id} /> },
              { key: "name", header: "Name" },
              { key: "school", header: "School" },
              { key: "year_group", header: "Year group", render: (r) => r.year_group ?? "—" },
              { key: "registration_date", header: "Joined", render: (r) => fmtDate(r.registration_date) },
              { key: "leaving_date", header: "Left", render: (r) => fmtDate(r.leaving_date) },
              { key: "enrolment_status", header: "Enrolment", render: (r) => <StatusPill value={r.enrolment_status} /> },
            ]}
          />
          {leaving.data && <Pager page={page} pageSize={50} total={leaving.data.total} onPage={setPage} />}
        </>
      )}
    </div>
  );
}
