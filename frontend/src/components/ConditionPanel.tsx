import { memo, useMemo, useRef } from "react";
import type {
  AvailablePackages,
  ComponentRecord,
  EntryMode,
  ModTolerance,
  PackageFilterMode,
  PackagePolicy,
  WorkingItem,
} from "../types";
import { CheckIcon, SparkleIcon, UploadIcon } from "./Icons";

interface ConditionPanelProps {
  entryMode: EntryMode;
  onEntryModeChange: (mode: EntryMode) => void;
  importedComponents: ComponentRecord[];
  selectedSingleMpn: string;
  onSelectSingleMpn: (mpn: string) => void;
  items: WorkingItem[];
  activeUid: string;
  onSelectItem: (uid: string) => void;
  onToggleItemChecked: (uid: string) => void;
  onLoadDemoPrescreen: () => void;
  onUploadPrescreenFile: (file: File) => void;
  pdfPageInfo: { current: number; total: number } | null;
  onChangePdfPrescreenPage: (page: number) => void;
  prescreenBusy: boolean;
  onUpdateField: (uid: string, key: string, value: string) => void;
  onFillTypicalConditions: () => void;
  availablePackages: AvailablePackages;
  packagePolicy: PackagePolicy;
  onPackagePolicyChange: (policy: PackagePolicy) => void;
  preferredPackages: Set<string>;
  onTogglePreferredPackage: (pkg: string) => void;
  filterMode: PackageFilterMode;
  onFilterModeChange: (mode: PackageFilterMode) => void;
  modTolerance: ModTolerance;
  onModToleranceChange: (tol: ModTolerance) => void;
  onRunAudit: () => void;
  auditBusy: boolean;
}

const POLICY_CHIPS: ReadonlyArray<{ key: PackagePolicy; label: string }> = [
  { key: "strict_same", label: "严格同封装" },
  { key: "compact_smd", label: "紧凑贴片" },
  { key: "easy_solder", label: "易焊接" },
  { key: "custom", label: "自由多选" },
  { key: "any", label: "不限" },
];

const TOLERANCE_OPTIONS: ReadonlyArray<{ key: ModTolerance; label: string }> = [
  { key: "L0", label: "零改板 L0" },
  { key: "L1", label: "改阻容 L1" },
  { key: "L2", label: "改封装 L2" },
];

function shortFieldLabel(key: string, fallback: string): string {
  const map: Record<string, string> = {
    design_vin_max: "Vin",
    vout_target: "Vout",
    iload_a: "Iload",
    rtop_kohm: "Rtop",
    rbot_kohm: "Rbot",
    en_net: "EN",
    inductor_uh: "L",
    cout_type: "Cout",
    mcu_io_v: "MCU IO",
    tamb_c: "Tamb",
  };
  return map[key] ?? fallback.replace(/\s+[A-Za-z_]+$/, "");
}

