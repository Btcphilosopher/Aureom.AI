"use client";

import { useState } from "react";

import { Button, ErrorBox, Field, KeyValue, Modal, Pill, StatusPill, Textarea, type Tone } from "@/components/ui";
import { api } from "@/lib/api";
import { dateTime, label } from "@/lib/format";
import type { Approval } from "@/lib/types";
import { useMutation } from "@/lib/useApi";

export const APPROVAL_TYPE_TONE: Record<Approval["approval_type"], Tone> = {
  RISK: "warn",
  CREDIT: "info",
  LEGAL: "brand",
  COMPLIANCE: "neutral",
};

export function ApprovalTypePill({ type }: { type: Approval["approval_type"] }) {
  return <Pill tone={APPROVAL_TYPE_TONE[type] ?? "neutral"}>{label(type)}</Pill>;
}

/** Approve / reject with a mandatory comment. Maker-checker and SoD are enforced again by the API. */
export function DecisionModal({
  approval,
  decision,
  onClose,
  onDone,
}: {
  approval: Approval;
  decision: "APPROVE" | "REJECT";
  onClose: () => void;
  onDone: (updated: Approval) => void;
}) {
  const [comment, setComment] = useState("");
  const m = useMutation();
  const approve = decision === "APPROVE";

  const submit = async () => {
    const updated = await m.run(() =>
      api<Approval>(`/api/v1/approvals/${approval.reference}/decision`, { method: "POST", body: { decision, comment: comment.trim() } }),
    );
    if (updated) onDone(updated);
  };

  return (
    <Modal
      open
      onClose={onClose}
      width={600}
      title={`${approve ? "Approve" : "Reject"} ${label(approval.approval_type)} approval ${approval.reference}`}
      footer={
        <>
          <Button onClick={onClose}>Cancel</Button>
          <Button variant={approve ? "approve" : "danger"} disabled={comment.trim().length < 3 || m.pending} onClick={() => void submit()}>
            {m.pending ? "Recording…" : approve ? "Approve" : "Reject"}
          </Button>
        </>
      }
    >
      <div className="rounded border border-line bg-panel-2 px-3 py-2.5">
        <div className="text-white">{approval.summary}</div>
        <div className="mt-2">
          <KeyValue
            cols={3}
            items={[
              ["Subject", `${approval.subject_ref} · v${approval.subject_version}`],
              ["Requested by", approval.requested_by_name ?? "—"],
              ["Requested", dateTime(approval.requested_at)],
            ]}
          />
        </div>
      </div>
      <p className="text-[12px] text-steel">
        Your decision applies to version {approval.subject_version} of {approval.subject_ref}. Any later economic amendment supersedes it. The
        decision and comment are recorded in the audit log.
      </p>
      <Field label={approve ? "Approval comment" : "Reason for rejection"} hint="Required, at least 3 characters.">
        <Textarea value={comment} onChange={(e) => setComment(e.target.value)} maxLength={2000} rows={4} />
      </Field>
      <ErrorBox error={m.error} />
    </Modal>
  );
}

export function ApprovalStatus({ a }: { a: Approval }) {
  return (
    <span className="inline-flex items-center gap-1.5">
      <StatusPill value={a.status} />
      {a.status === "PENDING" && a.overdue && <Pill tone="bad">Overdue</Pill>}
    </span>
  );
}
