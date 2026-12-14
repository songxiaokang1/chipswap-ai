import type {
  CandidateEvaluation,
  CategoryCatalogItem,
  ComponentRecord,
  ConditionSchemaResponse,
  ConfirmedAuditResponse,
  HealthResponse,
  ModTolerance,
  PackageFilterMode,
  PackagePolicy,
  PrescreenResponse,
} from "./types";

async function parseJson<T>(res: Response): Promise<T> {
  if (!res.ok) {
    let detail = `HTTP ${res.status}`;
    try {
      const body = await res.json();
      if (typeof body?.detail === "string") {
        detail = body.detail;
      } else if (body?.detail?.message) {
        detail = body.detail.message;
      }
    } catch {
      // keep status text
    }
    throw new Error(detail);
  }
  return (await res.json()) as T;
}

export async function fetchHealth(): Promise<HealthResponse> {
  const res = await fetch("/health");
  return parseJson<HealthResponse>(res);
}

export async function fetchComponents(params?: {
  category?: string;
  origin_type?: string;
}): Promise<ComponentRecord[]> {
  const qs = new URLSearchParams();
  if (params?.category) qs.set("category", params.category);
  if (params?.origin_type) qs.set("origin_type", params.origin_type);
  const url = qs.toString() ? `/api/components?${qs.toString()}` : "/api/components";
  const res = await fetch(url);
  return parseJson<ComponentRecord[]>(res);
}

export async function fetchConditionSchema(params?: {
  mpn?: string;
  category?: string;
}): Promise<ConditionSchemaResponse> {
  const qs = new URLSearchParams();
  if (params?.mpn) qs.set("mpn", params.mpn);
  if (params?.category) qs.set("category", params.category);
  const url = qs.toString()
    ? `/api/workflow/condition-schema?${qs.toString()}`
    : "/api/workflow/condition-schema";
  const res = await fetch(url);
  return parseJson<ConditionSchemaResponse>(res);
}

export async function prescreenDemo(): Promise<PrescreenResponse> {
  const fd = new FormData();
  fd.append("demo", "true");
  const res = await fetch("/api/workflow/prescreen", { method: "POST", body: fd });
  return parseJson<PrescreenResponse>(res);
}

export async function prescreenFile(file: File, page = 1): Promise<PrescreenResponse> {
  const fd = new FormData();
  fd.append("file", file);
  fd.append("page", String(page));
  const res = await fetch("/api/workflow/prescreen", { method: "POST", body: fd });
  return parseJson<PrescreenResponse>(res);
}

export async function runConfirmedAudit(payload: {
  items: Array<{
    item_uid?: string;
    designator: string;
    mpn: string;
    lcsc_code?: string;
    package: string;
    quantity: number;
    raw_quantity?: string | null;
    input_errors?: string[];
    subcircuit: Record<string, string | number | null>;
  }>;
  mod_tolerance: ModTolerance;
  package_preference: {
    policy: PackagePolicy;
    preferred_packages: string[];
    filter_mode: PackageFilterMode;
  };
  source_name: string;
}): Promise<ConfirmedAuditResponse> {
  const res = await fetch("/api/workflow/audit-confirmed", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(payload),
  });
  return parseJson<ConfirmedAuditResponse>(res);
}

export function buildDatasheetRenderUrl(pdf: string, page: number, keyword: string): string {
  const qs = new URLSearchParams({
    pdf,
    page: String(page),
    keyword: keyword || "",
  });
  return `/api/datasheets/render?${qs.toString()}`;
}

export async function fetchComponentCategories(): Promise<CategoryCatalogItem[]> {
  const res = await fetch("/api/components/categories");
  return parseJson<CategoryCatalogItem[]>(res);
}

export async function ingestDatasheet(params: {
  file: File;
  hint_mpn: string;
  origin_type: string;
  unit_price_cny?: string;
  category?: string;
  engineerKey: string;
}): Promise<Record<string, unknown>> {
  const fd = new FormData();
  fd.append("file", params.file);
  fd.append("hint_mpn", params.hint_mpn);
  fd.append("origin_type", params.origin_type);
  if (params.unit_price_cny && params.unit_price_cny.trim()) {
    fd.append("unit_price_cny", params.unit_price_cny.trim());
  }
  if (params.category && params.category.trim()) {
    fd.append("category", params.category.trim());
  }
  const res = await fetch("/api/datasheets/ingest", {
    method: "POST",
    headers: { "X-Engineer-Key": params.engineerKey },
    body: fd,
  });
  return parseJson<Record<string, unknown>>(res);
}

export async function upsertDomesticComponent(
  payload: {
    mpn: string;
    manufacturer: string;
    category: string;
    package: string;
    pin_count?: number;
    unit_price_cny: number;
    description?: string;
    partial_pinout?: boolean;
    specs: Array<{
      param_key: string;
      param_label?: string;
      rating_type?: "RECOMMENDED" | "ABS_MAX" | "TYPICAL";
      value_num?: number | null;
      value_text: string;
      unit?: string;
      page_number?: number;
    }>;
    pinouts: Array<{
      pin_number: number;
      pin_name: string;
      pin_function?: string;
      canonical_role?: string;
      page_number?: number;
    }>;
    auto_verify?: boolean;
    overwrite?: boolean;
  },
  engineerKey: string
): Promise<Record<string, unknown>> {
  const res = await fetch("/api/components/domestic", {
    method: "POST",
    headers: {
      "Content-Type": "application/json",
      "X-Engineer-Key": engineerKey.trim(),
    },
    body: JSON.stringify(payload),
  });
  return parseJson<Record<string, unknown>>(res);
}

export interface DeepVerifyLiveResponse {
  orig_status: "existing" | "ingested";
  cand_status: "existing" | "ingested";
  orig_ingest?: Record<string, unknown> | null;
  cand_ingest?: Record<string, unknown> | null;
  persisted_audit?: boolean;
  persist_skipped_reason?: string | null;
  updated_audit?: ConfirmedAuditResponse | null;
  evaluation: CandidateEvaluation;
}

export async function deepVerifyLivePair(
  payload: {
    orig_mpn: string;
    orig_pdf_url?: string;
    orig_price_cny?: number;
    orig_package?: string;
    orig_category?: string;
    cand_mpn: string;
    cand_pdf_url?: string;
    cand_price_cny?: number;
    cand_package?: string;
    cand_category?: string;
    subcircuit: Record<string, string | number | null>;
    package_preference?: {
      policy: PackagePolicy;
      preferred_packages: string[];
      filter_mode: PackageFilterMode;
    };
    audit_id?: number;
    item_uid?: string;
    auto_verify?: boolean;
  },
  engineerKey?: string
): Promise<DeepVerifyLiveResponse> {
  const headers: Record<string, string> = { "Content-Type": "application/json" };
  if (engineerKey && engineerKey.trim()) {
    headers["X-Engineer-Key"] = engineerKey.trim();
  }
  const res = await fetch("/api/workflow/deep-verify-live", {
    method: "POST",
    headers,
    body: JSON.stringify(payload),
  });
  return parseJson<DeepVerifyLiveResponse>(res);
}

export async function verifyComponent(
  compId: number,
  engineerKey: string
): Promise<Record<string, unknown>> {
  const res = await fetch(`/api/components/${compId}/verify`, {
    method: "POST",
    headers: { "X-Engineer-Key": engineerKey },
  });
  return parseJson<Record<string, unknown>>(res);
}
