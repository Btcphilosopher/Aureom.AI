import { useEffect, useState } from "react";
import { api, type Row } from "../../api/client";
import { Button, Checkbox, ErrorNote, Field, Input, Modal, Notice, Select, SelectField, TextField, Textarea } from "../../components/ui";
import { today } from "../../lib/format";
import { useAction, useLoad } from "../../lib/hooks";
import { ASSESSMENT_TYPES, CONSENT_TYPES, DOCUMENT_CATEGORIES, LEAVING_REASONS, SUPPORT_CATEGORIES, currentYear, enumOpts, opt, useClasses, useYearGroups, useYears } from "../../lib/refdata";
import type { ProfileCtx } from "./Profile";

interface DlgProps {
  open: boolean;
  onClose: () => void;
  ctx: ProfileCtx;
  onDone?: () => void;
}

function Footer({ onClose, onSave, busy, label = "Save", disabled }: { onClose: () => void; onSave: () => void; busy: boolean; label?: string; disabled?: boolean }) {
  return (
    <>
      <Button onClick={onClose}>Cancel</Button>
      <Button variant="primary" onClick={onSave} disabled={busy || disabled}>
        {busy ? "Saving…" : label}
      </Button>
    </>
  );
}

const instOf = (ctx: ProfileCtx): string => ctx.student.registration.current_institution_id ?? "";

/* ------------------------------------------------------------------ identity */

const IDENTITY_FIELDS: [string, string, string?][] = [
  ["legal_first_name", "Legal first name"],
  ["middle_names", "Middle names"],
  ["legal_surname", "Legal surname"],
  ["preferred_name", "Preferred name"],
  ["date_of_birth", "Date of birth", "date"],
  ["preferred_language", "Preferred language"],
  ["address_line1", "Address line 1"],
  ["address_line2", "Address line 2"],
  ["town", "Town"],
  ["postcode", "Postcode"],
  ["country", "Country"],
];

export function IdentityEditDialog({ open, onClose, ctx }: DlgProps) {
  const id = ctx.student.identity;
  const [vals, setVals] = useState<Record<string, string>>({});
  const [reason, setReason] = useState("");
  const [type, setType] = useState("UPDATE");
  const [evidence, setEvidence] = useState("");
  const act = useAction();
  useEffect(() => {
    if (open) {
      setVals(Object.fromEntries(IDENTITY_FIELDS.map(([k]) => [k, id[k] ?? ""])));
      setReason("");
      setEvidence("");
      setType("UPDATE");
    }
  }, [open, id]);
  const changes = Object.fromEntries(IDENTITY_FIELDS.filter(([k]) => (vals[k] ?? "") !== (id[k] ?? "")).map(([k]) => [k, vals[k] === "" ? null : vals[k]]));
  const save = () =>
    act.run(async () => {
      await api.patch(`/students/${ctx.sid}/identity`, { changes, reason, change_type: type, evidence: evidence || null });
      ctx.reload();
      onClose();
    });
  return (
    <Modal open={open} onClose={onClose} title="Update identity" wide footer={<Footer onClose={onClose} onSave={save} busy={act.busy} disabled={!Object.keys(changes).length || reason.trim().length < 5} label="Record change" />}>
      <Notice>
        The Child ID <span className="child-id">{ctx.student.child_id}</span> cannot be changed. Every change below is kept in the identity history with its previous value, reason and evidence.
      </Notice>
      <div className="grid grid-cols-2 gap-3">
        {IDENTITY_FIELDS.map(([k, label, t]) => (
          <TextField key={k} label={label} type={t ?? "text"} value={vals[k] ?? ""} onChange={(v) => setVals((s) => ({ ...s, [k]: v }))} />
        ))}
        <SelectField label="Type of change" value={type} onChange={setType} options={[{ value: "UPDATE", label: "Update" }, { value: "CORRECTION", label: "Correction of an error" }, { value: "NAME_CHANGE", label: "Legal name change" }]} />
        <TextField label="Evidence seen" value={evidence} onChange={setEvidence} placeholder="e.g. Deed poll sighted by registrar" />
      </div>
      <div className="mt-3">
        <Field label="Reason *">{(fid) => <Textarea id={fid} value={reason} onChange={(e) => setReason(e.target.value)} />}</Field>
      </div>
      <ErrorNote error={act.error} />
    </Modal>
  );
}

/* ------------------------------------------------------------------ placement */

