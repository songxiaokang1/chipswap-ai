import { memo, useCallback, useEffect, useMemo, useRef, useState } from "react";
import type {
  AvailablePackages,
  ModTolerance,
  PackageFilterMode,
  PackagePolicy,
  WorkingItem,
} from "../types";
import type { DraftSourceKind } from "./PrescreenStage";
import { hasQuantityError, inferErrorFieldKey } from "../utils/conditionValidation";
import {
  AlertIcon,
  ArrowLeftIcon,
  ArrowRightIcon,
  CheckIcon,
  RefreshIcon,
  SparkleIcon,
} from "./Icons";

interface ConfirmStageProps {
  sourceKind: DraftSourceKind;
  items: WorkingItem[];
  activeUid: string;
  onSelectItem: (uid: string) => void;
  onToggleItemChecked: (uid: string) => void;
  onUpdateField: (uid: string, key: string, value: string) => void;
  onUpdateQuantity: (uid: string, rawQty: string) => void;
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
  prescreenBusy: boolean;
  singleSchemaBusy: boolean;
  auditBusy: boolean;
  auditError: string | null;
  hasValidSnapshot: boolean;
  onBackToPrescreen: () => void;
  onReturnToDelivery: () => void;
  onRunAudit: () => void;
}

const POLICY_CHIPS: ReadonlyArray<{ key: PackagePolicy; label: string }> = [
  { key: "strict_same", label: "严格同封装" },
  { key: "compact_smd", label: "紧凑贴片" },
  { key: "easy_solder", label: "易焊接" },
  { key: "custom", label: "自由多选" },
  { key: "any", label: "不限" },
];

const TOLERANCE_OPTIONS: ReadonlyArray<{ key: ModTolerance; label: string; hint: string }> = [
  { key: "L0", label: "零改板 L0", hint: "仅采纳原位直替" },
  { key: "L1", label: "改阻容 L1", hint: "允许调反馈阻容 ECO" },
  { key: "L2", label: "改封装 L2", hint: "允许改焊盘布局" },
];

