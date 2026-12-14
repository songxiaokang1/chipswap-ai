import { memo, useMemo, useRef, useState } from "react";
import type { ComponentRecord, WorkingItem } from "../types";
import {
  AlertIcon,
  ArrowRightIcon,
  CheckIcon,
  DocumentIcon,
  RefreshIcon,
  SparkleIcon,
  UploadIcon,
} from "./Icons";

export type DraftSourceKind = "none" | "upload" | "demo" | "single";

interface PrescreenStageProps {
  sourceKind: DraftSourceKind;
  sourceLabel: string;
  filteredPassiveCount: number;
  importedComponents: ComponentRecord[];
  selectedSingleMpn: string;
  onSelectSingleMpn: (mpn: string) => void;
  onLoadDemoPrescreen: () => void;
  onUploadPrescreenFile: (file: File) => void;
  pdfPageInfo: { current: number; total: number } | null;
  onChangePdfPrescreenPage: (page: number) => void;
  items: WorkingItem[];
  onToggleItemChecked: (uid: string) => void;
  onToggleAllChecked: (checked: boolean) => void;
  prescreenPending: "upload" | "demo" | null;
  singleSchemaBusy: boolean;
  stageError: { text: string; canRetry: boolean } | null;
  onRetryStageAction: () => void;
  onProceedToConfirm: () => void;
}

function countMissingRequired(item: WorkingItem): number {
  return item.condition_schema.filter((f) => {
    if (!f.required) return false;
    const v = item.subcircuit[f.key];
    return v === null || v === undefined || String(v).trim() === "";
  }).length;
}