export function PlacementDialog({ open, onClose, ctx }: DlgProps) {
  const reg = ctx.student.registration;
  const inst = instOf(ctx);
  const ygs = useYearGroups(open ? inst : "");
  const years = useYears(open ? inst : "");
  const cur = currentYear(years.data);
  const classes = useClasses(cur?.id ?? "");
  const [yg, setYg] = useState("");
  const [cl, setCl] = useState("");
  const [date, setDate] = useState(today());
  const [reason, setReason] = useState("");
  const act = useAction();
  useEffect(() => {
    if (open) {
      setYg(reg.current_year_group_id ?? "");
      setCl(reg.current_class_id ?? "");
      setReason("");
      setDate(today());
    }
  }, [open, reg]);
  const save = () =>
    act.run(async () => {
      await api.post(`/students/${ctx.sid}/placement`, { year_group_id: yg, class_id: cl || null, effective_date: date, reason });
      ctx.reload();
      onClose();
    });
  return (
    <Modal open={open} onClose={onClose} title="Change class or year group" footer={<Footer onClose={onClose} onSave={save} busy={act.busy} disabled={!yg || reason.trim().length < 3} />}>
      <p className="mb-3 text-sm text-graphite-700">The current placement is ended the day before the effective date and kept in the history. Enrolment and Child ID are unchanged.</p>
      <div className="grid grid-cols-2 gap-3">
        <SelectField label="Year group" value={yg} onChange={(v) => { setYg(v); setCl(""); }} options={opt(ygs.data)} required />
        <SelectField label="Class" value={cl} onChange={setCl} placeholder="No class" options={opt((classes.data ?? []).filter((c) => c.year_group_id === yg), (c) => `${c.name} (${c.occupancy}/${c.capacity})`)} />
        <TextField label="Effective date" type="date" value={date} onChange={setDate} required />
        <TextField label="Reason" value={reason} onChange={setReason} required placeholder="e.g. Class rebalancing" />
      </div>
      <ErrorNote error={act.error} />
    </Modal>
  );
}

/* ------------------------------------------------------------------ leaving */

export function LeavingDialog({ open, onClose, ctx }: DlgProps) {
  const [f, setF] = useState({ leaving_date: today(), leaving_reason: "COMPLETED_PRIMARY", destination_name: "", destination_country: "", note: "" });
  const [consent, setConsent] = useState(false);
  const act = useAction();
  const save = () =>
    act.run(async () => {
      await api.post(`/students/${ctx.sid}/leave`, { ...f, destination_name: f.destination_name || null, destination_country: f.destination_country || null, note: f.note || null, alumni_contact_consent: consent });
      ctx.reload();
      onClose();
    });
  return (
    <Modal open={open} onClose={onClose} title="Record leaving" footer={<Footer onClose={onClose} onSave={save} busy={act.busy} label="Record leaving" />}>
      <Notice tone="warning">The enrolment will be closed. The child's record, Child ID and full history are retained permanently and the child moves to the historical / alumni register.</Notice>
      <div className="grid grid-cols-2 gap-3">
        <TextField label="Leaving date" type="date" value={f.leaving_date} onChange={(v) => setF({ ...f, leaving_date: v })} required />
        <SelectField label="Reason" value={f.leaving_reason} onChange={(v) => setF({ ...f, leaving_reason: v })} options={enumOpts(LEAVING_REASONS)} />
        <TextField label="Destination" value={f.destination_name} onChange={(v) => setF({ ...f, destination_name: v })} placeholder="School, college or employer" />
        <TextField label="Destination country" value={f.destination_country} onChange={(v) => setF({ ...f, destination_country: v })} />
      </div>
      <div className="mt-3 space-y-2">
        <Field label="Note">{(id) => <Textarea id={id} value={f.note} onChange={(e) => setF({ ...f, note: e.target.value })} />}</Field>
        <Checkbox label="Former pupil / family consents to alumni contact" checked={consent} onChange={setConsent} />
      </div>
      <ErrorNote error={act.error} />
    </Modal>
  );
}

/* ------------------------------------------------------------------ academic */

