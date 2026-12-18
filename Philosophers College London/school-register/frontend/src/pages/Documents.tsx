import { useState } from "react";
import { api, download, type Row } from "../api/client";
import { DataTable } from "../components/DataTable";
import { Button, ChildId, ErrorNote, Field, FilterBar, Input, Modal, Notice, PageHeader, Select } from "../components/ui";
import { useAuth } from "../lib/auth";
import { fmtDate, fmtDateTime, humanise } from "../lib/format";
import { useAction, useDebounced, useLoad } from "../lib/hooks";
import { DOCUMENT_CATEGORIES, enumOpts } from "../lib/refdata";

export function Documents() {
  const { can } = useAuth();
  const [q, setQ] = useState("");
  const [category, setCategory] = useState("");
  const dq = useDebounced(q);
  const list = useLoad<Row[]>(() => api.get<Row[]>("/documents", { q: dq || undefined, category: category || undefined }), [dq, category]);
  const [purposeFor, setPurposeFor] = useState<Row | null>(null);
  const [removing, setRemoving] = useState<Row | null>(null);
  return (
    <div>
      <PageHeader title="Documents" subtitle="Documents stored against children's records: encrypted at rest, checksummed, access-controlled, and kept only as long as the retention schedule allows." />
      <FilterBar>
        <Field label="Search titles">{(id) => <Input id={id} value={q} onChange={(e) => setQ(e.target.value)} />}</Field>
        <Field label="Category">{(id) => <Select id={id} value={category} onChange={(e) => setCategory(e.target.value)} placeholder="All" options={enumOpts(DOCUMENT_CATEGORIES)} />}</Field>
      </FilterBar>
      {!can("documents.read_sensitive") && <Notice>Sensitive documents are hidden from your role.</Notice>}
      <p className="mb-2 text-xs text-graphite-500">To upload a document, open the child's profile and use the Documents tab.</p>
      <ErrorNote error={list.error} />
      <DataTable
        rows={list.data}
        loading={list.loading}
        rowKey={(r) => r.id}
        empty="No documents."
        columns={[
          { key: "child_id", header: "Child ID", render: (r) => (r.child_id ? <ChildId id={r.child_id} studentId={r.student_id} /> : "—") },
          { key: "student_name", header: "Child", render: (r) => r.student_name ?? "—" },
          { key: "title", header: "Title", render: (r) => <span>{r.title}{r.is_sensitive && <span className="ml-1 rounded bg-alert-50 px-1 text-[10px] font-semibold text-alert-700">SENSITIVE</span>}</span> },
          { key: "category", header: "Category", render: (r) => humanise(r.category) },
          { key: "filename", header: "File" },
          { key: "uploaded_at", header: "Uploaded", render: (r) => fmtDateTime(r.uploaded_at) },
          { key: "uploaded_by", header: "By", render: (r) => r.uploaded_by ?? "—" },
          { key: "retain_until", header: "Retain until", render: (r) => fmtDate(r.retain_until) },
          {
            key: "actions",
            header: "",
            sortable: false,
            render: (r) => (
              <span className="flex gap-1">
                <Button variant="ghost" onClick={() => setPurposeFor(r)}>Download</Button>
                {can("documents.upload") && <Button variant="ghost" onClick={() => setRemoving(r)}>Remove</Button>}
              </span>
            ),
          },
        ]}
      />
      <DownloadDialog doc={purposeFor} onClose={() => setPurposeFor(null)} />
      <RemoveDialog doc={removing} onClose={() => setRemoving(null)} onDone={list.reload} />
    </div>
  );
}

function DownloadDialog({ doc, onClose }: { doc: Row | null; onClose: () => void }) {
  const [purpose, setPurpose] = useState("");
  const act = useAction();
  return (
    <Modal
      open={!!doc}
      onClose={onClose}
      title={`Download: ${doc?.title ?? ""}`}
      footer={<><Button onClick={onClose}>Cancel</Button><Button variant="primary" disabled={act.busy} onClick={() => act.run(async () => { await download(`/documents/${doc!.id}/download`, { purpose: purpose || undefined }, doc!.filename); onClose(); })}>Download</Button></>}
    >
      <Field label="Purpose (recorded in the audit log)">{(id) => <Input id={id} value={purpose} onChange={(e) => setPurpose(e.target.value)} placeholder="e.g. Verify proof of address for admission" />}</Field>
      <ErrorNote error={act.error} />
    </Modal>
  );
}

function RemoveDialog({ doc, onClose, onDone }: { doc: Row | null; onClose: () => void; onDone: () => void }) {
  const [note, setNote] = useState("");
  const act = useAction();
  return (
    <Modal
      open={!!doc}
      onClose={onClose}
      title={`Remove: ${doc?.title ?? ""}`}
      footer={<><Button onClick={onClose}>Cancel</Button><Button variant="danger" disabled={act.busy || note.trim().length < 3} onClick={() => act.run(async () => { await api.post(`/documents/${doc!.id}/delete`, { note }); onDone(); onClose(); })}>Remove document</Button></>}
    >
      <p className="mb-2 text-sm">The document is withdrawn from use; the removal and its reason are kept in the audit trail.</p>
      <Field label="Reason *">{(id) => <Input id={id} value={note} onChange={(e) => setNote(e.target.value)} />}</Field>
      <ErrorNote error={act.error} />
    </Modal>
  );
}
