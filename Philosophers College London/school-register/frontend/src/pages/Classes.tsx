import { useState } from "react";
import { api, type Row } from "../api/client";
import { DataTable } from "../components/DataTable";
import { InstitutionSelect, useWorkingInstitution } from "../components/InstitutionSelect";
import { Button, Card, ChildId, ErrorNote, Field, FilterBar, Modal, PageHeader, Select, SelectField, StatusPill, TextField } from "../components/ui";
import { useAuth } from "../lib/auth";
import { fmtDate, humanise } from "../lib/format";
import { useAction, useLoad } from "../lib/hooks";
import { currentYear, opt, useClasses, useTeachers, useYearGroups, useYears } from "../lib/refdata";

export function Classes() {
  const { can } = useAuth();
  const [inst, setInst] = useWorkingInstitution();
  const years = useYears(inst);
  const [yearId, setYearId] = useState("");
  const year = yearId || currentYear(years.data)?.id || "";
  const ygs = useYearGroups(inst);
  const classes = useClasses(year);
  const teachers = useTeachers(inst);
  const [classId, setClassId] = useState<string | null>(null);
  const [newClass, setNewClass] = useState(false);
  const [newYg, setNewYg] = useState(false);
  const manage = can("academic_year.manage");
  const sel = classes.data?.find((c) => c.id === classId);

  return (
    <div>
      <PageHeader
        title="Year Groups & Classes"
        subtitle="Year groups, classes, capacity and teacher assignments for each academic year."
        actions={manage && (<><Button onClick={() => setNewYg(true)}>New year group…</Button><Button variant="primary" onClick={() => setNewClass(true)} disabled={!year}>New class…</Button></>)}
      />
      <FilterBar>
        <InstitutionSelect value={inst} onChange={(v) => { setInst(v); setYearId(""); setClassId(null); }} />
        <Field label="Academic year">{(id) => <Select id={id} value={year} onChange={(e) => { setYearId(e.target.value); setClassId(null); }} options={opt(years.data, (y) => `${y.label}${y.status === "CURRENT" ? " (current)" : ""}`)} />}</Field>
      </FilterBar>
      <div className="grid grid-cols-1 gap-4 xl:grid-cols-3">
        <Card title="Year groups" padded={false}>
          <DataTable
            dense
            rows={ygs.data}
            loading={ygs.loading}
            rowKey={(r) => r.id}
            columns={[
              { key: "ordinal", header: "#", align: "right" },
              { key: "code", header: "Code" },
              { key: "name", header: "Name" },
              { key: "phase", header: "Phase", render: (r) => humanise(r.phase) },
              { key: "pupils", header: "Pupils", align: "right", sortable: false, render: (r) => (classes.data ?? []).filter((c) => c.year_group_id === r.id).reduce((n, c) => n + (c.occupancy ?? 0), 0) },
              { key: "is_final", header: "Final", render: (r) => (r.is_final ? "Yes" : "") },
            ]}
          />
        </Card>
        <div className="xl:col-span-2">
          <Card title="Classes" padded={false}>
            <ErrorNote error={classes.error} />
            <DataTable
              rows={classes.data}
              loading={classes.loading}
              rowKey={(r) => r.id}
              onRowClick={(r) => setClassId(r.id)}
              columns={[
                { key: "year_group", header: "Year group", sortValue: (r) => r.year_group_ordinal },
                { key: "name", header: "Class" },
                { key: "room", header: "Room", render: (r) => r.room ?? "—" },
                { key: "teachers", header: "Teachers", sortable: false, render: (r) => (r.teachers as Row[]).map((t) => `${t.name}${t.role !== "CLASS_TEACHER" ? ` (${humanise(t.role)})` : ""}`).join(", ") || "—" },
                {
                  key: "occupancy",
                  header: "Occupancy",
                  align: "right",
                  render: (r) => (
                    <span className={r.occupancy > r.capacity ? "font-semibold text-alert-700" : r.occupancy >= r.capacity ? "text-amber-700" : ""}>
                      {r.occupancy} / {r.capacity}
                      {r.occupancy > r.capacity && " ▲"}
                    </span>
                  ),
                },
              ]}
            />
          </Card>
        </div>
      </div>
      {sel && <ClassDialog cls={sel} teachers={teachers.data ?? []} manage={manage} onClose={() => setClassId(null)} onChanged={classes.reload} />}
      <NewClassDialog open={newClass} onClose={() => setNewClass(false)} year={year} ygs={ygs.data ?? []} onDone={classes.reload} />
      <NewYearGroupDialog open={newYg} onClose={() => setNewYg(false)} inst={inst} next={(ygs.data?.length ?? 0) + 1} onDone={ygs.reload} />
    </div>
  );
}