export const ConditionPanel = memo(function ConditionPanel({
  entryMode,
  onEntryModeChange,
  importedComponents,
  selectedSingleMpn,
  onSelectSingleMpn,
  items,
  activeUid,
  onSelectItem,
  onToggleItemChecked,
  onLoadDemoPrescreen,
  onUploadPrescreenFile,
  pdfPageInfo,
  onChangePdfPrescreenPage,
  prescreenBusy,
  onUpdateField,
  onFillTypicalConditions,
  availablePackages,
  packagePolicy,
  onPackagePolicyChange,
  preferredPackages,
  onTogglePreferredPackage,
  filterMode,
  onFilterModeChange,
  modTolerance,
  onModToleranceChange,
  onRunAudit,
  auditBusy,
}: ConditionPanelProps) {
  const fileRef = useRef<HTMLInputElement | null>(null);

  const activeItem = useMemo(
    () => items.find((i) => i.uid === activeUid) ?? items[0] ?? null,
    [items, activeUid]
  );

  const allPackages = useMemo(
    () => [
      ...availablePackages.compact_smd,
      ...availablePackages.easy_solder,
      ...availablePackages.multi_pin,
    ],
    [availablePackages]
  );

  const selectedCount = useMemo(() => items.filter((i) => i.selected).length, [items]);

  const missingCount = useMemo(() => {
    if (!activeItem) return 0;
    return activeItem.condition_schema.filter((f) => {
      if (!f.required) return false;
      const v = activeItem.subcircuit[f.key];
      return v === null || v === undefined || String(v).trim() === "";
    }).length;
  }, [activeItem]);

  const anyMissingInBom = useMemo(
    () =>
      items.some((it) =>
        it.condition_schema.some((f) => {
          if (!f.required) return false;
          const v = it.subcircuit[f.key];
          return v === null || v === undefined || String(v).trim() === "";
        })
      ),
    [items]
  );

  return (
    <aside className="glass-panel panel-enter" aria-label="器件与工况确认">
      <div className="panel-head">
        <h2 className="panel-title">器件与工况确认</h2>
        {activeItem ? (
          <span className="micro-badge tabular">
            {activeItem.designator} · {activeItem.matched_category || "IC"}
          </span>
        ) : null}
      </div>

      {/* 双入口切换 */}
      <div className="seg-control" role="tablist" aria-label="输入入口切换">
        <button
          type="button"
          role="tab"
          aria-selected={entryMode === "single"}
          className={`seg-btn${entryMode === "single" ? " active" : ""}`}
          onClick={() => onEntryModeChange("single")}
        >
          单颗选型
        </button>
        <button
          type="button"
          role="tab"
          aria-selected={entryMode === "prescreen"}
          className={`seg-btn${entryMode === "prescreen" ? " active" : ""}`}
          onClick={() => onEntryModeChange("prescreen")}
        >
          图档 / BOM 粗筛
        </button>
      </div>

      {entryMode === "single" ? (
        <div style={{ marginBottom: 8 }}>
          <div className="section-subhead" style={{ marginTop: 2 }}>
            <span>选择原厂待替芯片</span>
            <small>{importedComponents.length} 款在库</small>
          </div>
          <select
            className="field-select"
            aria-label="选择原厂待替芯片"
            value={selectedSingleMpn}
            onChange={(e) => onSelectSingleMpn(e.target.value)}
          >
            {importedComponents.map((c) => (
              <option key={c.mpn} value={c.mpn}>
                {c.mpn} · {c.category} ({c.package})
              </option>
            ))}
          </select>
        </div>
      ) : (
        <div>
          <input
            ref={fileRef}
            type="file"
            accept=".csv,.xlsx,.png,.jpg,.jpeg,.webp,.pdf"
            style={{ display: "none" }}
            onChange={(e) => {
              const f = e.target.files?.[0];
              if (f) onUploadPrescreenFile(f);
              e.target.value = "";
            }}
          />
          <div className="upload-row">
            <button
              type="button"
              className="btn"
              disabled={prescreenBusy}
              onClick={() => fileRef.current?.click()}
            >
              <UploadIcon size={13} /> 上传 BOM/图档
            </button>
            <button
              type="button"
              className="btn"
              disabled={prescreenBusy}
              onClick={onLoadDemoPrescreen}
            >
              <SparkleIcon size={13} /> {prescreenBusy ? "识别中..." : "演示板"}
            </button>
          </div>

          {pdfPageInfo && pdfPageInfo.total > 1 ? (
            <div
              className="tabular"
              style={{
                display: "flex",
                alignItems: "center",
                justifyContent: "space-between",
                padding: "4px 8px",
                marginBottom: 6,
                borderRadius: 8,
                background: "rgba(255, 255, 255, 0.56)",
                border: "1px solid var(--line)",
                fontSize: 11,
                color: "var(--ink-2)",
              }}
            >
              <span>
                PDF 原理图 第 {pdfPageInfo.current} / {pdfPageInfo.total} 页
              </span>
              <span style={{ display: "inline-flex", gap: 4 }}>
                <button
                  type="button"
                  className="locate-btn"
                  style={{ padding: "1px 5px", fontSize: 11 }}
                  disabled={prescreenBusy || pdfPageInfo.current <= 1}
                  onClick={() => onChangePdfPrescreenPage(pdfPageInfo.current - 1)}
                >
                  上一页
                </button>
                <button
                  type="button"
                  className="locate-btn"
                  style={{ padding: "1px 5px", fontSize: 11 }}
                  disabled={prescreenBusy || pdfPageInfo.current >= pdfPageInfo.total}
                  onClick={() => onChangePdfPrescreenPage(pdfPageInfo.current + 1)}
                >
                  下一页
                </button>
              </span>
            </div>
          ) : null}

          <div className="section-subhead">
            <span>待替原件</span>
          </div>

          <div className="item-list" role="listbox" aria-label="待替原件列表">
            {items.map((it) => {
              const isAct = activeItem?.uid === it.uid;
              return (
                <div
                  key={it.uid}
                  className={`item-row${isAct ? " active" : ""}`}
                  onClick={() => onSelectItem(it.uid)}
                  role="option"
                  aria-selected={isAct}
                >
                  <input
                    type="checkbox"
                    className="item-check"
                    checked={it.selected}
                    aria-label={`勾选 ${it.designator} ${it.mpn}`}
                    onClick={(e) => e.stopPropagation()}
                    onChange={() => onToggleItemChecked(it.uid)}
                  />
                  <span className="item-des tabular">{it.designator}</span>
                  <span className="item-mpn" title={it.mpn} style={{ minWidth: 0, flex: 1 }}>
                    {it.mpn}
                    {it.catalog_source === "live_lcsc" ? (
                      <span
                        className="micro-badge"
                        style={{ marginLeft: 5, fontSize: 10, padding: "0 4px" }}
                        title="库外型号：已通过立创实时库识别"
                      >
                        实时库
                      </span>
                    ) : null}
                  </span>
                  <span
                    className="item-pkg mono"
                    title={it.package || "-"}
                    style={{ maxWidth: 86, overflow: "hidden", textOverflow: "ellipsis", whiteSpace: "nowrap" }}
                  >
                    {(it.package || "-").split("_")[0]}
                  </span>
                </div>
              );
            })}
          </div>
        </div>
      )}

      {/* 2 列紧凑磨砂工况矩阵：默认零噪音，仅高亮缺失/AI 低置信度异常项 */}
      {activeItem ? (
        <div>
          <div className="section-subhead">
            <span>{activeItem.designator} 局部电路工况</span>
            <span style={{ display: "inline-flex", alignItems: "center", gap: 6 }}>
              {missingCount > 0 ? <small style={{ color: "var(--amber)" }}>{missingCount} 项必填</small> : null}
              {anyMissingInBom ? (
                <button
                  type="button"
                  className="locate-btn"
                  style={{ padding: "1px 6px", fontSize: 11 }}
                  onClick={onFillTypicalConditions}
                  title="为所有缺参芯片按品类预填典型假设工况（可随时修改）"
                >
                  补全典型工况
                </button>
              ) : null}
            </span>
          </div>

          <div className="cond-grid">
            {activeItem.condition_schema.map((field) => {
              const rawVal = activeItem.subcircuit[field.key];
              const strVal = rawVal === null || rawVal === undefined ? "" : String(rawVal);
              const meta = activeItem.fieldMeta[field.key];
              const isMissing = field.required && strVal.trim() === "";
              const isLowAi = meta?.source === "ai_vision" && meta?.confidence !== "high";
              const isWarn = isMissing || isLowAi;

              return (
                <div
                  key={field.key}
                  className={`cond-cell${isWarn ? " is-warn" : ""}`}
                  title={field.help_text}
                >
                  <div className="cond-cell-top">
                    <label htmlFor={`cond-${field.key}`}>
                      {shortFieldLabel(field.key, field.label)}
                    </label>
                    {isMissing ? (
                      <span className="cond-warn-flag">必填</span>
                    ) : isLowAi ? (
                      <span className="cond-warn-flag">待核</span>
                    ) : null}
                  </div>

                  <div className="cond-cell-input-row">
                    {field.input_type === "select" ? (
                      <select
                        id={`cond-${field.key}`}
                        className="cond-cell-select"
                        value={strVal}
                        onChange={(e) => onUpdateField(activeItem.uid, field.key, e.target.value)}
                      >
                        <option value="">未指定</option>
                        {field.options.map((opt) => (
                          <option key={opt} value={opt}>
                            {opt}
                          </option>
                        ))}
                      </select>
                    ) : (
                      <input
                        id={`cond-${field.key}`}
                        type="text"
                        inputMode="decimal"
                        className="cond-cell-input tabular"
                        placeholder={field.placeholder || "-"}
                        value={strVal}
                        onChange={(e) => onUpdateField(activeItem.uid, field.key, e.target.value)}
                      />
                    )}
                    {field.unit ? <span className="cond-cell-unit">{field.unit}</span> : null}
                  </div>
                </div>
              );
            })}
          </div>
        </div>
      ) : null}

      {/* 封装偏好与改板容忍度 */}
      <div className="section-subhead" style={{ marginTop: 12 }}>
        <span>封装偏好与改板容忍度</span>
        <button
          type="button"
          className="locate-btn"
          style={{ padding: "1px 4px", fontSize: 11 }}
          onClick={() =>
            onFilterModeChange(filterMode === "soft_boost" ? "hard_filter" : "soft_boost")
          }
          title="点击切换封装过滤模式"
        >
          {filterMode === "soft_boost" ? "偏好加权" : "仅看命中"}
        </button>
      </div>

      <div className="chip-group" role="group" aria-label="封装策略">
        {POLICY_CHIPS.map((p) => (
          <button
            key={p.key}
            type="button"
            className={`chip${packagePolicy === p.key ? " active" : ""}`}
            onClick={() => onPackagePolicyChange(p.key)}
          >
            {p.label}
          </button>
        ))}
      </div>

      {packagePolicy === "custom" ? (
        <div className="chip-group mono" role="group" aria-label="自定义封装多选">
          {allPackages.map((pkg) => {
            const picked = preferredPackages.has(pkg.toUpperCase());
            return (
              <button
                key={pkg}
                type="button"
                className={`chip${picked ? " pkg-picked" : ""}`}
                onClick={() => onTogglePreferredPackage(pkg)}
              >
                {picked ? <CheckIcon size={11} /> : null}
                {pkg}
              </button>
            );
          })}
        </div>
      ) : null}

      <div className="tol-bar" role="group" aria-label="改板容忍度">
        {TOLERANCE_OPTIONS.map((t) => (
          <button
            key={t.key}
            type="button"
            className={`tol-btn${modTolerance === t.key ? " active" : ""}`}
            onClick={() => onModToleranceChange(t.key)}
          >
            {t.label}
          </button>
        ))}
      </div>

      <div className="panel-footer-action">
        <button
          type="button"
          className="btn btn-primary btn-full"
          disabled={auditBusy || (entryMode === "prescreen" && selectedCount === 0)}
          onClick={onRunAudit}
        >
          {auditBusy ? "CA-ZDSA 确定性验算中..." : "执行确定性物理预审"}
        </button>
      </div>
    </aside>
  );
});
