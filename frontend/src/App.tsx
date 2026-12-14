import {
  lazy,
  Suspense,
  useCallback,
  useEffect,
  useLayoutEffect,
  useMemo,
  useRef,
  useState,
} from "react";
import {
  deepVerifyLivePair,
  fetchComponents,
  fetchConditionSchema,
  fetchHealth,
  prescreenDemo,
  prescreenFile,
  runConfirmedAudit,
} from "./api";
import { ConfirmStage } from "./components/ConfirmStage";
import { DeliveryStage } from "./components/DeliveryStage";
import { XIcon } from "./components/Icons";
import { type DraftSourceKind, PrescreenStage } from "./components/PrescreenStage";
import { StepHeader, type WorkflowStage } from "./components/StepHeader";
import { TopBar } from "./components/TopBar";
import { revalidateConditionErrors } from "./utils/conditionValidation";
import type {
  AuditEntry,
  AvailablePackages,
  CandidateEvaluation,
  ComponentRecord,
  ConfirmedAuditResponse,
  HealthResponse,
  ModTolerance,
  PackageFilterMode,
  PackagePolicy,
  PdfEvidenceFocus,
  PrescreenItemDto,
  WorkingItem,
} from "./types";

const PdfIngestTab = lazy(() =>
  import("./components/PdfIngestTab").then((m) => ({ default: m.PdfIngestTab }))
);
const ComponentLibraryTab = lazy(() =>
  import("./components/ComponentLibraryTab").then((m) => ({
    default: m.ComponentLibraryTab,
  }))
);

type DrawerMode = "none" | "library" | "ingest";

interface AuditSnapshot {
  draftVersion: number;
  response: ConfirmedAuditResponse;
}

const STAGE_HASH: Record<WorkflowStage, string> = {
  1: "#prescreen",
  2: "#confirm",
  3: "#delivery",
};

function parseStageFromHash(hash: string): WorkflowStage {
  if (hash === "#delivery") return 3;
  if (hash === "#confirm") return 2;
  return 1;
}

const EMPTY_PACKAGES: AvailablePackages = {
  compact_smd: [],
  easy_solder: [],
  multi_pin: [],
};

const SINGLE_PRESETS: Record<string, Record<string, string | number>> = {
  "MP2359DJ-LF-Z": {
    design_vin_max: 12.0,
    vout_target: 3.3,
    iload_a: 0.8,
    rtop_kohm: 30.9,
    rbot_kohm: 10.0,
    inductor_uh: 4.7,
    en_net: "GPIO",
    tamb_c: 55,
  },
  TPS5430DDAR: {
    design_vin_max: 24.0,
    vout_target: 5.0,
    iload_a: 2.0,
    rtop_kohm: 30.9,
    rbot_kohm: 10.0,
    inductor_uh: 15.0,
    en_net: "FLOAT",
    tamb_c: 55,
  },
  "AMS1117-3.3": {
    design_vin_max: 5.0,
    vout_target: 3.3,
    iload_a: 0.35,
    cout_type: "MLCC",
    tamb_c: 55,
  },
  MAX485ESA: {
    design_vin_max: 5.0,
    mcu_io_v: 3.3,
    tamb_c: 55,
  },
};

function dtoToWorkingItems(dtos: PrescreenItemDto[]): WorkingItem[] {
  return dtos.map((d, idx) => {
    const subcircuit: Record<string, string | number | null> = {};
    const fieldMeta: WorkingItem["fieldMeta"] = {};
    for (const f of d.condition_schema) {
      const pf = d.prefilled_subcircuit[f.key];
      subcircuit[f.key] = pf ? pf.value : f.default_value ?? null;
      fieldMeta[f.key] = {
        source: pf ? pf.source : f.required ? "missing" : "optional_empty",
        confidence: pf ? pf.confidence : "low",
      };
    }
    return {
      uid: `${d.designator}-${d.mpn}-${idx}`,
      designator: d.designator,
      mpn: d.mpn,
      manufacturer: d.manufacturer || "",
      origin_type: d.origin_type || "unknown",
      is_already_domestic: Boolean(d.is_already_domestic),
      lcsc_code: d.lcsc_code || "",
      catalog_source: d.catalog_source,
      matched_live: d.matched_live,
      typical_defaults: d.typical_defaults,
      package: d.package,
      quantity: d.quantity,
      raw_quantity: d.raw_quantity ?? null,
      row_number: d.row_number ?? null,
      input_errors: d.is_already_domestic ? [] : (d.input_errors ?? []),
      matched_in_db: d.matched_in_db,
      matched_category: d.matched_category,
      category_label: d.category_label,
      selected: d.is_already_domestic ? false : d.selected_by_default,
      subcircuit,
      fieldMeta,
      condition_schema: d.condition_schema,
    };
  });
}

function buildDefaultEvidence(cand: CandidateEvaluation | null): PdfEvidenceFocus | null {
  if (!cand) return null;
  const keyParam =
    cand.param_comparisons.find((p) => p.param_key === "vref") ??
    cand.param_comparisons.find((p) => p.param_key === "vin_max") ??
    cand.param_comparisons[0];
  if (keyParam) {
    return {
      pdf: keyParam.cand.pdf || cand.cand_pdf,
      page: keyParam.cand.page || 2,
      keyword: keyParam.cand.keyword || keyParam.cand.value,
      title: keyParam.param_key,
      valueText: keyParam.cand.value,
      snippet: keyParam.cand.snippet,
      side: "cand",
      paramKey: keyParam.param_key,
    };
  }
  return {
    pdf: cand.cand_pdf,
    page: 2,
    keyword: "",
    title: `${cand.cand_mpn} 规格摘要`,
    valueText: `${cand.cand_package} · ¥${cand.cand_price_cny.toFixed(2)}`,
    snippet: cand.engineering_advice,
    side: "cand",
  };
}

