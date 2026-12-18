/* Reference-data hooks shared by many pages (academic years, year groups, classes, teachers). */
import { api, type Row } from "../api/client";
import { useLoad } from "./hooks";

export function useYears(institutionId: string) {
  return useLoad<Row[]>(institutionId ? () => api.get<Row[]>("/academic-years", { institution_id: institutionId }) : null, [institutionId]);
}

export function useYearGroups(institutionId: string) {
  return useLoad<Row[]>(institutionId ? () => api.get<Row[]>("/year-groups", { institution_id: institutionId }) : null, [institutionId]);
}

export function useClasses(academicYearId: string) {
  return useLoad<Row[]>(academicYearId ? () => api.get<Row[]>("/classes", { academic_year_id: academicYearId }) : null, [academicYearId]);
}

export function useTeachers(institutionId: string) {
  return useLoad<Row[]>(institutionId ? () => api.get<Row[]>("/teachers", { institution_id: institutionId }) : null, [institutionId]);
}

export function currentYear(years: Row[] | undefined): Row | undefined {
  return years?.find((y) => y.status === "CURRENT") ?? years?.[0];
}

export const opt = (rows: Row[] | undefined, label: (r: Row) => string = (r) => r.name, value: (r: Row) => string = (r) => r.id) =>
  (rows ?? []).map((r) => ({ value: value(r), label: label(r) }));

export const enumOpts = (values: string[]) =>
  values.map((v) => ({ value: v, label: v.replace(/_/g, " ").toLowerCase().replace(/^./, (c) => c.toUpperCase()) }));

export const LEAVING_REASONS = ["TRANSFERRED", "COMPLETED_PRIMARY", "COMPLETED_SECONDARY", "COMPLETED_SIXTH_FORM", "MOVED_ABROAD", "WITHDRAWN", "ELECTIVE_HOME_EDUCATION", "OTHER"];
export const TRANSFER_TYPES = ["WITHIN_NETWORK", "BETWEEN_GROUPS", "INTO_NETWORK", "OUT_OF_NETWORK", "INTERNATIONAL", "TEMPORARY_PLACEMENT"];
export const TRANSFER_CATEGORIES = ["IDENTITY", "CONTACTS", "ENROLMENT_HISTORY", "ATTENDANCE", "ACADEMIC", "REPORTS", "SUPPORT"];
export const DOCUMENT_CATEGORIES = ["BIRTH_CERTIFICATE", "PROOF_OF_ADDRESS", "ADMISSION_FORM", "PHOTO", "REPORT", "TRANSFER_PACKAGE", "CERTIFICATE", "SUPPORT", "CORRESPONDENCE", "OTHER"];
export const SUPPORT_CATEGORIES = ["LEARNING_SUPPORT", "ACCOMMODATION", "ADDITIONAL_TEACHING", "PASTORAL", "INTERVENTION", "INDIVIDUAL_LEARNING_PLAN", "SUPPORT_REVIEW", "SAFEGUARDING_ADMIN"];
export const ASSESSMENT_TYPES = ["FORMATIVE", "SUMMATIVE", "COURSEWORK", "READING", "PROJECT", "BASELINE", "MOCK_EXAM"];
export const CONSENT_TYPES = ["PHOTOGRAPH_ADMIN", "PHOTOGRAPH_PUBLICITY", "EDUCATIONAL_VISITS", "DATA_SHARING_TRANSFER", "AI_ASSISTED_PROCESSING", "ALUMNI_CONTACT", "BIOMETRICS", "OTHER"];
