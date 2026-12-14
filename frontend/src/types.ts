export type TabKey = "workbench" | "ingest" | "library";
export type EntryMode = "single" | "prescreen";
export type ModTolerance = "L0" | "L1" | "L2";
export type PackagePolicy = "strict_same" | "compact_smd" | "easy_solder" | "custom" | "any";
export type PackageFilterMode = "soft_boost" | "hard_filter";

export interface HealthResponse {
  status: string;
  app: string;
  version: string;
  database_mode: string;
  cache: {
    backend?: string;
    mode?: string;
    hits?: number;
    misses?: number;
    hit_rate?: string;
    hit_rate_pct?: number;
    keys?: number;
  };
  maas_enabled: boolean;
  components_count: number;
  verified_components_count: number;
  demo_reference_components_count?: number;
  independent_verified_components_count?: number;
}

export interface ComponentRecord {
  id: number;
  mpn: string;
  manufacturer: string;
  origin_type: "imported" | "domestic";
  category: string;
  category_label?: string;
  package: string;
  pin_count: number;
  unit_price_cny: number;
  lifecycle: string;
  verification_status: string;
  partial_pinout: boolean;
  integrity_notes: string;
  verified_by: string;
  description: string;
  datasheet_file: string;
  datasheet_pages: number;
  specs_count: number;
  pinouts_count: number;
}

export interface ConditionFieldSchema {
  key: string;
  label: string;
  unit: string;
  required: boolean;
  input_type: "number" | "select" | "text";
  default_value: string | number | null;
  options: string[];
  placeholder: string;
  help_text: string;
}

export interface AvailablePackages {
  compact_smd: string[];
  easy_solder: string[];
  multi_pin: string[];
}

export interface PackagePolicyOption {
  policy: PackagePolicy;
  label: string;
  description: string;
}

export interface ConditionSchemaResponse {
  component: {
    mpn: string;
    manufacturer: string;
    origin_type: string;
    category: string;
    package: string;
    pin_count: number;
    unit_price_cny: number;
    verification_status: string;
  } | null;
  category: string | null;
  fields?: ConditionFieldSchema[];
  required_keys?: string[];
  schemas?: Record<string, ConditionFieldSchema[]>;
  default_schema?: ConditionFieldSchema[];
  available_packages: AvailablePackages;
  package_policies: PackagePolicyOption[];
}

export interface PrefilledField {
  value: string | number | null;
  source: "bom_csv" | "bom_desc_inferred" | "ai_vision" | "manual" | "default" | "missing" | "optional_empty";
  confidence: "high" | "medium" | "low";
}

export interface CategoryCatalogItem {
  key: string;
  label: string;
  group: string;
  domestic_count: number;
  imported_count: number;
  total_count: number;
}

export interface WorkingItem {
  uid: string;
  designator: string;
  mpn: string;
  manufacturer?: string;
  origin_type?: string;
  is_already_domestic?: boolean;
  lcsc_code?: string;
  catalog_source?: "local_verified" | "live_lcsc" | "unknown";
  matched_live?: boolean;
  typical_defaults?: Record<string, string | number>;
  package: string;
  quantity: number;
  raw_quantity?: string | null;
  row_number?: number | null;
  input_errors?: string[];
  matched_in_db: boolean;
  matched_category: string | null;
  category_label?: string;
  selected: boolean;
  subcircuit: Record<string, string | number | null>;
  fieldMeta: Record<string, { source: PrefilledField["source"]; confidence: PrefilledField["confidence"] }>;
  condition_schema: ConditionFieldSchema[];
}

export interface PrescreenItemDto {
  designator: string;
  mpn: string;
  raw_mpn: string;
  lcsc_code?: string;
  manufacturer?: string;
  origin_type?: string;
  is_already_domestic?: boolean;
  catalog_source?: "local_verified" | "live_lcsc" | "unknown";
  matched_live?: boolean;
  live_pdf_url?: string;
  live_lcsc_url?: string;
  live_unit_price_cny?: number | null;
  typical_defaults?: Record<string, string | number>;
  matched_in_db: boolean;
  matched_category: string | null;
  category_label?: string;
  package: string;
  quantity: number;
  raw_quantity?: string | null;
  row_number?: number | null;
  input_errors?: string[];
  selected_by_default: boolean;
  prefilled_subcircuit: Record<string, PrefilledField>;
  missing_required_fields: string[];
  condition_schema: ConditionFieldSchema[];
}

export interface PrescreenResponse {
  prescreen_mode: string;
  total_rows_scanned?: number;
  filtered_passive_count?: number;
  filtered_designators?: string[];
  already_domestic_count?: number;
  pdf_page_scanned?: number | null;
  pdf_total_pages?: number | null;
  input_errors_count?: number;
  input_errors_summary?: Array<{
    row_number?: number;
    designator: string;
    mpn: string;
    errors: string[];
  }>;
  detected_items: PrescreenItemDto[];
  message: string;
}