export function AssessmentDialog({ open, onClose, ctx, onDone }: DlgProps) {
  const inst = instOf(ctx);
  const subjects = useLoad<Row[]>(open && inst ? () => api.get<Row[]>("/subjects", { institution_id: inst }) : null, [open, inst]);
  const [f, setF] = useState({ subject_id: "", assessment_type: "SUMMATIVE", title: "", assessed_on: today(), score: "", max_score: "", grade: "", attainment: "", comment: "" });
  const act = useAction();
  const save = () =>
    act.run(async () => {
      await api.post(`/students/${ctx.sid}/assessments`, {
        institution_id: inst,
        subject_id: f.subject_id,
        assessment_type: f.assessment_type,
        title: f.title,
        assessed_on: f.assessed_on,
        score: f.score === "" ? null : Number(f.score),
        max_score: f.max_score === "" ? null : Number(f.max_score),
        grade: f.grade || null,
        attainment: f.attainment || null,
        comment: f.comment || null,
      });
      onDone?.();
      onClose();
    });
  return (
    <Modal open={open} onClose={onClose} title="Add assessment" footer={<Footer onClose={onClose} onSave={save} busy={act.busy} disabled={!f.subject_id || !f.title} />}>
      <div className="grid grid-cols-2 gap-3">
        <SelectField label="Subject" value={f.subject_id} onChange={(v) => setF({ ...f, subject_id: v })} placeholder="Choose…" options={opt(subjects.data)} required />
        <SelectField label="Type" value={f.assessment_type} onChange={(v) => setF({ ...f, assessment_type: v })} options={enumOpts(ASSESSMENT_TYPES)} />
        <TextField label="Title" value={f.title} onChange={(v) => setF({ ...f, title: v })} required />
        <TextField label="Date" type="date" value={f.assessed_on} onChange={(v) => setF({ ...f, assessed_on: v })} required />
        <TextField label="Score" type="number" value={f.score} onChange={(v) => setF({ ...f, score: v })} />
        <TextField label="Maximum score" type="number" value={f.max_score} onChange={(v) => setF({ ...f, max_score: v })} />
        <TextField label="Grade" value={f.grade} onChange={(v) => setF({ ...f, grade: v })} />
        <TextField label="Attainment" value={f.attainment} onChange={(v) => setF({ ...f, attainment: v })} placeholder="e.g. Expected standard" />
      </div>
      <div className="mt-3">
        <Field label="Comment">{(id) => <Textarea id={id} value={f.comment} onChange={(e) => setF({ ...f, comment: e.target.value })} />}</Field>
      </div>
      <ErrorNote error={act.error} />
    </Modal>
  );
}

export function AchievementDialog({ open, onClose, ctx, onDone }: DlgProps) {
  const [f, setF] = useState({ category: "AWARD", title: "", issuer: "", awarded_on: today(), description: "" });
  const act = useAction();
  const save = () =>
    act.run(async () => {
      await api.post(`/students/${ctx.sid}/achievements`, { institution_id: instOf(ctx), ...f, issuer: f.issuer || null, description: f.description || null });
      onDone?.();
      onClose();
    });
  return (
    <Modal open={open} onClose={onClose} title="Add achievement" footer={<Footer onClose={onClose} onSave={save} busy={act.busy} disabled={!f.title} />}>
      <div className="grid grid-cols-2 gap-3">
        <SelectField label="Category" value={f.category} onChange={(v) => setF({ ...f, category: v })} options={enumOpts(["AWARD", "CERTIFICATE", "QUALIFICATION", "ACHIEVEMENT", "COMPETITION"])} />
        <TextField label="Date" type="date" value={f.awarded_on} onChange={(v) => setF({ ...f, awarded_on: v })} />
        <TextField label="Title" value={f.title} onChange={(v) => setF({ ...f, title: v })} required />
        <TextField label="Issuer" value={f.issuer} onChange={(v) => setF({ ...f, issuer: v })} />
      </div>
      <div className="mt-3">
        <Field label="Description">{(id) => <Textarea id={id} value={f.description} onChange={(e) => setF({ ...f, description: e.target.value })} />}</Field>
      </div>
      <ErrorNote error={act.error} />
    </Modal>
  );
}

