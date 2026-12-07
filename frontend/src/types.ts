export type Role = "admin" | "registrar" | "verifier";
export type Verdict = "authentic" | "mismatch" | "revoked" | "not_on_record" | "needs_review" | "unverifiable";
export type CheckStatus = "pass" | "warn" | "fail" | "info";

export interface Page<T> {
  items: T[];
  total: number;
  page: number;
  size: number;
}

export interface User {
  id: string;
  email: string;
  name: string;
  role: Role;
  status: "pending" | "active" | "disabled";
  organisation: string;
  reason: string;
  institution: { id: string; name: string; code: string } | null;
  created_at: string;
  last_login: string | null;
}

export interface Region {
  page: number;
  box: [number, number, number, number];
}

export interface Check {
  id: string;
  group: "registry" | "signature" | "design" | "file";
  title: string;
  status: CheckStatus;
  detail: string;
  found: string;
  expected: string;
  regions: Region[];
}

export interface VerificationSummary {
  id: string;
  reference: string;
  filename: string;
  verdict: Verdict;
  title: string;
  summary: string;
  channel: "web" | "api" | "public";
  institution: { id: string; name: string } | null;
  holder_name: string;
  serial: string;
  review_status: "none" | "open" | "genuine" | "forged";
  created_at: string;
  pages: number;
}

export interface Verification extends VerificationSummary {
  checks: Check[];
  file_hash: string;
  certificate_id: string | null;
  can_decide: boolean;
  can_request_review: boolean;
  review_request: string;
  review_note: string;
  reviewed_at: string | null;
  reviewed_by: string;
  requested_by: string;
  duration_ms: number;
}

export interface PublicResult {
  reference: string;
  verdict: Verdict;
  title: string;
  summary: string;
  institution: { name: string } | null;
  checks: Check[];
  preview: string;
  created_at: string;
}

export interface Certificate {
  id: string;
  serial: string;
  holder_name: string;
  roll_number: string;
  course: string;
  grade: string;
  award_year: number;
  issue_date: string | null;
  status: "active" | "revoked";
  revoked_reason: string;
  batch_id: string | null;
  created_at: string;
  updated_at: string;
}

export interface CertificateDetail extends Certificate {
  intact: boolean;
  history: { seq: number; action: string; actor: string; note: string; at: string; hash: string }[];
}

export interface Institution {
  id: string;
  name: string;
  code: string;
  aliases: string[];
  location: string;
  contact_email: string;
  complete_from_year: number | null;
  status: "active" | "suspended";
  public_key: string;
  certificates: number;
  created_at: string;
}

export interface Mark {
  label: string;
  x: number;
  y: number;
  w: number;
  h: number;
}

export interface Specimen {
  id: string;
  name: string;
  from_year: number | null;
  to_year: number | null;
  marks: Mark[];
  created_at: string;
}

export interface Insights {
  days: number;
  totals: Record<Verdict, number>;
  daily: ({ date: string } & Record<Verdict, number>)[];
  open_reviews: number;
  pending_users: number;
  reused_numbers: { serial: string; institution: string; forged_copies: number }[];
  mismatched_fields: { field: string; count: number }[];
}