export interface SubcircuitCheck {
  rule_id: string;
  dimension: string;
  formula: string;
  result: string;
  status: "GREEN" | "YELLOW" | "RED" | "REVIEW_REQUIRED";
  detail: string;
}

export interface EcoPatch {
  type: string;
  target: string;
  action: string;
  verified: boolean;
}

export interface ParamEvidenceSide {
  value: string;
  page: number;
  snippet: string;
  keyword: string;
  pdf: string;
}

export interface ParamComparison {
  param_key: string;
  param_label: string;
  rating_type: string;
  status: string;
  note: string;
  orig: ParamEvidenceSide;
  cand: ParamEvidenceSide;
}

export interface PinComparison {
  pin_number: number;
  orig_name: string;
  cand_name: string;
  orig_role: string;
  cand_role: string;
  status: "GREEN" | "YELLOW" | "RED";
  orig_page: number;
  cand_page: number;
}

export interface PackageMatch {
  policy: PackagePolicy;
  filter_mode: PackageFilterMode;
  matched: boolean;
  same_as_orig: boolean;
  cand_package: string;
  match_reason: string;
  preference_bonus: number;
}

export interface VerificationScope {
  level: string;
  label: string;
  covered: string[];
  not_covered: string[];
}

export interface BenchTestItem {
  id: string;
  category: string;
  priority: "HIGH" | "MEDIUM";
  title: string;
  reason: string;
}

export interface CandidateEvaluation {
  rule_version: string;
  catalog_source?: "local_verified" | "live_lcsc";
  orig_mpn: string;
  orig_manufacturer: string;
  orig_package: string;
  orig_price_cny: number;
  orig_pdf: string;
  orig_pdf_pages?: number;
  orig_is_demo_pdf?: boolean;
  orig_pdf_url?: string;
  orig_lcsc_code?: string;
  orig_lcsc_url?: string;
  cand_mpn: string;
  cand_manufacturer: string;
  cand_package: string;
  cand_price_cny: number;
  cand_pdf: string;
  cand_pdf_pages?: number;
  cand_is_demo_pdf?: boolean;
  cand_pdf_url?: string;
  cand_lcsc_code?: string;
  cand_lcsc_url?: string;
  cand_stock?: number;
  cand_verification_status: string;
  category: string;
  status: "GREEN" | "YELLOW" | "RED" | "REVIEW_REQUIRED";
  pin_to_pin: boolean;
  partial_pinout: boolean;
  mod_level: number;
  mod_code: string;
  mod_desc: string;
  can_adopt_zero_mod: boolean;
  can_adopt_max_saving: boolean;
  subcircuit_checks: SubcircuitCheck[];
  eco_patches: EcoPatch[];
  scores: { zero_mod: number; max_saving: number };
  price_saving_pct: number;
  issues: string[];
  engineering_advice: string;
  used_maas: boolean;
  param_comparisons: ParamComparison[];
  pin_comparisons: PinComparison[];
  package_match?: PackageMatch;
  verification_scope?: VerificationScope;
  bench_test_checklist?: BenchTestItem[];
  cache_hit: boolean;
}

export interface AuditEntry {
  item_uid?: string;
  bom_item: {
    item_uid?: string;
    designator: string;
    mpn: string;
    package: string;
    quantity: number;
    design_vin_max?: number | null;
    vout_target?: number | null;
    iload_a?: number | null;
    rtop_kohm?: number | null;
    rbot_kohm?: number | null;
    tamb_c?: number | null;
    en_net?: string | null;
    cout_type?: string | null;
  };
  matched: boolean;
  adopted: boolean;
  best_status: string;
  best_candidate: CandidateEvaluation | null;
  all_candidates: CandidateEvaluation[];
  note?: string;
}

export interface ConfirmedAuditResponse {
  audit_id: number;
  rule_version: string;
  filename: string;
  mode: string;
  mod_tolerance: ModTolerance;
  package_preference: {
    policy: PackagePolicy;
    preferred_packages: string[];
    filter_mode: PackageFilterMode;
  };
  mode_label: string;
  total_items: number;
  adopted_count: number;
  green_count: number;
  yellow_count: number;
  review_count: number;
  red_count: number;
  unmatched_count: number;
  priced_items_count: number;
  priced_coverage_pct: number;
  eco_patch_total: number;
  cost_before_cny: number;
  cost_after_cny: number;
  cost_saving_cny: number;
  cost_saving_pct: number;
  elapsed_ms: number;
  cache_hits_in_run: number;
  input_errors_count?: number;
  input_errors_summary?: Array<{
    row_number?: number;
    designator: string;
    mpn: string;
    errors: string[];
  }>;
  items: AuditEntry[];
}

export interface PdfEvidenceFocus {
  pdf: string;
  page: number;
  keyword: string;
  title: string;
  valueText: string;
  snippet: string;
  side: "cand" | "orig";
  paramKey?: string;
  pinNumber?: number;
}