export function ReportDialog({ open, onClose, ctx, onDone }: DlgProps) {
  const inst = instOf(ctx);
  const years = useYears(open ? inst : "");
  const cur = currentYear(years.data);
  const [f, setF] = useState({ report_type: "TERM", title: "", class_teacher_comment: "", term_id: "" });
  const act = useAction();
  const save = () =>
    act.run(async () => {
      await api.post(`/students/${ctx.sid}/reports`, {
        institution_id: inst,
        academic_year_id: cur?.id,
        term_id: f.term_id || null,
        report_type: f.report_type,
        title: f.title,
        class_teacher_comment: f.class_teacher_comment || null,
      });
      onDone?.();
      onClose();
    });
  return (
    <Modal open={open} onClose={onClose} title={`Draft report · ${cur?.label ?? ""}`} footer={<Footer onClose={onClose} onSave={save} busy={act.busy} disabled={!f.title || !cur} label="Save draft" />}>
      <div className="grid grid-cols-2 gap-3">
        <SelectField label="Type" value={f.report_type} onChange={(v) => setF({ ...f, report_type: v })} options={enumOpts(["TERM", "ANNUAL", "TRANSITION", "LEAVING", "INTERIM"])} />
        <SelectField label="Term" value={f.term_id} onChange={(v) => setF({ ...f, term_id: v })} placeholder="Whole year" options={opt((cur?.terms ?? []).filter((t: Row) => t.term_type === "TERM"))} />
      </div>
      <div className="mt-3 space-y-3">
        <TextField label="Title" value={f.title} onChange={(v) => setF({ ...f, title: v })} required placeholder="e.g. Autumn term report" />
        <Field label="Class teacher comment">{(id) => <Textarea id={id} rows={5} value={f.class_teacher_comment} onChange={(e) => setF({ ...f, class_teacher_comment: e.target.value })} />}</Field>
      </div>
      <p className="mt-2 text-xs text-graphite-500">Reports are saved as drafts. Publication requires the reports.publish permission.</p>
      <ErrorNote error={act.error} />
    </Modal>
  );
}

/* ------------------------------------------------------------------ support */

export function SupportDialog({ open, onClose, ctx, onDone, canSafeguarding }: DlgProps & { canSafeguarding: boolean }) {
  const [f, setF] = useState({ category: "LEARNING_SUPPORT", title: "", details: "", professional_decision: "", start_date: today(), review_date: "" });
  const act = useAction();
  const cats = SUPPORT_CATEGORIES.filter((c) => c !== "SAFEGUARDING_ADMIN" || canSafeguarding);
  const save = () =>
    act.run(async () => {
      await api.post(`/students/${ctx.sid}/support`, {
        institution_id: instOf(ctx),
        ...f,
        details: f.details || null,
        professional_decision: f.professional_decision || null,
        review_date: f.review_date || null,
      });
      onDone?.();
      ctx.reload();
      onClose();
    });
  return (
    <Modal open={open} onClose={onClose} title="Add support record" footer={<Footer onClose={onClose} onSave={save} busy={act.busy} disabled={!f.title} />}>
      <Notice>Record professional decisions made by authorised staff only. Do not record diagnoses unless confirmed by a qualified professional.</Notice>
      <div className="grid grid-cols-2 gap-3">
        <SelectField label="Category" value={f.category} onChange={(v) => setF({ ...f, category: v })} options={enumOpts(cats)} />
        <TextField label="Title" value={f.title} onChange={(v) => setF({ ...f, title: v })} required />
        <TextField label="Start date" type="date" value={f.start_date} onChange={(v) => setF({ ...f, start_date: v })} />
        <TextField label="Review date" type="date" value={f.review_date} onChange={(v) => setF({ ...f, review_date: v })} />
      </div>
      <div className="mt-3 space-y-3">
        <Field label="Details">{(id) => <Textarea id={id} value={f.details} onChange={(e) => setF({ ...f, details: e.target.value })} />}</Field>
        <Field label="Professional decision">{(id) => <Textarea id={id} value={f.professional_decision} onChange={(e) => setF({ ...f, professional_decision: e.target.value })} />}</Field>
      </div>
      <ErrorNote error={act.error} />
    </Modal>
  );
}

/* ------------------------------------------------------------------ guardians */