function ClassDialog({ cls, teachers, manage, onClose, onChanged }: { cls: Row; teachers: Row[]; manage: boolean; onClose: () => void; onChanged: () => void }) {
  const members = useLoad<Row[]>(() => api.get<Row[]>(`/classes/${cls.id}/members`), [cls.id]);
  const [edit, setEdit] = useState({ name: cls.name, capacity: String(cls.capacity), room: cls.room ?? "" });
  const [teacher, setTeacher] = useState("");
  const [role, setRole] = useState("CLASS_TEACHER");
  const [history, setHistory] = useState(false);
  const act = useAction();
  const run = (fn: () => Promise<unknown>) => act.run(async () => { await fn(); onChanged(); });
  const rows = (members.data ?? []).filter((m) => history || m.status === "ACTIVE");
  return (
    <Modal open onClose={onClose} wide title={`${cls.year_group} · ${cls.name}`}>
      <div className="space-y-4">
        {manage && (
          <div className="grid grid-cols-4 items-end gap-2">
            <TextField label="Name" value={edit.name} onChange={(v) => setEdit({ ...edit, name: v })} />
            <TextField label="Capacity" type="number" value={edit.capacity} onChange={(v) => setEdit({ ...edit, capacity: v })} />
            <TextField label="Room" value={edit.room} onChange={(v) => setEdit({ ...edit, room: v })} />
            <Button disabled={act.busy} onClick={() => run(() => api.patch(`/classes/${cls.id}`, { name: edit.name, capacity: Number(edit.capacity), room: edit.room || null }))}>Save class</Button>
          </div>
        )}
        <Card title="Teachers">
          <ul className="space-y-1 text-sm">
            {(cls.teachers as Row[]).map((t) => (
              <li key={t.id} className="flex items-center justify-between">
                <span>{t.name} <span className="text-graphite-500">· {humanise(t.role)}</span></span>
                {manage && <Button variant="ghost" disabled={act.busy} onClick={() => run(() => api.del(`/teacher-assignments/${t.id}`))}>Remove</Button>}
              </li>
            ))}
            {(cls.teachers as Row[]).length === 0 && <li className="text-graphite-500">No teacher assigned.</li>}
          </ul>
          {manage && (
            <div className="mt-3 grid grid-cols-3 items-end gap-2">
              <SelectField label="Teacher" value={teacher} onChange={setTeacher} placeholder="Choose…" options={opt(teachers)} />
              <SelectField label="Role" value={role} onChange={setRole} options={["CLASS_TEACHER", "CO_TEACHER", "TEACHING_ASSISTANT", "SUBJECT_TEACHER"].map((r) => ({ value: r, label: humanise(r) }))} />
              <Button disabled={act.busy || !teacher} onClick={() => run(() => api.post(`/classes/${cls.id}/teachers`, { user_id: teacher, role }))}>Assign</Button>
            </div>
          )}
        </Card>
        <ErrorNote error={act.error} />
        <div>
          <div className="mb-2 flex items-center justify-between">
            <h3 className="text-sm font-semibold">Pupils ({(members.data ?? []).filter((m) => m.status === "ACTIVE").length} active)</h3>
            <label className="flex items-center gap-2 text-xs text-graphite-700">
              <input type="checkbox" className="accent-steel-700" checked={history} onChange={(e) => setHistory(e.target.checked)} /> Include pupils who moved out of this class
            </label>
          </div>
          <DataTable
            dense
            rows={rows}
            loading={members.loading}
            rowKey={(r) => r.student_id + r.start_date}
            columns={[
              { key: "child_id", header: "Child ID", render: (r) => <ChildId id={r.child_id} studentId={r.student_id} /> },
              { key: "name", header: "Name" },
              { key: "start_date", header: "From", render: (r) => fmtDate(r.start_date) },
              { key: "end_date", header: "To", render: (r) => fmtDate(r.end_date) },
              { key: "placement_reason", header: "Reason", render: (r) => humanise(r.placement_reason) },
              { key: "status", header: "Status", render: (r) => <StatusPill value={r.status} /> },
            ]}
          />
        </div>
      </div>
    </Modal>
  );
}

