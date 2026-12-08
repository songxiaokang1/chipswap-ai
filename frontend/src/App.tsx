import {
  lazy,
  startTransition,
  Suspense,
  useCallback,
  useEffect,
  useMemo,
  useState,
} from "react";
import {
  fetchComponents,
  fetchConditionSchema,
  fetchHealth,
  prescreenDemo,
  prescreenFile,
  runConfirmedAudit,
} from "./api";
import { AuditResultPanel } from "./components/AuditResultPanel";
import { ConditionPanel } from "./components/ConditionPanel";
import { EvidencePanel } from "./components/EvidencePanel";
import { XIcon } from "./components/Icons";
import { StepHeader } from "./components/StepHeader";
import { TopBar } from "./components/TopBar";
import type {
  AvailablePackages,
  CandidateEvaluation,
  ComponentRecord,
  ConfirmedAuditResponse,
  EntryMode,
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
      lcsc_code: d.lcsc_code || "",
      catalog_source: d.catalog_source,
      matched_live: d.matched_live,
      typical_defaults: d.typical_defaults,
      package: d.package,
      quantity: d.quantity,
      matched_in_db: d.matched_in_db,
      matched_category: d.matched_category,
      selected: d.selected_by_default,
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
  const [drawer, setDrawer] = useState<DrawerMode>("none");
  const [health, setHealth] = useState<HealthResponse | null>(null);
  const [components, setComponents] = useState<ComponentRecord[]>([]);
  const [availablePackages, setAvailablePackages] = useState<AvailablePackages>(EMPTY_PACKAGES);

  const [entryMode, setEntryMode] = useState<EntryMode>("prescreen");
  const [sourceLabel, setSourceLabel] = useState("工业控制板演示 BOM");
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

  const [prescreenBusy, setPrescreenBusy] = useState(false);
  const [auditBusy, setAuditBusy] = useState(false);
  const [workflowStep, setWorkflowStep] = useState<1 | 2 | 3>(1);
  const [notice, setNotice] = useState<{ tone: "info" | "warn" | "error"; text: string } | null>(
    null
  );

  const [auditResult, setAuditResult] = useState<ConfirmedAuditResponse | null>(null);
  const [selectedCandMpn, setSelectedCandMpn] = useState<string | null>(null);
  const [activeRuleId, setActiveRuleId] = useState<string | null>(null);
  const [evidenceFocus, setEvidenceFocus] = useState<PdfEvidenceFocus | null>(null);
  const [checkedBenchIds, setCheckedBenchIds] = useState<Set<string>>(() => new Set());

  const importedComponents = useMemo(
    () => components.filter((c) => c.origin_type === "imported"),
    [components]
  );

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

  const executeAudit = useCallback(
    async (
      targetItems: WorkingItem[],
      tol: ModTolerance,
      policy: PackagePolicy,
      prefSet: Set<string>,
      fMode: PackageFilterMode,
      srcName: string,
      focusMpn?: string
    ) => {
      if (targetItems.length === 0) return;
      setAuditBusy(true);
      setNotice(null);
      try {
        const res = await runConfirmedAudit({
          items: targetItems.map((it) => ({
            designator: it.designator,
            mpn: it.mpn,
            lcsc_code: it.lcsc_code || "",
            package: it.package,
            quantity: it.quantity,
            subcircuit: it.subcircuit,
          })),
          mod_tolerance: tol,
          package_preference: {
            policy,
            preferred_packages: Array.from(prefSet),
            filter_mode: fMode,
          },
          source_name: srcName,
        });
        startTransition(() => {
          setAuditResult(res);
          setWorkflowStep(3);
          const matchEntry =
            (focusMpn
              ? res.items.find(
                  (e) => e.bom_item.mpn === focusMpn && (e.best_candidate || e.best_status === "GREEN")
                )
              : null) ??
            res.items.find((e) => e.best_candidate && e.best_status === "GREEN") ??
            res.items.find((e) => Boolean(e.best_candidate)) ??
            res.items[0];
          if (matchEntry) {
            const matchedWorking = targetItems.find(
              (t) =>
                t.designator === matchEntry.bom_item.designator && t.mpn === matchEntry.bom_item.mpn
            );
            if (matchedWorking) setActiveUid(matchedWorking.uid);
          }
          const best = matchEntry?.best_candidate ?? null;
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
        });
        fetchHealth().then(setHealth).catch(() => undefined);
      } catch (err) {
        setNotice({
          tone: "error",
          text: err instanceof Error ? err.message : "确定性预审执行失败",
        });
      } finally {
        setAuditBusy(false);
      }
    },
    []
  );

  useEffect(() => {
    let alive = true;
    (async () => {
      setPrescreenBusy(true);
      try {
        const [h, comps, schema, demoPre] = await Promise.all([
          fetchHealth(),
          fetchComponents(),
          fetchConditionSchema(),
          prescreenDemo(),
        ]);
        if (!alive) return;
        setHealth(h);
        setComponents(comps);
        setAvailablePackages(schema.available_packages);
        const mapped = dtoToWorkingItems(demoPre.detected_items);
        setItems(mapped);
        const u2 = mapped.find((m) => m.mpn === "MP2359DJ-LF-Z") ?? mapped[0];
        if (u2) setActiveUid(u2.uid);
        await executeAudit(
          mapped.filter((m) => m.selected),
          "L1",
          "strict_same",
          new Set(["SOT-23-6", "SOIC-8"]),
          "soft_boost",
          "demo_industrial_controller_bom.csv",
          u2?.mpn
        );
      } catch (err) {
        if (!alive) return;
        setNotice({
          tone: "error",
          text: err instanceof Error ? err.message : "初始化连接后端失败，请确认服务已启动",
        });
      } finally {
        if (alive) setPrescreenBusy(false);
      }
    })();
    return () => {
      alive = false;
    };
  }, [executeAudit]);

  // ESC 关闭右侧玻璃抽屉
  useEffect(() => {
    if (drawer === "none") return;
    const onKey = (e: KeyboardEvent) => {
      if (e.key === "Escape") setDrawer("none");
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [drawer]);

  const loadSingleMpnSchema = useCallback(async (mpn: string) => {
    setSelectedSingleMpn(mpn);
    setSourceLabel(`单颗精准选型 · ${mpn}`);
    try {
      const schemaRes = await fetchConditionSchema({ mpn });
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
      const singleItem: WorkingItem = {
        uid: `single-${mpn}`,
        designator: "U1",
        mpn: schemaRes.component?.mpn ?? mpn,
        package: schemaRes.component?.package ?? "",
        quantity: 1,
        matched_in_db: Boolean(schemaRes.component),
        matched_category: schemaRes.category,
        selected: true,
        subcircuit,
        fieldMeta,
        condition_schema: fields,
      };
      setItems([singleItem]);
      setActiveUid(singleItem.uid);
    } catch (err) {
      setNotice({
        tone: "error",
        text: err instanceof Error ? err.message : "加载器件工况 Schema 失败",
      });
    }
  }, []);

  const handleLoadDemoPrescreen = useCallback(async () => {
    setPrescreenBusy(true);
    setNotice(null);
    try {
      const res = await prescreenDemo();
      const mapped = dtoToWorkingItems(res.detected_items);
      setEntryMode("prescreen");
      setSourceLabel("工业控制板演示 BOM");
      setItems(mapped);
      setLastPdfFile(null);
      setPdfPageInfo(null);
      const u2 = mapped.find((m) => m.mpn === "MP2359DJ-LF-Z") ?? mapped[0];
      if (u2) setActiveUid(u2.uid);
    } catch (err) {
      setNotice({
        tone: "error",
        text: err instanceof Error ? err.message : "加载演示预筛失败",
      });
    } finally {
      setPrescreenBusy(false);
    }
  }, []);

  const handleEntryModeChange = useCallback(
    (mode: EntryMode) => {
      setEntryMode(mode);
      setNotice(null);
      if (mode === "single") {
        loadSingleMpnSchema(selectedSingleMpn);
      } else if (items.length <= 1) {
        handleLoadDemoPrescreen();
      }
    },
    [handleLoadDemoPrescreen, items.length, loadSingleMpnSchema, selectedSingleMpn]
  );

  const runPrescreenFile = useCallback(async (file: File, page = 1) => {
    setPrescreenBusy(true);
    setWorkflowStep(1);
    setAuditResult(null);
    setSelectedCandMpn(null);
    setEvidenceFocus(null);
    setNotice(null);
    try {
      const res = await prescreenFile(file, page);
      setSourceLabel(file.name);
      if (res.pdf_total_pages && res.pdf_page_scanned) {
        setLastPdfFile(file);
        setPdfPageInfo({ current: res.pdf_page_scanned, total: res.pdf_total_pages });
      } else {
        setLastPdfFile(null);
        setPdfPageInfo(null);
      }
      if (res.prescreen_mode === "offline_fallback" || res.detected_items.length === 0) {
        setNotice({ tone: "warn", text: res.message });
        return;
      }
      const mapped = dtoToWorkingItems(res.detected_items);
      setItems(mapped);
      if (mapped[0]) setActiveUid(mapped[0].uid);
      setWorkflowStep(2);
      setNotice({ tone: "info", text: res.message });
    } catch (err) {
      setNotice({
        tone: "error",
        text: err instanceof Error ? err.message : "粗筛解析失败",
      });
    } finally {
      setPrescreenBusy(false);
    }
  }, []);

  const handleUploadPrescreenFile = useCallback(
    (file: File) => {
      runPrescreenFile(file, 1);
    },
    [runPrescreenFile]
  );

  const handleChangePdfPrescreenPage = useCallback(
    (page: number) => {
      if (lastPdfFile) {
        runPrescreenFile(lastPdfFile, page);
      }
    },
    [lastPdfFile, runPrescreenFile]
  );

  const handleUpdateField = useCallback((uid: string, key: string, value: string) => {
    setWorkflowStep(2);
    setItems((prev) =>
      prev.map((it) => {
        if (it.uid !== uid) return it;
        return {
          ...it,
          subcircuit: { ...it.subcircuit, [key]: value === "" ? null : value },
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
  }, []);

  const handleToggleItemChecked = useCallback((uid: string) => {
    setWorkflowStep(2);
    setItems((prev) =>
      prev.map((it) => (it.uid === uid ? { ...it, selected: !it.selected } : it))
    );
  }, []);

  const handleTogglePreferredPackage = useCallback((pkg: string) => {
    setWorkflowStep(2);
    const key = pkg.toUpperCase();
    setPreferredPackages((prev) => {
      const next = new Set(prev);
      if (next.has(key)) next.delete(key);
      else next.add(key);
      return next;
    });
  }, []);

  const activeItem = useMemo(
    () => items.find((i) => i.uid === activeUid) ?? items[0] ?? null,
    [items, activeUid]
  );

  const activeAuditEntry = useMemo(() => {
    if (!auditResult || auditResult.items.length === 0) return null;
    if (!activeItem) return auditResult.items[0];
    return (
      auditResult.items.find(
        (e) =>
          e.bom_item.designator === activeItem.designator &&
          e.bom_item.mpn === activeItem.mpn
      ) ??
      auditResult.items.find((e) => e.bom_item.mpn === activeItem.mpn) ??
      auditResult.items[0]
    );
  }, [auditResult, activeItem]);

  const selectedCandidate = useMemo(() => {
    if (!activeAuditEntry) return null;
    if (selectedCandMpn) {
      const found = activeAuditEntry.all_candidates.find(
        (c) => c.cand_mpn === selectedCandMpn
      );
      if (found) return found;
    }
    return activeAuditEntry.best_candidate ?? activeAuditEntry.all_candidates[0] ?? null;
  }, [activeAuditEntry, selectedCandMpn]);

  const handleSelectItem = useCallback(
    (uid: string) => {
      startTransition(() => {
        setActiveUid(uid);
        const item = items.find((i) => i.uid === uid);
        if (item && auditResult) {
          const entry =
            auditResult.items.find(
              (e) => e.bom_item.designator === item.designator && e.bom_item.mpn === item.mpn
            ) ?? auditResult.items.find((e) => e.bom_item.mpn === item.mpn);
          const best = entry?.best_candidate ?? null;
          setSelectedCandMpn(best?.cand_mpn ?? null);
          setActiveRuleId(null);
          setEvidenceFocus(buildDefaultEvidence(best));
        }
      });
    },
    [auditResult, items]
  );

  const handleSelectCandidate = useCallback(
    (candMpn: string) => {
      startTransition(() => {
        setSelectedCandMpn(candMpn);
        setActiveRuleId(null);
        const found = activeAuditEntry?.all_candidates.find((c) => c.cand_mpn === candMpn) ?? null;
        setEvidenceFocus(buildDefaultEvidence(found));
      });
    },
    [activeAuditEntry]
  );

  const handleRunAudit = useCallback(() => {
    const targets = entryMode === "single" ? items : items.filter((i) => i.selected);
    executeAudit(
      targets,
      modTolerance,
      packagePolicy,
      preferredPackages,
      filterMode,
      sourceLabel,
      activeItem?.mpn
    );
  }, [
    activeItem?.mpn,
    entryMode,
    executeAudit,
    filterMode,
    items,
    modTolerance,
    packagePolicy,
    preferredPackages,
    sourceLabel,
  ]);

  const handleLocateEvidence = useCallback((ruleId: string | null, focus: PdfEvidenceFocus) => {
    setActiveRuleId(ruleId);
    setEvidenceFocus(focus);
  }, []);

  const handleEvidencePageChange = useCallback((page: number) => {
    setEvidenceFocus((prev) => (prev ? { ...prev, page } : prev));
  }, []);

  const handleEvidenceSideSwitch = useCallback(
    (side: "cand" | "orig") => {
      if (!selectedCandidate) return;
      setEvidenceFocus((prev) => ({
        pdf: side === "orig" ? selectedCandidate.orig_pdf : selectedCandidate.cand_pdf,
        page: prev?.page ?? 2,
        keyword: prev?.keyword ?? "",
        title: `${side === "orig" ? selectedCandidate.orig_mpn : selectedCandidate.cand_mpn} 手册原文`,
        valueText: prev?.valueText ?? "",
        snippet: prev?.snippet ?? "",
        side,
      }));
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

  const handleFillTypicalConditions = useCallback(() => {
    let filledCount = 0;
    setItems((prev) =>
      prev.map((it) => {
        const defs = it.typical_defaults;
        if (!defs) return it;
        const nextSub = { ...it.subcircuit };
        const nextMeta = { ...it.fieldMeta };
        let changed = false;
        for (const f of it.condition_schema) {
          const cur = nextSub[f.key];
          const isEmpty = cur === null || cur === undefined || String(cur).trim() === "";
          if (isEmpty && defs[f.key] !== undefined) {
            nextSub[f.key] = defs[f.key];
            nextMeta[f.key] = { source: "default", confidence: "medium" };
            filledCount += 1;
            changed = true;
          }
        }
        return changed ? { ...it, subcircuit: nextSub, fieldMeta: nextMeta } : it;
      })
    );
    if (filledCount > 0) {
      setNotice({
        tone: "info",
        text: `已按芯片品类自动补全 ${filledCount} 项典型工况假设值（请结合实际电路核对后执行预审）。`,
      });
    }
  }, []);

  const handleJumpToSingle = useCallback(
    (mpn: string) => {
      setDrawer("none");
      setEntryMode("single");
      loadSingleMpnSchema(mpn);
    },
    [loadSingleMpnSchema]
  );

  return (
    <div>
      <TopBar
        health={health}
        onOpenLibrary={() => setDrawer("library")}
        onOpenIngest={() => setDrawer("ingest")}
      />

      <main className="page-shell">
        <StepHeader
          currentStep={prescreenBusy ? 1 : workflowStep}
          auditId={auditResult?.audit_id ?? null}
        />

        {notice ? (
          <div className={`notice-strip ${notice.tone === "info" ? "" : notice.tone}`}>
            <span>{notice.text}</span>
            <button type="button" className="locate-btn" onClick={() => setNotice(null)}>
              关闭
            </button>
          </div>
        ) : null}

        <div className="workbench-grid">
          <ConditionPanel
            entryMode={entryMode}
            onEntryModeChange={handleEntryModeChange}
            importedComponents={importedComponents}
            selectedSingleMpn={selectedSingleMpn}
            onSelectSingleMpn={loadSingleMpnSchema}
            items={items}
            activeUid={activeItem?.uid ?? ""}
            onSelectItem={handleSelectItem}
            onToggleItemChecked={handleToggleItemChecked}
            onLoadDemoPrescreen={handleLoadDemoPrescreen}
            onUploadPrescreenFile={handleUploadPrescreenFile}
            pdfPageInfo={pdfPageInfo}
            onChangePdfPrescreenPage={handleChangePdfPrescreenPage}
            prescreenBusy={prescreenBusy}
            onUpdateField={handleUpdateField}
            onFillTypicalConditions={handleFillTypicalConditions}
            availablePackages={availablePackages}
            packagePolicy={packagePolicy}
            onPackagePolicyChange={(p) => {
              setWorkflowStep(2);
              setPackagePolicy(p);
            }}
            preferredPackages={preferredPackages}
            onTogglePreferredPackage={handleTogglePreferredPackage}
            filterMode={filterMode}
            onFilterModeChange={(m) => {
              setWorkflowStep(2);
              setFilterMode(m);
            }}
            modTolerance={modTolerance}
            onModToleranceChange={(t) => {
              setWorkflowStep(2);
              setModTolerance(t);
            }}
            onRunAudit={handleRunAudit}
            auditBusy={auditBusy}
          />

          <AuditResultPanel
            auditSummary={auditResult}
            entry={activeAuditEntry}
            selectedCandidate={selectedCandidate}
            onSelectCandidate={handleSelectCandidate}
            modTolerance={modTolerance}
            activeRuleId={activeRuleId}
            onLocateEvidence={handleLocateEvidence}
            loading={auditBusy || prescreenBusy}
          />

          <EvidencePanel
            candidate={selectedCandidate}
            focus={evidenceFocus}
            onChangePage={handleEvidencePageChange}
            onSwitchSide={handleEvidenceSideSwitch}
            checkedBenchIds={checkedBenchIds}
            onToggleBenchItem={handleToggleBenchItem}
          />
        </div>
      </main>

      {drawer !== "none" ? (
        <div
          className="drawer-backdrop"
          role="dialog"
          aria-modal="true"
          onClick={() => setDrawer("none")}
        >
          <div className="drawer-sheet" onClick={(e) => e.stopPropagation()}>
            <div className="drawer-header">
              <h2 className="panel-title">
                {drawer === "library" ? "RDS 芯片知识库" : "多模态 PDF 解析入库"}
              </h2>
              <button
                type="button"
                className="btn"
                aria-label="关闭抽屉"
                onClick={() => setDrawer("none")}
              >
                <XIcon size={13} /> 关闭
              </button>
            </div>
            <div className="drawer-body">
              <Suspense fallback={<div className="skeleton-pulse" style={{ height: 280, borderRadius: 12 }} />}>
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