function shortFieldLabel(key: string, fallback: string): string {
  const map: Record<string, string> = {
    design_vin_max: "Vin_max",
    design_vin_min: "Vin_min",
    vin_mode: "电源模式",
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

function getMissingFields(item: WorkingItem) {
  return item.condition_schema.filter((f) => {
    if (!f.required) return false;
    const v = item.subcircuit[f.key];
    return v === null || v === undefined || String(v).trim() === "";
  });
}

export const ConfirmStage = memo(function ConfirmStage({
  sourceKind,
  items,
  activeUid,
  onSelectItem,
  onToggleItemChecked,
  onUpdateField,
  onUpdateQuantity,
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
  prescreenBusy,
  singleSchemaBusy,
  auditBusy,
  auditError,
  hasValidSnapshot,
  onBackToPrescreen,
  onReturnToDelivery,
  onRunAudit,
}: ConfirmStageProps) {
  const [validationHint, setValidationHint] = useState<{
    uid: string;
    fieldKey: string | null;
    message: string;
  } | null>(null);
  const pendingFocusFieldRef = useRef<string | null>(null);

  const selectedItems = useMemo(
    () => (sourceKind === "single" ? items : items.filter((i) => i.selected)),
    [items, sourceKind]
  );

  const activeItem = useMemo(
    () => items.find((i) => i.uid === activeUid) ?? selectedItems[0] ?? items[0] ?? null,
    [items, activeUid, selectedItems]
  );

  const allPackages = useMemo(
    () => [
      ...availablePackages.compact_smd,
      ...availablePackages.easy_solder,
      ...availablePackages.multi_pin,
    ],
    [availablePackages]
  );

  const anyMissingInSelected = useMemo(
    () => selectedItems.some((it) => getMissingFields(it).length > 0),
    [selectedItems]
  );

  // 切换器件后，如果有待定位字段则自动聚焦并滚动可见
  useEffect(() => {
    const targetId = pendingFocusFieldRef.current;
    if (!targetId) return;
    const raf = requestAnimationFrame(() => {
      const el = document.getElementById(targetId);
      if (el) {
        el.scrollIntoView({ behavior: "smooth", block: "center" });
        el.focus({ preventScroll: true });
      }
      pendingFocusFieldRef.current = null;
    });
    return () => cancelAnimationFrame(raf);
  }, [activeItem?.uid, validationHint]);

  // 编辑内容后自动清除旧的定位提示
  const handleFieldChange = useCallback(
    (uid: string, key: string, val: string) => {
      if (validationHint && validationHint.uid === uid && validationHint.fieldKey === key) {
        setValidationHint(null);
      }
      onUpdateField(uid, key, val);
    },
    [onUpdateField, validationHint]
  );

  const handleSubmitAudit = useCallback(() => {
    if (auditBusy || prescreenBusy || singleSchemaBusy || selectedItems.length === 0) return;

    // 校验已选器件中的输入错误或必填缺失，精确定位到具体器件和真实出错字段
    for (const it of selectedItems) {
      if (it.input_errors && it.input_errors.length > 0) {
        const firstErr = it.input_errors[0];
        const errFieldKey = inferErrorFieldKey(firstErr);
        const focusId =
          errFieldKey === "__qty__"
            ? `qty-fix-${it.uid}`
            : errFieldKey !== "__unknown__"
              ? `cond-${errFieldKey}`
              : `qty-fix-${it.uid}`;
        pendingFocusFieldRef.current = focusId;
        onSelectItem(it.uid);
        setValidationHint({
          uid: it.uid,
          fieldKey: errFieldKey,
          message: `请先修正 ${it.designator} (${it.mpn}) 的输入异常：${it.input_errors.join("；")}`,
        });
        return;
      }
      const missing = getMissingFields(it);
      if (missing.length > 0) {
        const firstMissing = missing[0];
        pendingFocusFieldRef.current = `cond-${firstMissing.key}`;
        onSelectItem(it.uid);
        setValidationHint({
          uid: it.uid,
          fieldKey: firstMissing.key,
          message: `${it.designator} (${it.mpn}) 缺少必填工况「${shortFieldLabel(firstMissing.key, firstMissing.label)}」，已为您定位到该字段。`,
        });
        return;
      }
    }

    setValidationHint(null);
    onRunAudit();
  }, [auditBusy, onRunAudit, onSelectItem, prescreenBusy, selectedItems, singleSchemaBusy]);

  const busy = auditBusy || prescreenBusy || singleSchemaBusy;

  return (
    <section className="stage-surface" aria-label="第二阶段：工况与封装确认">
      {auditError ? (
        <div className="inline-alert error" role="alert">
          <div className="inline-alert-body">
            <AlertIcon size={15} />
            <span>确定性预审提交失败：{auditError}（已保留您填写的全部工况参数）</span>
          </div>
          <button
            type="button"
            className="btn"
            disabled={busy || selectedItems.length === 0}
            onClick={handleSubmitAudit}
          >
            <RefreshIcon size={12} /> 重试预审
          </button>
        </div>
      ) : null}

      {validationHint ? (
        <div className="inline-alert warn" role="alert">
          <div className="inline-alert-body">
            <AlertIcon size={15} />
            <span>{validationHint.message}</span>
          </div>
          {anyMissingInSelected ? (
            <button
              type="button"
              className="btn"
              disabled={busy}
              onClick={() => {
                setValidationHint(null);
                onFillTypicalConditions();
              }}
            >
              <SparkleIcon size={12} /> 补全典型工况
            </button>
          ) : null}
        </div>
      ) : null}

      <div className="confirm-grid">
        {/* 左栏：已选器件列表与缺项提示 */}
        <aside className="glass-panel confirm-left" aria-label="本轮已选器件列表">
          <div className="panel-head">
            <h2 className="panel-title">待审器件清单</h2>
            <span className="micro-badge tabular">
              已选 {selectedItems.length}/{items.length}
            </span>
          </div>

          {anyMissingInSelected ? (
            <div className="confirm-source-row">
              <button
                type="button"
                className="locate-btn"
                disabled={busy}
                onClick={() => {
                  setValidationHint(null);
                  onFillTypicalConditions();
                }}
                title="为所有缺参芯片按品类预填典型假设工况（可随时修改）"
              >
                补全典型工况
              </button>
            </div>
          ) : null}

          <div className="confirm-item-list" role="listbox" aria-label="器件切换列表">
            {items.map((it) => {
              const isAct = activeItem?.uid === it.uid;
              const missing = getMissingFields(it).length;
              const hasErr = (it.input_errors?.length ?? 0) > 0;
              const checked = sourceKind === "single" ? true : it.selected;

              return (
                <div
                  key={it.uid}
                  className={`item-row${isAct ? " active" : ""}${!checked ? " is-unchecked" : ""}`}
                  onClick={() => onSelectItem(it.uid)}
                  role="option"
                  aria-selected={isAct}
                >
                  <input
                    type="checkbox"
                    className="item-check"
                    checked={checked}
                    disabled={sourceKind === "single" || busy}
                    aria-label={`勾选 ${it.designator} ${it.mpn}`}
                    onClick={(e) => e.stopPropagation()}
                    onChange={() => onToggleItemChecked(it.uid)}
                  />
                  <div className="confirm-item-main">
                    <div className="confirm-item-top">
                      <span className="item-des tabular">{it.designator}</span>
                      <span className="item-mpn" title={it.mpn}>
                        {it.mpn}
                      </span>
                    </div>
                    <div className="confirm-item-sub">
                      <span className="mono">{(it.package || "-").split("_")[0]}</span>
                      <span>·</span>
                      <span>{it.category_label || it.matched_category || "IC"}</span>
                    </div>
                  </div>
                  {checked ? (
                    hasErr ? (
                      <span className="micro-badge red" style={{ fontSize: 10, padding: "1px 6px" }}>
                        待修正
                      </span>
                    ) : missing > 0 ? (
                      <span className="micro-badge amber" style={{ fontSize: 10, padding: "1px 6px" }}>
                        缺 {missing} 项
                      </span>
                    ) : (
                      <span className="micro-badge green" style={{ fontSize: 10, padding: "1px 6px" }}>
                        <CheckIcon size={10} /> 就绪
                      </span>
                    )
                  ) : (
                    <span className="micro-badge" style={{ fontSize: 10, padding: "1px 6px" }}>
                      未选
                    </span>
                  )}
                </div>
              );
            })}
          </div>
        </aside>

        {/* 右栏：当前器件工况表单 + 本轮全局策略 */}
        <div className="confirm-right">
          <div className="surface-card">
            {activeItem ? (
              <>
                <div className="surface-card-head">
                  <div className="surface-head-left">
                    <h2 className="panel-title">
                      {activeItem.designator} · {activeItem.mpn} 局部电路工况
                    </h2>
                  </div>
                  <span className="tabular" style={{ fontSize: 11.5, color: "var(--ink-3)" }}>
                    用量 {activeItem.raw_quantity ?? activeItem.quantity} 颗
                  </span>
                </div>

                {activeItem.input_errors && activeItem.input_errors.length > 0 ? (
                  <div className="inline-alert warn" style={{ marginBottom: 12 }}>
                    <div className="inline-alert-body">
                      <AlertIcon size={14} />
                      <span>{activeItem.input_errors.join("；")}</span>
                    </div>
                    {hasQuantityError(activeItem.input_errors) ? (
                      <label className="qty-fix-wrap">
                        <span>修正数量：</span>
                        <input
                          id={`qty-fix-${activeItem.uid}`}
                          type="text"
                          inputMode="numeric"
                          className="field-input tabular"
                          style={{ width: 84, height: 28 }}
                          value={activeItem.raw_quantity ?? String(activeItem.quantity)}
                          onChange={(e) => onUpdateQuantity(activeItem.uid, e.target.value)}
                        />
                      </label>
                    ) : null}
                  </div>
                ) : null}

                <div className="cond-grid cond-grid-wide">
                  {activeItem.condition_schema.map((field) => {
                    const rawVal = activeItem.subcircuit[field.key];
                    const strVal = rawVal === null || rawVal === undefined ? "" : String(rawVal);
                    const meta = activeItem.fieldMeta[field.key];
                    const isMissing = field.required && strVal.trim() === "";
                    const isLowAi = meta?.source === "ai_vision" && meta?.confidence !== "high";
                    const hasFieldErr = (activeItem.input_errors ?? []).some(
                      (err) => inferErrorFieldKey(err) === field.key
                    );
                    const isFocusedErr =
                      hasFieldErr ||
                      (validationHint?.uid === activeItem.uid &&
                        validationHint?.fieldKey === field.key);
                    const isWarn = isMissing || isLowAi || hasFieldErr;

                    return (
                      <div
                        key={field.key}
                        className={`cond-cell high-contrast${isWarn ? " is-warn" : ""}${isFocusedErr ? " is-error-focus" : ""}`}
                        title={field.help_text}
                      >
                        <div className="cond-cell-top">
                          <label htmlFor={`cond-${field.key}`}>
                            {shortFieldLabel(field.key, field.label)}
                          </label>
                          {isMissing ? (
                            <span className="cond-warn-flag">必填</span>
                          ) : isLowAi ? (
                            <span className="cond-warn-flag">AI待核</span>
                          ) : null}
                        </div>

                        <div className="cond-cell-input-row">
                          {field.input_type === "select" ? (
                            <select
                              id={`cond-${field.key}`}
                              className="cond-cell-select"
                              disabled={busy}
                              value={strVal}
                              onChange={(e) =>
                                handleFieldChange(activeItem.uid, field.key, e.target.value)
                              }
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
                              disabled={busy}
                              placeholder={field.placeholder || "-"}
                              value={strVal}
                              onChange={(e) =>
                                handleFieldChange(activeItem.uid, field.key, e.target.value)
                              }
                            />
                          )}
                          {field.unit ? <span className="cond-cell-unit">{field.unit}</span> : null}
                        </div>
                      </div>
                    );
                  })}
                </div>
              </>
            ) : (
              <div className="empty-placeholder">请先在左侧选择一颗器件查看工况表单。</div>
            )}

            {/* 表单下方：本轮审查全局封装偏好与改板容忍度 */}
            <div className="global-policy-box">
              <div className="global-policy-head">
                <h3 className="policy-title">封装偏好与改板容忍度</h3>
                <button
                  type="button"
                  className="locate-btn"
                  disabled={busy}
                  onClick={() =>
                    onFilterModeChange(filterMode === "soft_boost" ? "hard_filter" : "soft_boost")
                  }
                  title="点击切换封装过滤模式"
                >
                  过滤模式：{filterMode === "soft_boost" ? "偏好加权" : "仅看命中"}
                </button>
              </div>

              <div className="policy-rows">
                <div className="policy-row">
                  <span className="policy-label">封装策略</span>
                  <div className="chip-group" role="group" aria-label="封装策略" style={{ marginBottom: 0 }}>
                    {POLICY_CHIPS.map((p) => (
                      <button
                        key={p.key}
                        type="button"
                        disabled={busy}
                        aria-pressed={packagePolicy === p.key}
                        className={`chip${packagePolicy === p.key ? " active" : ""}`}
                        onClick={() => onPackagePolicyChange(p.key)}
                      >
                        {p.label}
                      </button>
                    ))}
                  </div>
                </div>

                {packagePolicy === "custom" ? (
                  <div className="policy-row">
                    <span className="policy-label">允许封装</span>
                    <div className="chip-group mono" role="group" aria-label="自定义封装多选" style={{ marginBottom: 0 }}>
                      {allPackages.map((pkg) => {
                        const picked = preferredPackages.has(pkg.toUpperCase());
                        return (
                          <button
                            key={pkg}
                            type="button"
                            disabled={busy}
                            aria-pressed={picked}
                            className={`chip${picked ? " pkg-picked" : ""}`}
                            onClick={() => onTogglePreferredPackage(pkg)}
                          >
                            {picked ? <CheckIcon size={11} /> : null}
                            {pkg}
                          </button>
                        );
                      })}
                    </div>
                  </div>
                ) : null}

                <div className="policy-row">
                  <span className="policy-label">改板容忍</span>
                  <div className="tol-bar" role="group" aria-label="改板容忍度" style={{ maxWidth: 420 }}>
                    <span
                      className="tol-slider"
                      aria-hidden="true"
                      style={{
                        transform: `translate3d(${Math.max(0, TOLERANCE_OPTIONS.findIndex((o) => o.key === modTolerance)) * 100}%, 0, 0)`,
                      }}
                    />
                    {TOLERANCE_OPTIONS.map((t) => (
                      <button
                        key={t.key}
                        type="button"
                        disabled={busy}
                        aria-pressed={modTolerance === t.key}
                        className={`tol-btn${modTolerance === t.key ? " active" : ""}`}
                        title={t.hint}
                        onClick={() => onModToleranceChange(t.key)}
                      >
                        {t.label}
                      </button>
                    ))}
                  </div>
                </div>
              </div>
            </div>

            {/* 审查进行中进度条 */}
            {auditBusy ? (
              <div className="audit-progress-strip" role="status" aria-live="polite">
                <span className="spinner-dot" aria-hidden="true" />
                <span>
                  正在对 {selectedItems.length} 颗已确认器件执行 CA-ZDSA 确定性物理边界验算，请稍候...
                </span>
              </div>
            ) : null}

            {/* 底部操作栏 */}
            <div className="stage-action-bar">
              <div style={{ display: "inline-flex", alignItems: "center", gap: 8 }}>
                <button
                  type="button"
                  className="btn"
                  disabled={auditBusy}
                  onClick={onBackToPrescreen}
                >
                  <ArrowLeftIcon size={13} /> 返回粗筛
                </button>
                {hasValidSnapshot && !auditBusy ? (
                  <button type="button" className="btn" onClick={onReturnToDelivery}>
                    查看当前有效结果 <ArrowRightIcon size={13} />
                  </button>
                ) : null}
              </div>

              <button
                type="button"
                className="btn btn-primary"
                disabled={busy || selectedItems.length === 0}
                onClick={handleSubmitAudit}
              >
                {singleSchemaBusy
                  ? "加载器件工况 Schema 中..."
                  : prescreenBusy
                    ? "粗筛数据加载中..."
                    : auditBusy
                      ? "CA-ZDSA 确定性验算中..."
                      : "确认并执行预审"}
                {!busy ? <ArrowRightIcon size={13} /> : null}
              </button>
            </div>
          </div>
        </div>
      </div>
    </section>
  );
});