export default function App() {
  // ===== 0. 全局外壳与元数据 =====
  const [drawer, setDrawer] = useState<DrawerMode>("none");
  const [drawerClosing, setDrawerClosing] = useState(false);
  const drawerCloseTimerRef = useRef<number | null>(null);

  const [health, setHealth] = useState<HealthResponse | null>(null);
  const [components, setComponents] = useState<ComponentRecord[]>([]);
  const [availablePackages, setAvailablePackages] = useState<AvailablePackages>(EMPTY_PACKAGES);
  const [notice, setNotice] = useState<{ tone: "info" | "warn" | "error"; text: string } | null>(
    null
  );

  // ===== 1. 阶段导航状态 =====
  const [stage, setStage] = useState<WorkflowStage>(1);
  const stageRef = useRef<WorkflowStage>(1);
  const stageFadeRef = useRef<HTMLDivElement>(null);
  const renderedStageRef = useRef<WorkflowStage>(1);

  // ===== 2. 工作草稿状态 =====
  const [draftVersion, setDraftVersion] = useState(0);
  const draftVersionRef = useRef(0);
  const [sourceKind, setSourceKind] = useState<DraftSourceKind>("none");
  const [sourceLabel, setSourceLabel] = useState("");
  const [filteredPassiveCount, setFilteredPassiveCount] = useState(0);
  const [selectedSingleMpn, setSelectedSingleMpn] = useState("MP2359DJ-LF-Z");
  const [items, setItems] = useState<WorkingItem[]>([]);
  const [activeUid, setActiveUid] = useState("");
  const [lastPdfFile, setLastPdfFile] = useState<File | null>(null);
  const [pdfPageInfo, setPdfPageInfo] = useState<{ current: number; total: number } | null>(null);

  const [packagePolicy, setPackagePolicy] = useState<PackagePolicy>("strict_same");
  const [preferredPackages, setPreferredPackages] = useState<Set<string>>(
    () => new Set(["SOT-23-6", "SOIC-8"])
  );
  const [filterMode, setFilterMode] = useState<PackageFilterMode>("soft_boost");
  const [modTolerance, setModTolerance] = useState<ModTolerance>("L1");

  // ===== 3. 在途请求状态（独立序列号防乱序） =====
  const [prescreenPending, setPrescreenPending] = useState<"upload" | "demo" | null>(null);
  const prescreenBusy = prescreenPending !== null;
  const [singleSchemaBusy, setSingleSchemaBusy] = useState(false);
  const [auditBusy, setAuditBusy] = useState(false);
  const [deepVerifyBusy, setDeepVerifyBusy] = useState(false);
  const [prescreenError, setPrescreenError] = useState<{ text: string; canRetry: boolean } | null>(
    null
  );
  const [auditError, setAuditError] = useState<string | null>(null);

  const prescreenSeqRef = useRef(0);
  const singleSchemaSeqRef = useRef(0);
  const auditSeqRef = useRef(0);
  const deepVerifySeqRef = useRef(0);
  const retryPrescreenRef = useRef<(() => void) | null>(null);

  // ===== 4. 已完成的审查快照与交付查看状态 =====
  const [auditSnapshot, setAuditSnapshot] = useState<AuditSnapshot | null>(null);
  const [deliveryActiveUid, setDeliveryActiveUid] = useState("");
  const [selectedCandMpn, setSelectedCandMpn] = useState<string | null>(null);
  const [activeRuleId, setActiveRuleId] = useState<string | null>(null);
  const [evidenceFocus, setEvidenceFocus] = useState<PdfEvidenceFocus | null>(null);
  const [checkedBenchIds, setCheckedBenchIds] = useState<Set<string>>(() => new Set());

  const auditSnapshotRef = useRef<AuditSnapshot | null>(null);
  auditSnapshotRef.current = auditSnapshot;
  const deliveryActiveUidRef = useRef("");
  deliveryActiveUidRef.current = deliveryActiveUid;
  const selectedCandMpnRef = useRef<string | null>(null);
  selectedCandMpnRef.current = selectedCandMpn;

  const importedComponents = useMemo(
    () => components.filter((c) => c.origin_type === "imported"),
    [components]
  );

  // ===== 派生状态（唯一真相源：已是国产的器件不进入第二步工况确认） =====
  const confirmableItems = useMemo(
    () => items.filter((i) => !i.is_already_domestic),
    [items]
  );

  const selectedItems = useMemo(
    () =>
      sourceKind === "single"
        ? confirmableItems
        : confirmableItems.filter((i) => i.selected),
    [confirmableItems, sourceKind]
  );

  const hasValidSnapshot = Boolean(auditSnapshot && auditSnapshot.draftVersion === draftVersion);
  const canEnterStep2 = !prescreenBusy && !singleSchemaBusy && selectedItems.length > 0;
  const canEnterStep3 = hasValidSnapshot;
  const canExport = stage === 3 && hasValidSnapshot;

  useLayoutEffect(() => {
    if (renderedStageRef.current === stage) return;
    renderedStageRef.current = stage;
    if (window.matchMedia("(prefers-reduced-motion: reduce)").matches) return;

    const fade = stageFadeRef.current?.animate?.(
      [{ opacity: 0.16 }, { opacity: 0 }],
      { duration: 140, easing: "cubic-bezier(0.23, 1, 0.32, 1)" }
    );
    return () => fade?.cancel();
  }, [stage]);

  const canEnterStep2Ref = useRef(canEnterStep2);
  const canEnterStep3Ref = useRef(canEnterStep3);
  useEffect(() => {
    canEnterStep2Ref.current = canEnterStep2;
    canEnterStep3Ref.current = canEnterStep3;
  }, [canEnterStep2, canEnterStep3]);

  // 统一导航函数：更新 stage、方向与浏览器历史
  const navigateToStage = useCallback(
    (next: WorkflowStage, opts?: { replaceHistory?: boolean; skipHistory?: boolean }) => {
      if (next === stageRef.current) return;
      stageRef.current = next;
      setStage(next);
      if (!opts?.skipHistory) {
        const hash = STAGE_HASH[next];
        if (opts?.replaceHistory) {
          window.history.replaceState({ stage: next }, "", hash);
        } else {
          window.history.pushState({ stage: next }, "", hash);
        }
      }
    },
    []
  );

  // 草稿变更时统一递增版本并立即废止在途审查、在途深度核验和旧快照
  const bumpDraftVersion = useCallback(() => {
    draftVersionRef.current += 1;
    setDraftVersion(draftVersionRef.current);
    auditSeqRef.current += 1;
    deepVerifySeqRef.current += 1;
    setAuditBusy(false);
    setDeepVerifyBusy(false);
    setAuditError(null);
    setAuditSnapshot(null);
  }, []);

  // 抽屉平滑开合
  const openDrawer = useCallback((mode: Exclude<DrawerMode, "none">) => {
    if (drawerCloseTimerRef.current !== null) {
      window.clearTimeout(drawerCloseTimerRef.current);
      drawerCloseTimerRef.current = null;
    }
    setDrawerClosing(false);
    setDrawer(mode);
  }, []);

  const closeDrawer = useCallback(() => {
    if (drawer === "none" || drawerClosing) return;
    setDrawerClosing(true);
    drawerCloseTimerRef.current = window.setTimeout(() => {
      setDrawer("none");
      setDrawerClosing(false);
      drawerCloseTimerRef.current = null;
    }, 190);
  }, [drawer, drawerClosing]);

  useEffect(() => {
    return () => {
      if (drawerCloseTimerRef.current !== null) {
        window.clearTimeout(drawerCloseTimerRef.current);
      }
    };
  }, []);

  // ESC 关闭右侧玻璃抽屉
  useEffect(() => {
    if (drawer === "none") return;
    const onKey = (e: KeyboardEvent) => {
      if (e.key === "Escape") closeDrawer();
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [closeDrawer, drawer]);

  const refreshMeta = useCallback(async () => {
    try {
      const [h, comps, schema] = await Promise.all([
        fetchHealth(),
        fetchComponents(),
        fetchConditionSchema(),
      ]);
      setHealth(h);
      setComponents(comps);
      setAvailablePackages(schema.available_packages);
    } catch {
      // keep existing state
    }
  }, []);

  // 初始化：只拉取元数据与封装目录，绝不自动加载演示板或自动发起审查；刷新时强制回到阶段 1
  useEffect(() => {
    let alive = true;
    window.history.replaceState({ stage: 1 }, "", STAGE_HASH[1]);
    (async () => {
      try {
        const [h, comps, schema] = await Promise.all([
          fetchHealth(),
          fetchComponents(),
          fetchConditionSchema(),
        ]);
        if (!alive) return;
        setHealth(h);
        setComponents(comps);
        setAvailablePackages(schema.available_packages);
        const firstImported = comps.find((c) => c.origin_type === "imported");
        if (firstImported) {
          setSelectedSingleMpn((prev) =>
            comps.some((c) => c.mpn === prev && c.origin_type === "imported")
              ? prev
              : firstImported.mpn
          );
        }
      } catch (err) {
        if (!alive) return;
        setNotice({
          tone: "error",
          text: err instanceof Error ? err.message : "初始化连接后端失败，请确认服务已启动",
        });
      }
    })();
    return () => {
      alive = false;
    };
  }, []);

  // 浏览器前进 / 后退同步：若目标步骤缺少上下文则自动回落至最近有效步骤
  useEffect(() => {
    const onPopState = (e: PopStateEvent) => {
      const rawStage: WorkflowStage =
        e.state?.stage === 1 || e.state?.stage === 2 || e.state?.stage === 3
          ? e.state.stage
          : parseStageFromHash(window.location.hash);

      let resolved: WorkflowStage = rawStage;
      if (resolved === 3 && !canEnterStep3Ref.current) {
        resolved = canEnterStep2Ref.current ? 2 : 1;
      }
      if (resolved === 2 && !canEnterStep2Ref.current) {
        resolved = 1;
      }

      if (resolved !== rawStage) {
        window.history.replaceState({ stage: resolved }, "", STAGE_HASH[resolved]);
      }
      navigateToStage(resolved, { skipHistory: true });
    };

    window.addEventListener("popstate", onPopState);
    return () => window.removeEventListener("popstate", onPopState);
  }, [navigateToStage]);

  // 顶部三步进度条点击跳转
  const handleNavigateStep = useCallback(
    (target: WorkflowStage) => {
      if (target === 2 && !canEnterStep2) return;
      if (target === 3 && !canEnterStep3) return;
      navigateToStage(target);
    },
    [canEnterStep2, canEnterStep3, navigateToStage]
  );

  // ===== 阶段 1 入口动作 =====

  // 入口 A：单颗选型（立即废止旧草稿和在途请求，加载期间清空旧 BOM 防止误提交）
  const loadSingleMpnSchema = useCallback(
    async (mpn: string) => {
      if (!mpn) return;
      bumpDraftVersion();
      prescreenSeqRef.current += 1;
      const schemaSeq = ++singleSchemaSeqRef.current;

      setPrescreenPending(null);
      setPrescreenError(null);
      setNotice(null);
      setSelectedSingleMpn(mpn);
      setSourceKind("single");
      setSourceLabel(`单颗精准选型 · ${mpn}`);
      setFilteredPassiveCount(0);
      setLastPdfFile(null);
      setPdfPageInfo(null);
      setItems([]);
      setActiveUid("");
      setSingleSchemaBusy(true);

      retryPrescreenRef.current = () => {
        void loadSingleMpnSchema(mpn);
      };

      try {
        const schemaRes = await fetchConditionSchema({ mpn });
        if (schemaSeq !== singleSchemaSeqRef.current) return;

        const fields = schemaRes.fields ?? [];
        const preset = SINGLE_PRESETS[mpn] ?? {};
        const subcircuit: Record<string, string | number | null> = {};
        const fieldMeta: WorkingItem["fieldMeta"] = {};
        for (const f of fields) {
          if (preset[f.key] !== undefined) {
            subcircuit[f.key] = preset[f.key];
            fieldMeta[f.key] = { source: "manual", confidence: "high" };
          } else if (f.default_value !== null) {
            subcircuit[f.key] = f.default_value;
            fieldMeta[f.key] = { source: "default", confidence: "medium" };
          } else {
            subcircuit[f.key] = null;
            fieldMeta[f.key] = {
              source: f.required ? "missing" : "optional_empty",
              confidence: "low",
            };
          }
        }
        const comp = schemaRes.component;
        const singleItem: WorkingItem = {
          uid: `U1-${mpn}-single-${schemaSeq}`,
          designator: "U1",
          mpn,
          package: comp?.package ?? "",
          quantity: 1,
          matched_in_db: Boolean(comp),
          matched_category: comp?.category ?? schemaRes.category,
          selected: true,
          subcircuit,
          fieldMeta,
          condition_schema: fields,
        };
        setItems([singleItem]);
        setActiveUid(singleItem.uid);
      } catch (err) {
        if (schemaSeq !== singleSchemaSeqRef.current) return;
        setPrescreenError({
          text: err instanceof Error ? err.message : `加载 ${mpn} 工况 Schema 失败`,
          canRetry: true,
        });
      } finally {
        if (schemaSeq === singleSchemaSeqRef.current) {
          setSingleSchemaBusy(false);
        }
      }
    },
    [bumpDraftVersion]
  );

  // 入口 B：载入演示板（仅填充草稿，绝不跳交付页，也不自动执行预审）
  const handleLoadDemoPrescreen = useCallback(async () => {
    bumpDraftVersion();
    singleSchemaSeqRef.current += 1;
    const reqSeq = ++prescreenSeqRef.current;

    setSingleSchemaBusy(false);
    setPrescreenPending("demo");
    setPrescreenError(null);
    setNotice(null);

    retryPrescreenRef.current = () => {
      void handleLoadDemoPrescreen();
    };

    try {
      const res = await prescreenDemo();
      if (reqSeq !== prescreenSeqRef.current) return;
      const mapped = dtoToWorkingItems(res.detected_items);
      setSourceKind("demo");
      setSourceLabel("工业控制板演示 BOM");
      setFilteredPassiveCount(res.filtered_passive_count ?? 0);
      setLastPdfFile(null);
      setPdfPageInfo(null);
      setItems(mapped);
      const u2 = mapped.find((m) => m.mpn === "MP2359DJ-LF-Z") ?? mapped[0];
      setActiveUid(u2?.uid ?? "");
    } catch (err) {
      if (reqSeq !== prescreenSeqRef.current) return;
      setPrescreenError({
        text: err instanceof Error ? err.message : "加载演示草稿失败，请检查后端连接",
        canRetry: true,
      });
    } finally {
      if (reqSeq === prescreenSeqRef.current) {
        setPrescreenPending(null);
      }
    }
  }, [bumpDraftVersion]);

  // 入口 C：上传 BOM / 原理图档（离线降级或无有效器件时保留原草稿，确保来源与列表同源）
  const runPrescreenFile = useCallback(
    async (file: File, page = 1) => {
      singleSchemaSeqRef.current += 1;
      const reqSeq = ++prescreenSeqRef.current;

      setSingleSchemaBusy(false);
      setPrescreenPending("upload");
      setPrescreenError(null);
      setNotice(null);

      retryPrescreenRef.current = () => {
        void runPrescreenFile(file, page);
      };

      try {
        const res = await prescreenFile(file, page);
        if (reqSeq !== prescreenSeqRef.current) return;

        if (res.pdf_total_pages && res.pdf_page_scanned) {
          setLastPdfFile(file);
          setPdfPageInfo({ current: res.pdf_page_scanned, total: res.pdf_total_pages });
        } else {
          setLastPdfFile(null);
          setPdfPageInfo(null);
        }

        if (res.prescreen_mode === "offline_fallback" || res.detected_items.length === 0) {
          setPrescreenError({
            text: `${file.name}：${res.message}（当前草稿来源与器件列表保持不变）`,
            canRetry: true,
          });
          return;
        }

        // 原子切换到新文件草稿并失效旧快照
        bumpDraftVersion();
        const mapped = dtoToWorkingItems(res.detected_items);
        setSourceKind("upload");
        setSourceLabel(file.name);
        setFilteredPassiveCount(res.filtered_passive_count ?? 0);
        setItems(mapped);
        setActiveUid(mapped[0]?.uid ?? "");

        if (res.input_errors_count && res.input_errors_count > 0) {
          setNotice({
            tone: "warn",
            text: `${res.message}（检测到 ${res.input_errors_count} 项数量/格式异常，可在下一步修正）`,
          });
        }
      } catch (err) {
        if (reqSeq !== prescreenSeqRef.current) return;
        setPrescreenError({
          text: err instanceof Error ? `${file.name} 解析失败：${err.message}` : "粗筛解析失败",
          canRetry: true,
        });
      } finally {
        if (reqSeq === prescreenSeqRef.current) {
          setPrescreenPending(null);
        }
      }
    },
    [bumpDraftVersion]
  );

  const handleUploadPrescreenFile = useCallback(
    (file: File) => {
      void runPrescreenFile(file, 1);
    },
    [runPrescreenFile]
  );

  const handleChangePdfPrescreenPage = useCallback(
    (page: number) => {
      if (lastPdfFile) {
        void runPrescreenFile(lastPdfFile, page);
      }
    },
    [lastPdfFile, runPrescreenFile]
  );

  const handleRetryPrescreen = useCallback(() => {
    retryPrescreenRef.current?.();
  }, []);

  // ===== 草稿编辑动作（每次编辑均递增 draftVersion 并废止旧快照与在途审查） =====
  const handleToggleItemChecked = useCallback(
    (uid: string) => {
      bumpDraftVersion();
      setItems((prev) =>
        prev.map((it) =>
          it.uid === uid && !it.is_already_domestic ? { ...it, selected: !it.selected } : it
        )
      );
    },
    [bumpDraftVersion]
  );

  const handleToggleAllChecked = useCallback(
    (checked: boolean) => {
      bumpDraftVersion();
      setItems((prev) =>
        prev.map((it) => (it.is_already_domestic ? { ...it, selected: false } : { ...it, selected: checked }))
      );
    },
    [bumpDraftVersion]
  );

  const handleUpdateField = useCallback(
    (uid: string, key: string, value: string) => {
      bumpDraftVersion();
      setItems((prev) =>
        prev.map((it) => {
          if (it.uid !== uid) return it;
          const nextSub = { ...it.subcircuit, [key]: value === "" ? null : value };
          const nextErrors = revalidateConditionErrors(it.input_errors, nextSub, key);
          return {
            ...it,
            subcircuit: nextSub,
            input_errors: nextErrors,
            fieldMeta: {
              ...it.fieldMeta,
              [key]: {
                source: value === "" ? "missing" : "manual",
                confidence: value === "" ? "low" : "high",
              },
            },
          };
        })
      );
    },
    [bumpDraftVersion]
  );

  const handleUpdateQuantity = useCallback(
    (uid: string, rawText: string) => {
      bumpDraftVersion();
      const trimmed = rawText.trim();
      const isPosInt = /^\+?0*[1-9]\d*$/.test(trimmed);
      setItems((prev) =>
        prev.map((it) => {
          if (it.uid !== uid) return it;
          const otherErrors = (it.input_errors ?? []).filter(
            (err) => !err.includes("Quantity") && !err.includes("数量")
          );
          if (isPosInt) {
            const parsed = Number(trimmed);
            if (parsed >= 1 && parsed <= 1_000_000) {
              return {
                ...it,
                quantity: parsed,
                raw_quantity: String(parsed),
                input_errors: otherErrors,
              };
            }
          }
          return {
            ...it,
            raw_quantity: rawText,
            input_errors: [
              ...otherErrors,
              `数量 Quantity='${rawText}' 必须为正整数（禁止小数或非正数）`,
            ],
          };
        })
      );
    },
    [bumpDraftVersion]
  );

  const handleFillTypicalConditions = useCallback(() => {
    bumpDraftVersion();
    let filledCount = 0;
    setItems((prev) =>
      prev.map((it) => {
        const defs = it.typical_defaults;
        if (!defs) return it;
        const nextSub = { ...it.subcircuit };
        const nextMeta = { ...it.fieldMeta };
        let changed = false;
        let nextErrors = it.input_errors ?? [];
        for (const f of it.condition_schema) {
          const cur = nextSub[f.key];
          const isEmpty = cur === null || cur === undefined || String(cur).trim() === "";
          if (isEmpty && defs[f.key] !== undefined) {
            nextSub[f.key] = defs[f.key];
            nextMeta[f.key] = { source: "default", confidence: "medium" };
            nextErrors = revalidateConditionErrors(nextErrors, nextSub, f.key);
            filledCount += 1;
            changed = true;
          }
        }
        return changed
          ? { ...it, subcircuit: nextSub, fieldMeta: nextMeta, input_errors: nextErrors }
          : it;
      })
    );
    if (filledCount > 0) {
      setNotice({
        tone: "info",
        text: `已按芯片品类自动补全 ${filledCount} 项典型工况假设值，请核对后提交预审。`,
      });
    }
  }, [bumpDraftVersion]);

  const handlePackagePolicyChange = useCallback(
    (p: PackagePolicy) => {
      bumpDraftVersion();
      setPackagePolicy(p);
    },
    [bumpDraftVersion]
  );

  const handleTogglePreferredPackage = useCallback(
    (pkg: string) => {
      bumpDraftVersion();
      const key = pkg.toUpperCase();
      setPreferredPackages((prev) => {
        const next = new Set(prev);
        if (next.has(key)) next.delete(key);
        else next.add(key);
        return next;
      });
    },
    [bumpDraftVersion]
  );

  const handleFilterModeChange = useCallback(
    (m: PackageFilterMode) => {
      bumpDraftVersion();
      setFilterMode(m);
    },
    [bumpDraftVersion]
  );

  const handleModToleranceChange = useCallback(
    (t: ModTolerance) => {
      bumpDraftVersion();
      setModTolerance(t);
    },
    [bumpDraftVersion]
  );

  // ===== 阶段 2 提交确定性预审 =====
  const handleRunAudit = useCallback(async () => {
    if (prescreenBusy || singleSchemaBusy || auditBusy) return;
    const targets = sourceKind === "single" ? items : items.filter((i) => i.selected);
    if (targets.length === 0) return;

    const reqSeq = ++auditSeqRef.current;
    const submittedDraftVersion = draftVersionRef.current;
    const submittedSource = sourceLabel || "未命名草稿";
    const focusUid = activeUid;

    setAuditBusy(true);
    setAuditError(null);
    setNotice(null);

    try {
      const res = await runConfirmedAudit({
        items: targets.map((it) => ({
          item_uid: it.uid,
          designator: it.designator,
          mpn: it.mpn,
          lcsc_code: it.lcsc_code || "",
          package: it.package,
          quantity: it.quantity,
          raw_quantity: it.raw_quantity ?? null,
          input_errors: it.input_errors ?? [],
          subcircuit: it.subcircuit,
        })),
        mod_tolerance: modTolerance,
        package_preference: {
          policy: packagePolicy,
          preferred_packages: Array.from(preferredPackages),
          filter_mode: filterMode,
        },
        source_name: submittedSource,
      });

      // 双重竞态校验：序号与草稿版本必须与当前完全一致，否则丢弃过期回包
      if (
        reqSeq !== auditSeqRef.current ||
        submittedDraftVersion !== draftVersionRef.current
      ) {
        return;
      }

      // 结果、证据定位与交付页在同一次渲染提交，避免先切页再填内容。
      setAuditSnapshot({ draftVersion: submittedDraftVersion, response: res });
      const matchEntry =
        res.items.find((e) => (e.item_uid || e.bom_item.item_uid) === focusUid) ??
        res.items.find((e) => Boolean(e.best_candidate)) ??
        res.items[0];
      const nextUid = matchEntry
        ? matchEntry.item_uid ||
          matchEntry.bom_item.item_uid ||
          `${matchEntry.bom_item.designator}-${matchEntry.bom_item.mpn}`
        : "";
      const best = matchEntry?.best_candidate ?? matchEntry?.all_candidates[0] ?? null;

      setDeliveryActiveUid(nextUid);
      setSelectedCandMpn(best?.cand_mpn ?? null);
      setActiveRuleId(null);
      setEvidenceFocus(buildDefaultEvidence(best));

      if (res.input_errors_summary && res.input_errors_summary.length > 0) {
        const detail = res.input_errors_summary
          .map(
            (item) =>
              `第${item.row_number ?? "?"}行 ${item.designator}(${item.mpn}): ${item.errors.join("；")}`
          )
          .join(" | ");
        setNotice({
          tone: "warn",
          text: `检测到 ${res.input_errors_summary.length} 项输入参数解析异常（已阻断自动采纳）：${detail}`,
        });
      }

      if (stageRef.current === 2) navigateToStage(3);
      fetchHealth().then(setHealth).catch(() => undefined);
    } catch (err) {
      if (reqSeq !== auditSeqRef.current) return;
      setAuditError(err instanceof Error ? err.message : "确定性预审执行失败");
    } finally {
      if (reqSeq === auditSeqRef.current) {
        setAuditBusy(false);
      }
    }
  }, [
    activeUid,
    auditBusy,
    filterMode,
    items,
    modTolerance,
    navigateToStage,
    packagePolicy,
    preferredPackages,
    prescreenBusy,
    singleSchemaBusy,
    sourceKind,
    sourceLabel,
  ]);

  const handleDeepVerifyLive = useCallback(
    async (entry: AuditEntry, cand: CandidateEvaluation) => {
      if (deepVerifyBusy) return;
      const reqSeq = ++deepVerifySeqRef.current;
      const reqDraftVersion = draftVersionRef.current;
      const reqAuditId = auditSnapshotRef.current?.response.audit_id;
      const entryUid =
        entry.item_uid || entry.bom_item.item_uid || `${entry.bom_item.designator}-${entry.bom_item.mpn}`;
      const reqCandMpn = cand.cand_mpn;

      setDeepVerifyBusy(true);
      setNotice({
        tone: "info",
        text: `正在从立创官方 CDN 拉取 ${cand.orig_mpn} 与 ${cand.cand_mpn} 规格书并执行多模态解析与 CA-ZDSA 重算...`,
      });
      try {
        const matchedWorking = items.find((i) => i.uid === entryUid);
        const subcircuit: Record<string, string | number | null> = matchedWorking?.subcircuit
          ? { ...matchedWorking.subcircuit }
          : {
              design_vin_max: entry.bom_item.design_vin_max ?? null,
              vout_target: entry.bom_item.vout_target ?? null,
              iload_a: entry.bom_item.iload_a ?? null,
              rtop_kohm: entry.bom_item.rtop_kohm ?? null,
              rbot_kohm: entry.bom_item.rbot_kohm ?? null,
              tamb_c: entry.bom_item.tamb_c ?? null,
              en_net: entry.bom_item.en_net ?? null,
              cout_type: entry.bom_item.cout_type ?? null,
            };

        const engineerKey =
          typeof window !== "undefined"
            ? window.localStorage.getItem("chipswap_engineer_key") || ""
            : "";

        const res = await deepVerifyLivePair(
          {
            orig_mpn: cand.orig_mpn,
            orig_pdf_url: cand.orig_pdf_url || "",
            orig_price_cny: cand.orig_price_cny,
            orig_package: cand.orig_package,
            orig_category: cand.category,
            cand_mpn: cand.cand_mpn,
            cand_pdf_url: cand.cand_pdf_url || "",
            cand_price_cny: cand.cand_price_cny,
            cand_package: cand.cand_package,
            cand_category: cand.category,
            subcircuit,
            package_preference: {
              policy: packagePolicy,
              preferred_packages: Array.from(preferredPackages),
              filter_mode: filterMode,
            },
            audit_id: reqAuditId,
            item_uid: entryUid,
            auto_verify: Boolean(engineerKey),
          },
          engineerKey
        );

        // P1-04：双重竞态校验——序号、草稿版本与审查 ID 均须匹配当前活跃快照，否则丢弃过期响应
        if (
          reqSeq !== deepVerifySeqRef.current ||
          reqDraftVersion !== draftVersionRef.current ||
          auditSnapshotRef.current?.response.audit_id !== reqAuditId
        ) {
          return;
        }

        const upgraded = res.evaluation;
        if (res.persisted_audit && res.updated_audit) {
          // P1-01：直接使用服务端事务重算后的完整权威审查结果，保证明细、采纳、汇总与 Excel 完全一致
          const authoritative = res.updated_audit;
          setAuditSnapshot((prev) => {
            if (!prev || prev.draftVersion !== reqDraftVersion || prev.response.audit_id !== reqAuditId) {
              return prev;
            }
            return {
              draftVersion: prev.draftVersion,
              response: authoritative,
            };
          });
        } else {
          setAuditSnapshot((prev) => {
            if (!prev || prev.draftVersion !== reqDraftVersion || prev.response.audit_id !== reqAuditId) {
              return prev;
            }
            const nextItems = prev.response.items.map((it) => {
              const itUid = it.item_uid || it.bom_item.item_uid || `${it.bom_item.designator}-${it.bom_item.mpn}`;
              if (itUid !== entryUid) return it;
              const nextCands = it.all_candidates.map((c) =>
                c.cand_mpn === reqCandMpn ? upgraded : c
              );
              const nextBest =
                it.best_candidate?.cand_mpn === reqCandMpn
                  ? upgraded
                  : it.best_candidate ?? upgraded;
              return {
                ...it,
                all_candidates: nextCands,
                best_candidate: nextBest,
                best_status: nextBest ? nextBest.status : it.best_status,
              };
            });
            return {
              ...prev,
              response: {
                ...prev.response,
                items: nextItems,
              },
            };
          });
        }

        // P1-04：仅当用户仍停留在发起核验的同一器件和同一候选时，才更新证据焦点，避免覆盖当前查看的器件/候选
        if (
          deliveryActiveUidRef.current === entryUid &&
          selectedCandMpnRef.current === reqCandMpn
        ) {
          setSelectedCandMpn(upgraded.cand_mpn);
          setActiveRuleId(null);
          setEvidenceFocus(buildDefaultEvidence(upgraded));
        }

        void refreshMeta();
        setNotice({
          tone: res.persist_skipped_reason ? "warn" : "info",
          text: res.persist_skipped_reason
            ? `已完成 ${upgraded.orig_mpn} ↔ ${upgraded.cand_mpn} 深度核验（状态：${upgraded.status}），但${res.persist_skipped_reason}。`
            : `已完成 ${upgraded.orig_mpn} ↔ ${upgraded.cand_mpn} 官方 PDF 深度解析与 CA-ZDSA 重算（状态：${upgraded.status}，已载入原文页码高亮）。`,
        });
      } catch (err) {
        if (reqSeq !== deepVerifySeqRef.current) return;
        setNotice({
          tone: "warn",
          text: err instanceof Error ? `官方 PDF 深度核验失败：${err.message}` : "官方 PDF 深度核验失败",
        });
      } finally {
        if (reqSeq === deepVerifySeqRef.current) {
          setDeepVerifyBusy(false);
        }
      }
    },
    [deepVerifyBusy, filterMode, items, packagePolicy, preferredPackages, refreshMeta]
  );

  // ===== 阶段 3 交付查看交互 =====
  const activeDeliveryEntry = useMemo(() => {
    if (!hasValidSnapshot || !auditSnapshot) return null;
    const list = auditSnapshot.response.items;
    if (list.length === 0) return null;
    return (
      list.find(
        (e) =>
          (e.item_uid || e.bom_item.item_uid || `${e.bom_item.designator}-${e.bom_item.mpn}`) ===
          deliveryActiveUid
      ) ?? list[0]
    );
  }, [auditSnapshot, deliveryActiveUid, hasValidSnapshot]);

  const selectedCandidate = useMemo(() => {
    if (!activeDeliveryEntry) return null;
    if (selectedCandMpn) {
      const found = activeDeliveryEntry.all_candidates.find(
        (c) => c.cand_mpn === selectedCandMpn
      );
      if (found) return found;
    }
    return activeDeliveryEntry.best_candidate ?? activeDeliveryEntry.all_candidates[0] ?? null;
  }, [activeDeliveryEntry, selectedCandMpn]);

  const handleSelectDeliveryEntry = useCallback(
    (uid: string) => {
      if (!auditSnapshot || uid === deliveryActiveUid) return;
      const entry = auditSnapshot.response.items.find(
        (e) =>
          (e.item_uid || e.bom_item.item_uid || `${e.bom_item.designator}-${e.bom_item.mpn}`) === uid
      );
      if (!entry) return;
      const best = entry.best_candidate ?? entry.all_candidates[0] ?? null;
      setDeliveryActiveUid(uid);
      setSelectedCandMpn(best?.cand_mpn ?? null);
      setActiveRuleId(null);
      setEvidenceFocus(buildDefaultEvidence(best));
    },
    [auditSnapshot, deliveryActiveUid]
  );

  const handleSelectCandidate = useCallback(
    (candMpn: string) => {
      if (candMpn === selectedCandidate?.cand_mpn) return;
      const found = activeDeliveryEntry?.all_candidates.find((c) => c.cand_mpn === candMpn);
      if (!found) return;
      setSelectedCandMpn(candMpn);
      setActiveRuleId(null);
      setEvidenceFocus(buildDefaultEvidence(found));
    },
    [activeDeliveryEntry, selectedCandidate?.cand_mpn]
  );

  const handleLocateEvidence = useCallback((ruleId: string | null, focus: PdfEvidenceFocus) => {
    setActiveRuleId(ruleId);
    setEvidenceFocus(focus);
  }, []);

  const handleEvidencePageChange = useCallback((page: number) => {
    setEvidenceFocus((prev) =>
      prev
        ? {
            ...prev,
            page,
            keyword: "",
            title: `自由浏览 · 第 ${page} 页`,
            valueText: "",
            snippet: "",
            paramKey: undefined,
            pinNumber: undefined,
          }
        : prev
    );
  }, []);

  const handleEvidenceSideSwitch = useCallback(
    (side: "cand" | "orig") => {
      if (!selectedCandidate) return;
      setEvidenceFocus((prev) => {
        const targetPdf = side === "orig" ? selectedCandidate.orig_pdf : selectedCandidate.cand_pdf;
        const targetMpn = side === "orig" ? selectedCandidate.orig_mpn : selectedCandidate.cand_mpn;
        if (prev?.paramKey) {
          const pc = selectedCandidate.param_comparisons.find((p) => p.param_key === prev.paramKey);
          if (pc) {
            const sideData = side === "orig" ? pc.orig : pc.cand;
            return {
              pdf: sideData.pdf || targetPdf,
              page: sideData.page || 2,
              keyword: sideData.keyword || sideData.value,
              title: `${targetMpn} · ${pc.param_key}`,
              valueText: sideData.value,
              snippet: sideData.snippet,
              side,
              paramKey: pc.param_key,
            };
          }
        }
        if (prev?.pinNumber) {
          const pin = selectedCandidate.pin_comparisons.find(
            (p) => p.pin_number === prev.pinNumber
          );
          if (pin) {
            return {
              pdf: targetPdf,
              page: side === "orig" ? (pin.orig_page || 3) : (pin.cand_page || 3),
              keyword: side === "orig" ? pin.orig_name : pin.cand_name,
              title: `${targetMpn} · Pin ${pin.pin_number}`,
              valueText:
                side === "orig"
                  ? `${pin.orig_name} (${pin.orig_role})`
                  : `${pin.cand_name} (${pin.cand_role})`,
              snippet: prev.snippet,
              side,
              pinNumber: pin.pin_number,
            };
          }
        }
        return {
          pdf: targetPdf,
          page: 2,
          keyword: "",
          title: `${targetMpn} 规格摘要`,
          valueText:
            side === "orig"
              ? `${selectedCandidate.orig_package} · ¥${selectedCandidate.orig_price_cny.toFixed(2)}`
              : `${selectedCandidate.cand_package} · ¥${selectedCandidate.cand_price_cny.toFixed(2)}`,
          snippet: selectedCandidate.engineering_advice,
          side,
        };
      });
    },
    [selectedCandidate]
  );

  const handleToggleBenchItem = useCallback((id: string) => {
    setCheckedBenchIds((prev) => {
      const next = new Set(prev);
      if (next.has(id)) next.delete(id);
      else next.add(id);
      return next;
    });
  }, []);

  // 从芯片库抽屉跳转单颗选型：关闭抽屉，回到阶段 1 并加载该器件 Schema
  const handleJumpToSingle = useCallback(
    (mpn: string) => {
      closeDrawer();
      navigateToStage(1);
      void loadSingleMpnSchema(mpn);
    },
    [closeDrawer, loadSingleMpnSchema, navigateToStage]
  );

  // 阶段 1 点「确认器件，下一步」：确保 activeUid 指向已选器件
  const handleProceedToConfirm = useCallback(() => {
    if (!canEnterStep2) return;
    if (!selectedItems.some((i) => i.uid === activeUid)) {
      setActiveUid(selectedItems[0]?.uid ?? "");
    }
    navigateToStage(2);
  }, [activeUid, canEnterStep2, navigateToStage, selectedItems]);

  return (
    <div>
      <TopBar
        health={health}
        onOpenLibrary={() => openDrawer("library")}
        onOpenIngest={() => openDrawer("ingest")}
      />

      <main className="page-shell">
        <StepHeader
          currentStep={stage}
          canEnterStep2={canEnterStep2}
          canEnterStep3={canEnterStep3}
          onNavigateStep={handleNavigateStep}
          canExport={canExport}
          auditId={hasValidSnapshot && auditSnapshot ? auditSnapshot.response.audit_id : null}
        />

        {notice ? (
          <div className={`notice-strip ${notice.tone === "info" ? "" : notice.tone}`}>
            <span>{notice.text}</span>
            <button type="button" className="locate-btn" onClick={() => setNotice(null)}>
              关闭
            </button>
          </div>
        ) : null}

        <div className="stage-viewport">
          <div ref={stageFadeRef} className="stage-fade" aria-hidden="true" />
          {stage === 1 ? (
            <PrescreenStage
              sourceKind={sourceKind}
              sourceLabel={sourceLabel}
              filteredPassiveCount={filteredPassiveCount}
              importedComponents={importedComponents}
              selectedSingleMpn={selectedSingleMpn}
              onSelectSingleMpn={loadSingleMpnSchema}
              onLoadDemoPrescreen={handleLoadDemoPrescreen}
              onUploadPrescreenFile={handleUploadPrescreenFile}
              pdfPageInfo={pdfPageInfo}
              onChangePdfPrescreenPage={handleChangePdfPrescreenPage}
              items={items}
              onToggleItemChecked={handleToggleItemChecked}
              onToggleAllChecked={handleToggleAllChecked}
              prescreenPending={prescreenPending}
              singleSchemaBusy={singleSchemaBusy}
              stageError={prescreenError}
              onRetryStageAction={handleRetryPrescreen}
              onProceedToConfirm={handleProceedToConfirm}
            />
          ) : stage === 2 ? (
            <ConfirmStage
              sourceKind={sourceKind}
              items={confirmableItems}
              activeUid={activeUid}
              onSelectItem={setActiveUid}
              onToggleItemChecked={handleToggleItemChecked}
              onUpdateField={handleUpdateField}
              onUpdateQuantity={handleUpdateQuantity}
              onFillTypicalConditions={handleFillTypicalConditions}
              availablePackages={availablePackages}
              packagePolicy={packagePolicy}
              onPackagePolicyChange={handlePackagePolicyChange}
              preferredPackages={preferredPackages}
              onTogglePreferredPackage={handleTogglePreferredPackage}
              filterMode={filterMode}
              onFilterModeChange={handleFilterModeChange}
              modTolerance={modTolerance}
              onModToleranceChange={handleModToleranceChange}
              prescreenBusy={prescreenBusy}
              singleSchemaBusy={singleSchemaBusy}
              auditBusy={auditBusy}
              auditError={auditError}
              hasValidSnapshot={hasValidSnapshot}
              onBackToPrescreen={() => navigateToStage(1)}
              onReturnToDelivery={() => {
                if (hasValidSnapshot) navigateToStage(3);
              }}
              onRunAudit={handleRunAudit}
            />
          ) : hasValidSnapshot && auditSnapshot ? (
            <DeliveryStage
              auditSummary={auditSnapshot.response}
              sourceLabel={sourceLabel}
              activeUid={
                activeDeliveryEntry
                  ? activeDeliveryEntry.item_uid ||
                    activeDeliveryEntry.bom_item.item_uid ||
                    `${activeDeliveryEntry.bom_item.designator}-${activeDeliveryEntry.bom_item.mpn}`
                  : deliveryActiveUid
              }
              onSelectEntryUid={handleSelectDeliveryEntry}
              activeEntry={activeDeliveryEntry}
              selectedCandidate={selectedCandidate}
              onSelectCandidate={handleSelectCandidate}
              modTolerance={modTolerance}
              activeRuleId={activeRuleId}
              onLocateEvidence={handleLocateEvidence}
              evidenceFocus={evidenceFocus}
              onChangeEvidencePage={handleEvidencePageChange}
              onSwitchEvidenceSide={handleEvidenceSideSwitch}
              checkedBenchIds={checkedBenchIds}
              onToggleBenchItem={handleToggleBenchItem}
              onDeepVerifyLive={handleDeepVerifyLive}
              deepVerifyBusy={deepVerifyBusy}
              onBackToConfirm={() => navigateToStage(2)}
            />
          ) : null}
        </div>
      </main>

      {drawer !== "none" ? (
        <div
          className={`drawer-backdrop${drawerClosing ? " is-closing" : ""}`}
          role="dialog"
          aria-modal="true"
          onClick={closeDrawer}
        >
          <div
            className={`drawer-sheet${drawerClosing ? " is-closing" : ""}`}
            onClick={(e) => e.stopPropagation()}
          >
            <div className="drawer-header">
              <h2 className="panel-title">
                {drawer === "library" ? "RDS 芯片知识库" : "多模态 PDF 解析入库"}
              </h2>
              <button
                type="button"
                className="btn"
                aria-label="关闭抽屉"
                onClick={closeDrawer}
              >
                <XIcon size={13} /> 关闭
              </button>
            </div>
            <div className="drawer-body">
              <Suspense
                fallback={<div className="skeleton-pulse" style={{ height: 280, borderRadius: 12 }} />}
              >
                {drawer === "library" ? (
                  <ComponentLibraryTab
                    components={components}
                    onRefresh={refreshMeta}
                    onJumpToSingle={handleJumpToSingle}
                  />
                ) : (
                  <PdfIngestTab onIngestSuccess={refreshMeta} />
                )}
              </Suspense>
            </div>
          </div>
        </div>
      ) : null}
    </div>
  );
}