export const PrescreenStage = memo(function PrescreenStage({
  sourceKind,
  sourceLabel,
  filteredPassiveCount,
  importedComponents,
  selectedSingleMpn,
  onSelectSingleMpn,
  onLoadDemoPrescreen,
  onUploadPrescreenFile,
  pdfPageInfo,
  onChangePdfPrescreenPage,
  items,
  onToggleItemChecked,
  onToggleAllChecked,
  prescreenPending,
  singleSchemaBusy,
  stageError,
  onRetryStageAction,
  onProceedToConfirm,
}: PrescreenStageProps) {
  const fileRef = useRef<HTMLInputElement | null>(null);
  const [dragActive, setDragActive] = useState(false);

  const uploadLoading = prescreenPending === "upload";
  const demoLoading = prescreenPending === "demo";
  const busy = prescreenPending !== null || singleSchemaBusy;
  const selectableItems = useMemo(
    () => items.filter((i) => !i.is_already_domestic),
    [items]
  );
  const alreadyDomesticCount = useMemo(
    () => items.filter((i) => Boolean(i.is_already_domestic)).length,
    [items]
  );
  const selectedCount = useMemo(
    () =>
      sourceKind === "single"
        ? selectableItems.length
        : selectableItems.filter((i) => i.selected).length,
    [selectableItems, sourceKind]
  );
  const allSelected = selectableItems.length > 0 && selectedCount === selectableItems.length;
  const totalMissingItems = useMemo(
    () =>
      selectableItems.filter(
        (it) => countMissingRequired(it) > 0 || (it.input_errors?.length ?? 0) > 0
      ).length,
    [selectableItems]
  );

  const canProceed = !busy && selectedCount > 0;

  return (
    <section className="stage-surface" aria-label="第一阶段：粗筛预填">
      {/* 三大入口卡片 */}
      <div className="entry-grid">
        {/* 入口 1：上传 BOM / 图档 */}
        <div
          className={`entry-card${sourceKind === "upload" ? " is-selected" : ""}${dragActive ? " is-drag" : ""}`}
          onDragOver={(e) => {
            e.preventDefault();
            if (!busy) setDragActive(true);
          }}
          onDragLeave={() => setDragActive(false)}
          onDrop={(e) => {
            e.preventDefault();
            setDragActive(false);
            if (busy) return;
            const f = e.dataTransfer.files?.[0];
            if (f) onUploadPrescreenFile(f);
          }}
        >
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
          <div className="entry-card-head">
            <span className="entry-icon">
              <UploadIcon size={16} />
            </span>
            <h2 className="entry-title">上传 BOM / 图档</h2>
          </div>
          <div className="entry-card-action">
            <button
              type="button"
              className="btn btn-full"
              disabled={busy}
              onClick={() => fileRef.current?.click()}
            >
              {uploadLoading ? <span className="spinner-dot" aria-hidden="true" /> : <UploadIcon size={13} />}
              {uploadLoading ? "正在识别文件…" : "选择或拖入文件"}
            </button>
          </div>
        </div>

        {/* 入口 2：单颗选型 */}
        <div className={`entry-card${sourceKind === "single" ? " is-selected" : ""}`}>
          <div className="entry-card-head">
            <span className="entry-icon">
              <DocumentIcon size={16} />
            </span>
            <h2 className="entry-title">单颗选型</h2>
          </div>
          <div className="entry-card-action entry-single-row">
            <select
              className="field-select"
              aria-label="选择原厂待替芯片"
              value={selectedSingleMpn}
              disabled={busy || importedComponents.length === 0}
              onChange={(e) => onSelectSingleMpn(e.target.value)}
            >
              {importedComponents.map((c) => (
                <option key={c.mpn} value={c.mpn}>
                  {c.mpn} · {c.category_label || c.category} ({c.package})
                </option>
              ))}
            </select>
            <button
              type="button"
              className="btn"
              disabled={busy || importedComponents.length === 0 || !selectedSingleMpn}
              onClick={() => onSelectSingleMpn(selectedSingleMpn)}
            >
              {singleSchemaBusy ? "加载中…" : "载入该颗"}
            </button>
          </div>
        </div>

        {/* 入口 3：载入演示板 */}
        <div className={`entry-card${sourceKind === "demo" ? " is-selected" : ""}`}>
          <div className="entry-card-head">
            <span className="entry-icon">
              <SparkleIcon size={16} />
            </span>
            <h2 className="entry-title">载入演示板</h2>
          </div>
          <div className="entry-card-action">
            <button
              type="button"
              className="btn btn-full"
              disabled={busy}
              onClick={onLoadDemoPrescreen}
            >
              {demoLoading ? <span className="spinner-dot" aria-hidden="true" /> : <SparkleIcon size={13} />}
              {demoLoading ? "正在载入演示草稿…" : "载入工业控制板演示草稿"}
            </button>
          </div>
        </div>
      </div>

      {/* 当前页错误或离线降级提示 */}
      {stageError ? (
        <div className="inline-alert error" role="alert">
          <div className="inline-alert-body">
            <AlertIcon size={15} />
            <span>{stageError.text}</span>
          </div>
          {stageError.canRetry ? (
            <button
              type="button"
              className="btn"
              disabled={busy}
              onClick={onRetryStageAction}
            >
              <RefreshIcon size={12} /> 重试
            </button>
          ) : null}
        </div>
      ) : null}

      {/* 识别结果与勾选列表（高对比卡片） */}
      <div className="surface-card prescreen-list-card">
        <div className="surface-card-head">
          <div className="surface-head-left">
            <h2 className="panel-title">已识别待替器件</h2>
            {sourceKind !== "none" ? (
              <span className="micro-badge blue">{sourceLabel}</span>
            ) : null}
            {filteredPassiveCount > 0 ? (
              <span className="micro-badge tabular">
                已自动过滤 {filteredPassiveCount} 颗阻容无源件
              </span>
            ) : null}
            {alreadyDomesticCount > 0 ? (
              <span className="micro-badge green tabular">
                已标出 {alreadyDomesticCount} 颗国产芯片（自动跳过）
              </span>
            ) : null}
            {totalMissingItems > 0 ? (
              <span className="micro-badge amber tabular">
                {totalMissingItems} 颗待下一步补齐工况
              </span>
            ) : null}
          </div>

          <div className="surface-head-right">
            {pdfPageInfo && pdfPageInfo.total > 1 ? (
              <div className="pdf-prescreen-pager tabular">
                <span>
                  PDF 第 {pdfPageInfo.current}/{pdfPageInfo.total} 页
                </span>
                <button
                  type="button"
                  className="locate-btn"
                  disabled={busy || pdfPageInfo.current <= 1}
                  onClick={() => onChangePdfPrescreenPage(pdfPageInfo.current - 1)}
                >
                  上一页
                </button>
                <button
                  type="button"
                  className="locate-btn"
                  disabled={busy || pdfPageInfo.current >= pdfPageInfo.total}
                  onClick={() => onChangePdfPrescreenPage(pdfPageInfo.current + 1)}
                >
                  下一页
                </button>
              </div>
            ) : null}

            {sourceKind !== "single" && selectableItems.length > 1 ? (
              <button
                type="button"
                className="locate-btn"
                disabled={busy}
                onClick={() => onToggleAllChecked(!allSelected)}
              >
                {allSelected ? "取消全选" : "全选待替"}
              </button>
            ) : null}
          </div>
        </div>

        {busy ? (
          <div className="stage-loading-box" role="status">
            <div className="skeleton-pulse" style={{ height: 180, borderRadius: 10 }} />
            <div className="stage-loading-label">
              {singleSchemaBusy
                ? `正在加载 ${selectedSingleMpn} 的工况字段…`
                : demoLoading
                  ? "正在载入工业控制板演示草稿…"
                  : "正在解析 BOM / 图档并提取核心 IC…"}
            </div>
          </div>
        ) : items.length === 0 ? (
          <div className="empty-placeholder">
            请从上方选择一个来源（上传 BOM/图档、单颗选型或载入演示板）以生成本轮待替草稿。
          </div>
        ) : (
          <div className="clean-table-wrap">
            <table className="clean-table prescreen-table">
              <thead>
                <tr>
                  <th style={{ width: 42 }}>选用</th>
                  <th style={{ width: 76 }}>位号</th>
                  <th>原厂型号 (MPN)</th>
                  <th>品类</th>
                  <th>封装</th>
                  <th style={{ width: 72 }}>用量</th>
                  <th style={{ textAlign: "right" }}>工况预填状态</th>
                </tr>
              </thead>
              <tbody>
                {items.map((it) => {
                  const isDomestic = Boolean(it.is_already_domestic);
                  const missing = isDomestic ? 0 : countMissingRequired(it);
                  const hasErr = !isDomestic && (it.input_errors?.length ?? 0) > 0;
                  const checked = isDomestic ? false : sourceKind === "single" ? true : it.selected;
                  return (
                    <tr
                      key={it.uid}
                      className={isDomestic ? "row-dim" : checked ? "row-selected" : "row-dim"}
                      onClick={() => {
                        if (sourceKind !== "single" && !isDomestic) onToggleItemChecked(it.uid);
                      }}
                      style={{ cursor: sourceKind === "single" || isDomestic ? "default" : "pointer" }}
                    >
                      <td>
                        <input
                          type="checkbox"
                          className="item-check"
                          checked={checked}
                          disabled={sourceKind === "single" || isDomestic}
                          title={isDomestic ? "本身已是国产芯片，无需进入替代确认" : undefined}
                          aria-label={`勾选 ${it.designator} ${it.mpn}`}
                          onClick={(e) => e.stopPropagation()}
                          onChange={() => onToggleItemChecked(it.uid)}
                        />
                      </td>
                      <td className="tabular" style={{ fontWeight: 680, color: "var(--cobalt)" }}>
                        {it.designator}
                      </td>
                      <td className="mono" style={{ fontWeight: 620 }}>
                        {it.mpn}
                        {isDomestic ? (
                          <span className="micro-badge green" style={{ marginLeft: 6, fontSize: 10, padding: "0 6px" }}>
                            已是国产{it.manufacturer ? ` · ${it.manufacturer}` : ""}
                          </span>
                        ) : it.catalog_source === "live_lcsc" ? (
                          <span className="micro-badge blue" style={{ marginLeft: 6, fontSize: 10, padding: "0 5px" }}>
                            实时库
                          </span>
                        ) : null}
                      </td>
                      <td style={{ color: "var(--ink-2)" }}>
                        {it.category_label || it.matched_category || "待识别"}
                      </td>
                      <td className="mono" style={{ color: "var(--ink-2)" }}>
                        {(it.package || "-").split("_")[0]}
                      </td>
                      <td className="tabular">{it.raw_quantity ?? it.quantity}</td>
                      <td style={{ textAlign: "right" }}>
                        {isDomestic ? (
                          <span className="micro-badge green">
                            <CheckIcon size={11} /> 无需替代 · 已跳过
                          </span>
                        ) : hasErr ? (
                          <span className="micro-badge red">输入待修正</span>
                        ) : missing > 0 ? (
                          <span className="micro-badge amber">缺 {missing} 项必填 · 下一步补齐</span>
                        ) : (
                          <span className="micro-badge green">
                            <CheckIcon size={11} /> 已预填
                          </span>
                        )}
                      </td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
          </div>
        )}

        {/* 底部主操作栏 */}
        <div className="stage-action-bar">
          {!busy && items.length > 0 && selectableItems.length === 0 ? (
            <span className="stage-action-meta" style={{ color: "var(--green)", fontWeight: 600 }}>
              本份 BOM 识别到的核心 IC 均已国产化，无需进入替代确认。
            </span>
          ) : !busy && items.length > 0 && selectedCount === 0 ? (
            <span className="stage-action-meta">请至少选中 1 颗待替器件以进入下一步</span>
          ) : null}
          <button
            type="button"
            className="btn btn-primary"
            disabled={!canProceed}
            onClick={onProceedToConfirm}
          >
            {singleSchemaBusy
              ? "加载器件 Schema 中..."
              : prescreenPending
                ? "识别解析中..."
                : "确认器件，下一步"}
            {!busy ? <ArrowRightIcon size={13} /> : null}
          </button>
        </div>
      </div>
    </section>
  );
});
