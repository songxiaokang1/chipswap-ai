import type {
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
    designator: string;
    mpn: string;
    lcsc_code?: string;
    package: string;
    quantity: number;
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

export async function ingestDatasheet(params: {
  file: File;
  hint_mpn: string;
  origin_type: string;
  unit_price_cny?: string;
  engineerKey: string;
}): Promise<Record<string, unknown>> {
  const fd = new FormData();
  fd.append("file", params.file);
  fd.append("hint_mpn", params.hint_mpn);
  fd.append("origin_type", params.origin_type);
  if (params.unit_price_cny && params.unit_price_cny.trim()) {
    fd.append("unit_price_cny", params.unit_price_cny.trim());
  }
  const res = await fetch("/api/datasheets/ingest", {
    method: "POST",
    headers: { "X-Engineer-Key": params.engineerKey },
    body: fd,
  });
  return parseJson<Record<string, unknown>>(res);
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
