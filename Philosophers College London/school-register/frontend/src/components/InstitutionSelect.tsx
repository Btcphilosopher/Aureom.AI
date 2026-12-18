import { useEffect, useState } from "react";
import { useAuth } from "../lib/auth";
import { Field, Select } from "./ui";

/**
 * Pages that work on one school at a time (attendance registers, classes, academic years)
 * default to the header's working institution, or the first in scope.
 */
export function useWorkingInstitution(): [string, (id: string) => void] {
  const { me, institutionId } = useAuth();
  const fallback = institutionId || me?.institutions[0]?.id || "";
  const [inst, setInst] = useState(fallback);
  useEffect(() => setInst(institutionId || me?.institutions[0]?.id || ""), [institutionId, me]);
  return [inst, setInst];
}

export function InstitutionSelect({ value, onChange, allowAll, label = "Institution" }: { value: string; onChange: (id: string) => void; allowAll?: boolean; label?: string }) {
  const { me } = useAuth();
  if (!me) return null;
  if (me.institutions.length <= 1 && !me.global_scope) {
    return (
      <Field label={label}>
        {(id) => (
          <div id={id} className="flex h-8 items-center text-sm text-graphite-900">
            {me.institutions[0]?.name ?? "—"}
          </div>
        )}
      </Field>
    );
  }
  return (
    <Field label={label}>
      {(id) => (
        <Select
          id={id}
          value={value}
          onChange={(e) => onChange(e.target.value)}
          placeholder={allowAll ? "All in scope" : undefined}
          options={me.institutions.map((i) => ({ value: i.id, label: i.name }))}
          className="w-64"
        />
      )}
    </Field>
  );
}