export function LinkGuardianDialog({ open, onClose, ctx, onDone }: DlgProps) {
  const [mode, setMode] = useState<"existing" | "new">("existing");
  const [q, setQ] = useState("");
  const found = useLoad<Row[]>(open && mode === "existing" && q.length >= 2 ? () => api.get<Row[]>("/guardians", { q }) : null, [open, mode, q]);
  const [gid, setGid] = useState("");
  const [g, setG] = useState({ title: "", first_name: "", surname: "", email: "", phone_primary: "", town: "", postcode: "" });
  const [r, setR] = useState({ relationship_type: "Mother", has_parental_responsibility: true, is_emergency_contact: true, can_collect: true, lives_with_child: true, contact_priority: "1", contact_restrictions: "", legal_order_note: "" });
  const act = useAction();
  const save = () =>
    act.run(async () => {
      await api.post(`/students/${ctx.sid}/guardians`, {
        ...r,
        contact_priority: Number(r.contact_priority) || 1,
        contact_restrictions: r.contact_restrictions || null,
        legal_order_note: r.legal_order_note || null,
        guardian_id: mode === "existing" ? gid : null,
        guardian: mode === "new" ? { ...g, title: g.title || null, email: g.email || null, phone_primary: g.phone_primary || null, town: g.town || null, postcode: g.postcode || null } : null,
      });
      onDone?.();
      ctx.reload();
      onClose();
    });
  return (
    <Modal open={open} onClose={onClose} wide title="Link a parent or guardian" footer={<Footer onClose={onClose} onSave={save} busy={act.busy} disabled={mode === "existing" ? !gid : !g.first_name || !g.surname} label="Link" />}>
      <div className="mb-3 flex gap-4 text-sm">
        <label className="flex items-center gap-1.5"><input type="radio" checked={mode === "existing"} onChange={() => setMode("existing")} /> Existing contact</label>
        <label className="flex items-center gap-1.5"><input type="radio" checked={mode === "new"} onChange={() => setMode("new")} /> New contact</label>
      </div>
      {mode === "existing" ? (
        <div className="grid grid-cols-2 gap-3">
          <TextField label="Search contacts" value={q} onChange={setQ} placeholder="Name, email or phone" />
          <SelectField label="Contact" value={gid} onChange={setGid} placeholder={found.data ? `${found.data.length} found` : "Type to search"} options={opt(found.data, (x) => `${x.name} · ${x.email ?? x.phone_primary ?? ""}`)} />
        </div>
      ) : (
        <div className="grid grid-cols-3 gap-3">
          <TextField label="Title" value={g.title} onChange={(v) => setG({ ...g, title: v })} />
          <TextField label="First name" value={g.first_name} onChange={(v) => setG({ ...g, first_name: v })} required />
          <TextField label="Surname" value={g.surname} onChange={(v) => setG({ ...g, surname: v })} required />
          <TextField label="Email" type="email" value={g.email} onChange={(v) => setG({ ...g, email: v })} />
          <TextField label="Phone" value={g.phone_primary} onChange={(v) => setG({ ...g, phone_primary: v })} />
          <TextField label="Postcode" value={g.postcode} onChange={(v) => setG({ ...g, postcode: v })} />
        </div>
      )}
      <h3 className="mt-4 mb-2 text-sm font-semibold">Relationship</h3>
      <div className="grid grid-cols-3 gap-3">
        <TextField label="Relationship" value={r.relationship_type} onChange={(v) => setR({ ...r, relationship_type: v })} />
        <TextField label="Contact priority" type="number" value={r.contact_priority} onChange={(v) => setR({ ...r, contact_priority: v })} />
      </div>
      <div className="mt-2 flex flex-wrap gap-4">
        <Checkbox label="Parental responsibility" checked={r.has_parental_responsibility} onChange={(v) => setR({ ...r, has_parental_responsibility: v })} />
        <Checkbox label="Emergency contact" checked={r.is_emergency_contact} onChange={(v) => setR({ ...r, is_emergency_contact: v })} />
        <Checkbox label="May collect" checked={r.can_collect} onChange={(v) => setR({ ...r, can_collect: v })} />
        <Checkbox label="Lives with child" checked={r.lives_with_child} onChange={(v) => setR({ ...r, lives_with_child: v })} />
      </div>
      <div className="mt-3 grid grid-cols-2 gap-3">
        <Field label="Contact restriction (sensitive)">{(id) => <Textarea id={id} value={r.contact_restrictions} onChange={(e) => setR({ ...r, contact_restrictions: e.target.value })} />}</Field>
        <Field label="Legal order note (sensitive)">{(id) => <Textarea id={id} value={r.legal_order_note} onChange={(e) => setR({ ...r, legal_order_note: e.target.value })} />}</Field>
      </div>
      <ErrorNote error={act.error} />
    </Modal>
  );
}

export function EndRelationshipDialog({ rel, onClose, onDone }: { rel: Row | null; onClose: () => void; onDone: () => void }) {
  const [date, setDate] = useState(today());
  const [reason, setReason] = useState("");
  const act = useAction();
  const save = () =>
    act.run(async () => {
      await api.post(`/guardian-relationships/${rel!.id}/end`, { end_date: date, reason });
      onDone();
      onClose();
    });
  return (
    <Modal open={!!rel} onClose={onClose} title="End relationship" footer={<Footer onClose={onClose} onSave={save} busy={act.busy} disabled={reason.trim().length < 3} label="End link" />}>
      <p className="mb-3 text-sm">The link is ended, not deleted, and stays in the relationship history.</p>
      <div className="grid grid-cols-2 gap-3">
        <TextField label="End date" type="date" value={date} onChange={setDate} />
        <TextField label="Reason" value={reason} onChange={setReason} required />
      </div>
      <ErrorNote error={act.error} />
    </Modal>
  );
}

