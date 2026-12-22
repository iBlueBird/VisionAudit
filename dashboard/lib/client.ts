import type { AuditRequest, Capabilities, Job, Page, Results } from "./types";

export class ApiError extends Error {
  readonly status: number;
  constructor(status: number, message: string) { super(message); this.status = status; }
}
const errors: Record<number, string> = {
  400: "Request rejected by local security checks.", 401: "Backend authentication failed. Check the server-side token.",
  403: "Origin rejected. Open the configured loopback dashboard.", 404: "Audit expired or the backend restarted.",
  408: "Request timed out.", 409: "Audit results are not ready.", 413: "Result exceeds the API limit. Use the CLI for complete evidence.",
  422: "Invalid configuration or dataset path. Check paths and limits.", 429: "Audit queue is full. Try again when a job finishes.",
  502: "Backend disconnected or unavailable. Start the local API.", 503: "Local service unavailable. Check startup configuration.",
};
const record = (v: unknown): v is Record<string, unknown> => typeof v === "object" && v !== null && !Array.isArray(v);
const num = (v: unknown): v is number => typeof v === "number" && Number.isFinite(v) && v >= 0;
const nullableNum = (v: unknown) => v === null || num(v);
const strs = (v: unknown): v is string[] => Array.isArray(v) && v.every(x => typeof x === "string");
const numbers = (v: unknown, keys: string[]) => record(v) && keys.every(key => num(v[key]));
const nullableString = (v: unknown) => v === null || typeof v === "string";

export function isJob(v: unknown): v is Job {
  return record(v) && typeof v.audit_id === "string" && /^[a-f0-9]{32}$/.test(v.audit_id) &&
    ["queued","running","completed","failed"].includes(String(v.state)) &&
    num(v.observed_files) && nullableString(v.stage) &&
    (v.error === null || v.error === "audit_failed" || v.error === "result_limit");
}
export function isCapabilities(v: unknown): v is Capabilities {
  return record(v) && v.schema_version === "1.0" && typeof v.visionaudit_version === "string" &&
    numbers(v, ["workers","retention_capacity","max_result_bytes","max_response_bytes","max_page_rows"]) &&
    strs(v.modules) && strs(v.findings_tables);
}
export function isPage(v: unknown): v is Page {
  if (!record(v) || typeof v.table !== "string" || !strs(v.columns) || !num(v.offset) ||
      !nullableNum(v.next_offset) || !Array.isArray(v.rows) || v.rows.length > 100) return false;
  const columns = v.columns;
  return v.rows.every(row => Array.isArray(row) && row.length === columns.length &&
    row.every(value => value === null || typeof value === "string" || typeof value === "boolean" ||
      (typeof value === "number" && Number.isFinite(value))));
}
export function isResults(v: unknown): v is Results {
  if (!record(v) || !record(v.summary) || typeof v.report_omitted !== "boolean" ||
      !(v.report === null || record(v.report)) || !(v.config === null || record(v.config))) return false;
  if ((v.report === null) !== v.report_omitted) return false;
  const s = v.summary;
  if (s.schema_version !== "1.0" || typeof s.visionaudit_version !== "string" ||
      !record(s.coverage) || !strs(s.limitations) ||
      !numbers(s.integrity,["total_files","image_candidates","readable","unreadable","unsupported","skipped","discovery_issues"])) return false;
  const coverage = s.coverage;
  if (!["integrity","quality","duplicates","leakage","annotations","statistics"].every(
    key => ["disabled","complete","incomplete"].includes(String(coverage[key])))) return false;
  if (s.quality !== undefined && (!numbers(s.quality,["analyzed","failed","not_analyzed","images_with_warnings","warning_count"]) ||
      !record(s.quality) || !record(s.quality.issue_counts) || !Object.values(s.quality.issue_counts).every(num))) return false;
  if (s.duplicates !== undefined && !numbers(s.duplicates,["exact_groups","exact_duplicate_files","redundant_files","near_matches",
    "leakage_findings","unassigned_images","ambiguous_assignments","excluded_candidates","phash_failed","sha256_failed"])) return false;
  if (s.duplicate_search !== undefined && (!record(s.duplicate_search) || !num(s.duplicate_search.comparisons) ||
      !nullableString(s.duplicate_search.limit_reason))) return false;
  if (s.annotations !== undefined && !numbers(s.annotations,["image_candidates","annotated_images","background_images",
    "missing_annotations","invalid_images","partial_images","uninspected_images","valid_records","invalid_records","skipped_records","issues"])) return false;
  if (s.statistics !== undefined) {
    const t = s.statistics;
    if (!record(t) || !numbers(t,["total_images","readable_images"]) || !nullableNum(t.valid_objects) ||
        !nullableNum(t.imbalance_ratio) || !nullableString(t.scope_issue) || !Array.isArray(t.splits) ||
        !(t.bbox_area_distribution === null || (record(t.bbox_area_distribution) && Object.values(t.bbox_area_distribution).every(num)))) return false;
    if (!t.splits.every(x => record(x) && typeof x.split === "string" && numbers(x,["images","readable_images"]))) return false;
  }
  if (record(v.config) && v.config.annotations !== undefined && v.config.annotations !== null &&
      (!record(v.config.annotations) || !["yolo","coco"].includes(String(v.config.annotations.format)))) return false;
  return true;
}
async function call<T>(path: string, guard: (value: unknown) => value is T, options: RequestInit = {}): Promise<T> {
  try {
    const result = await fetch("/api/visionaudit/" + path, { ...options, cache: "no-store" });
    if (!result.ok) throw new ApiError(result.status, errors[result.status] || "Local API request failed.");
    const data: unknown = await result.json();
    if (!guard(data)) throw new ApiError(502, "Backend returned an incompatible response. Check that both components use v1.0.0.");
    return data;
  } catch (error) {
    if (error instanceof ApiError || (error instanceof Error && error.name === "AbortError")) throw error;
    throw new ApiError(502, errors[502]);
  }
}
export const api = {
  capabilities: (signal?: AbortSignal) => call("capabilities", isCapabilities, {signal}),
  submit: (request: AuditRequest, signal?: AbortSignal) => call("audits", isJob, {method: "POST",
    headers: {"Content-Type": "application/json"}, body: JSON.stringify(request), signal}),
  status: (id: string, signal?: AbortSignal) => call("audits/" + id, isJob, {signal}),
  results: (id: string, signal?: AbortSignal) => call("audits/" + id + "/results", isResults, {signal}),
  findings: (id: string, table: string, offset: number, q = "", filterColumn = "", filterValue = "", signal?: AbortSignal) => {
    const query = new URLSearchParams({table, offset: String(offset), limit: "25", q});
    if (filterColumn && filterValue) { query.set("filter_column", filterColumn); query.set("filter_value", filterValue); }
    return call("audits/" + id + "/findings?" + query, isPage, {signal});
  },
};
