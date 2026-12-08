import { memo } from "react";
import type { HealthResponse } from "../types";
import { DocumentIcon, UploadIcon } from "./Icons";

interface TopBarProps {
  health: HealthResponse | null;
  onOpenLibrary: () => void;
  onOpenIngest: () => void;
}

export const TopBar = memo(function TopBar({
  health,
  onOpenLibrary,
  onOpenIngest,
}: TopBarProps) {
  const dbLabel = health
    ? `已核验 ${health.verified_components_count}/${health.components_count}`
    : "连接检测中";
  const cacheLabel = health
    ? `缓存 ${health.cache?.hit_rate ?? "就绪"}`
    : "缓存 -";
  const maasLabel = health
    ? health.maas_enabled
      ? "MaaS 在线"
      : "离线确定性引擎"
    : "引擎 -";

  return (
    <header className="topbar">
      <div className="brand">
        <div className="brand-mark" aria-hidden="true">
          芯
        </div>
        <span className="brand-title">芯替智审</span>
        <span className="brand-sep">/</span>
        <span className="brand-sub">ChipSwap AI</span>
      </div>

      <div className="topbar-right">
        <div className="status-bar tabular">
          <span className="status-dot-item">
            <span className={`dot ${health ? "dot-green" : "dot-muted"}`} />
            {dbLabel}
          </span>
          <span className="status-dot-item">
            <span className="dot dot-blue" />
            {cacheLabel}
          </span>
          <span className="status-dot-item">
            <span className={`dot ${health?.maas_enabled ? "dot-green" : "dot-amber"}`} />
            {maasLabel}
          </span>
        </div>

        <div className="topbar-tools">
          <button type="button" className="btn" onClick={onOpenLibrary}>
            <DocumentIcon size={13} /> 芯片库
          </button>
          <button type="button" className="btn" onClick={onOpenIngest}>
            <UploadIcon size={13} /> 入库 PDF
          </button>
        </div>
      </div>
    </header>
  );
});