export function ConsentDialog({ open, onClose, ctx, onDone, guardians }: DlgProps & { guardians: Row[] }) {
  const [f, setF] = useState({ consent_type: "PHOTOGRAPH_ADMIN", granted: "true", given_by_guardian_id: "", effective_from: today(), expires_on: "", note: "" });
  const act = useAction();
  const save = () =>
    act.run(async () => {
      await api.post(`/students/${ctx.sid}/consents`, {
        consent_type: f.consent_type,
        granted: f.granted === "true",
        given_by_guardian_id: f.given_by_guardian_id || null,
        effective_from: f.effective_from || null,
        expires_on: f.expires_on || null,
        note: f.note || null,
      });
      onDone?.();
      onClose();
    });
  return (
    <Modal open={open} onClose={onClose} title="Record consent decision" footer={<Footer onClose={onClose} onSave={save} busy={act.busy} />}>
      <div className="grid grid-cols-2 gap-3">
        <SelectField label="Consent" value={f.consent_type} onChange={(v) => setF({ ...f, consent_type: v })} options={enumOpts(CONSENT_TYPES)} />
        <SelectField label="Decision" value={f.granted} onChange={(v) => setF({ ...f, granted: v })} options={[{ value: "true", label: "Granted" }, { value: "false", label: "Refused / withdrawn" }]} />
        <SelectField label="Given by" value={f.given_by_guardian_id} onChange={(v) => setF({ ...f, given_by_guardian_id: v })} placeholder="—" options={guardians.map((g) => ({ value: g.guardian_id, label: `${g.first_name} ${g.surname} (${g.relationship_type})` }))} />
        <TextField label="Effective from" type="date" value={f.effective_from} onChange={(v) => setF({ ...f, effective_from: v })} />
        <TextField label="Expires" type="date" value={f.expires_on} onChange={(v) => setF({ ...f, expires_on: v })} />
        <TextField label="Note" value={f.note} onChange={(v) => setF({ ...f, note: v })} />
      </div>
      <ErrorNote error={act.error} />
    </Modal>
  );
}

/* ------------------------------------------------------------------ documents */

export function DocumentUploadDialog({ open, onClose, sid, onDone }: { open: boolean; onClose: () => void; sid: string; onDone: () => void }) {
  const [file, setFile] = useState<File | null>(null);
  const [title, setTitle] = useState("");
  const [category, setCategory] = useState("CORRESPONDENCE");
  const [sensitive, setSensitive] = useState(false);
  const [retain, setRetain] = useState("");
  const act = useAction();
  const save = () =>
    act.run(async () => {
      const form = new FormData();
      form.append("file", file!);
      form.append("title", title);
      form.append("category", category);
      form.append("is_sensitive", String(sensitive));
      if (retain) form.append("retain_until", retain);
      await api.upload(`/students/${sid}/documents`, form);
      onDone();
      onClose();
    });
  return (
    <Modal open={open} onClose={onClose} title="Upload document" footer={<Footer onClose={onClose} onSave={save} busy={act.busy} disabled={!file || !title} label="Upload" />}>
      <div className="grid grid-cols-2 gap-3">
        <Field label="File *" hint="PDF, image, Word, Excel, CSV, text or ZIP. Stored encrypted; a SHA-256 checksum is recorded.">
          {(id) => <Input id={id} type="file" onChange={(e) => setFile(e.target.files?.[0] ?? null)} className="h-auto py-1" />}
        </Field>
        <TextField label="Title" value={title} onChange={setTitle} required />
        <Field label="Category">{(id) => <Select id={id} value={category} onChange={(e) => setCategory(e.target.value)} options={enumOpts(DOCUMENT_CATEGORIES)} />}</Field>
        <TextField label="Retain until" type="date" value={retain} onChange={setRetain} />
      </div>
      <div className="mt-3">
        <Checkbox label="Sensitive document (restricted to authorised staff)" checked={sensitive} onChange={setSensitive} />
      </div>
      <ErrorNote error={act.error} />
    </Modal>
  );
}
