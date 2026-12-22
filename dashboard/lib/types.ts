export type Coverage = "disabled" | "complete" | "incomplete";
export type Cell = string | number | boolean | null;
export type Job = {
  audit_id: string;
  state: "queued" | "running" | "completed" | "failed";
  stage: string | null;
  observed_files: number;
  error: "audit_failed" | "result_limit" | null;
};
export type Capabilities = {
  schema_version: string; visionaudit_version: string;
  modules: string[]; workers: number; retention_capacity: number;
  max_result_bytes: number; max_response_bytes: number; max_page_rows: number;
  findings_tables: string[];
};
export type Integrity = {
  total_files: number; image_candidates: number; readable: number; unreadable: number;
  unsupported: number; skipped: number; discovery_issues: number;
};
export type QualitySummary = {
  analyzed: number; failed: number; not_analyzed: number; images_with_warnings: number;
  warning_count: number; issue_counts: Record<string, number>;
};
export type DuplicateSummary = {
  exact_groups: number; exact_duplicate_files: number; redundant_files: number;
  near_matches: number; leakage_findings: number; unassigned_images: number;
  ambiguous_assignments: number; analysis_complete: boolean; leakage_complete: boolean | null;
  excluded_candidates: number; phash_failed: number; sha256_failed: number;
};
export type AnnotationSummary = {
  image_candidates: number; annotated_images: number; background_images: number;
  missing_annotations: number; invalid_images: number; partial_images: number;
  uninspected_images: number; valid_records: number; invalid_records: number;
  skipped_records: number; issues: number; coverage_complete: boolean;
};
export type StatisticsSummary = {
  total_images: number; readable_images: number; coverage_complete: boolean;
  scope_issue: string | null; valid_objects: number | null; imbalance_ratio: number | null;
  bbox_area_distribution: Record<string, number> | null;
  splits: {split: string; images: number; readable_images: number; valid_objects: number | null;
    class_coverage_complete: boolean | null}[];
};
export type AuditSummary = {
  schema_version: string; visionaudit_version: string;
  coverage: Record<string, Coverage>; integrity: Integrity;
  limitations: string[]; quality?: QualitySummary; duplicates?: DuplicateSummary;
  duplicate_search?: {complete: boolean; comparisons: number; limit_reason: string | null};
  annotations?: AnnotationSummary; statistics?: StatisticsSummary;
};
export type AuditConfig = {
  max_pixels: number; max_file_bytes: number;
  quality?: Record<string, number | null>;
  duplicates?: {hamming_threshold: number; max_comparisons: number; max_matches: number;
    leakage: boolean; splits: SplitConfig};
  annotations?: {format: "yolo" | "coco"; image_dir: string; label_dir?: string;
    annotation_file?: string; class_file?: string | null; max_annotation_bytes: number;
    coordinate_space: "decoded" | "display"};
  statistics?: {image_dir: string; splits: SplitConfig; min_class_objects: number;
    min_class_proportion: number};
};
export type SplitConfig = {train: string[]; validation: string[]; test: string[]; auto_detect: boolean};
export type AuditRequest = {dataset_path: string; config: AuditConfig};
export type Results = {
  summary: AuditSummary; report: Record<string, unknown> | null; report_omitted: boolean;
  config: AuditConfig | null;
};
export type Page = {
  table: string; columns: string[]; offset: number; next_offset: number | null; rows: Cell[][];
};