function NewClassDialog({ open, onClose, year, ygs, onDone }: { open: boolean; onClose: () => void; year: string; ygs: Row[]; onDone: () => void }) {
  const [f, setF] = useState({ year_group_id: "", name: "", capacity: "30", room: "" });
  const act = useAction();
  const save = () =>
    act.run(async () => {
      await api.post("/classes", { academic_year_id: year, year_group_id: f.year_group_id, name: f.name, capacity: Number(f.capacity), room: f.room || null });
      onDone();
      onClose();
    });
  return (
    <Modal open={open} onClose={onClose} title="New class" footer={<><Button onClick={onClose}>Cancel</Button><Button variant="primary" disabled={act.busy || !f.year_group_id || !f.name} onClick={save}>Create</Button></>}>
      <div className="grid grid-cols-2 gap-3">
        <SelectField label="Year group" value={f.year_group_id} onChange={(v) => setF({ ...f, year_group_id: v })} placeholder="Choose…" options={opt(ygs)} required />
        <TextField label="Name" value={f.name} onChange={(v) => setF({ ...f, name: v })} required />
        <TextField label="Capacity" type="number" value={f.capacity} onChange={(v) => setF({ ...f, capacity: v })} />
        <TextField label="Room" value={f.room} onChange={(v) => setF({ ...f, room: v })} />
      </div>
      <ErrorNote error={act.error} />
    </Modal>
  );
}

function NewYearGroupDialog({ open, onClose, inst, next, onDone }: { open: boolean; onClose: () => void; inst: string; next: number; onDone: () => void }) {
  const [f, setF] = useState({ code: "", name: "", ordinal: "", phase: "PRIMARY" });
  const act = useAction();
  const save = () =>
    act.run(async () => {
      await api.post("/year-groups", { institution_id: inst, code: f.code, name: f.name, ordinal: Number(f.ordinal || next), phase: f.phase });
      onDone();
      onClose();
    });
  return (
    <Modal open={open} onClose={onClose} title="New year group" footer={<><Button onClick={onClose}>Cancel</Button><Button variant="primary" disabled={act.busy || !f.code || !f.name} onClick={save}>Create</Button></>}>
      <div className="grid grid-cols-2 gap-3">
        <TextField label="Code" value={f.code} onChange={(v) => setF({ ...f, code: v })} required placeholder="e.g. Y7" />
        <TextField label="Name" value={f.name} onChange={(v) => setF({ ...f, name: v })} required placeholder="e.g. Year 7" />
        <TextField label="Order" type="number" value={f.ordinal || String(next)} onChange={(v) => setF({ ...f, ordinal: v })} />
        <SelectField label="Phase" value={f.phase} onChange={(v) => setF({ ...f, phase: v })} options={["EARLY_YEARS", "PRIMARY", "SECONDARY", "SIXTH_FORM", "FURTHER_EDUCATION"].map((p) => ({ value: p, label: humanise(p) }))} />
      </div>
      <ErrorNote error={act.error} />
    </Modal>
  );
}
