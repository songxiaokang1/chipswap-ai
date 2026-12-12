import { memo, useEffect, useState } from "react";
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
  const [scrolled, setScrolled] = useState(false);

  useEffect(() => {
    const onScroll = () => {
      setScrolled(window.scrollY > 6);
    };
    onScroll();
    window.addEventListener("scroll", onScroll, { passive: true });
    return () => window.removeEventListener("scroll", onScroll);
  }, []);
  const dbLabel = health
    ? typeof health.independent_verified_components_count === "number" &&
      typeof health.demo_reference_components_count === "number"
      ? `独立核验 ${health.independent_verified_components_count} · 演示参考 ${health.demo_reference_components_count}`
      : `已核验 ${health.verified_components_count}/${health.components_count}`
    : "连接检测中";
  const cacheTotal = (health?.cache?.hits ?? 0) + (health?.cache?.misses ?? 0);
  const cachePrefix = health?.cache?.backend === "huaweicloud-redis" ? "Redis" : "缓存";
  const cacheLabel = health
    ? cacheTotal > 0 && typeof health.cache?.hit_rate_pct === "number"
      ? `${cachePrefix} ${health.cache.hit_rate_pct.toFixed(1)}%`
      : `${cachePrefix} 就绪`
    : "缓存 -";
  const maasLabel = health
    ? health.maas_enabled
      ? "MaaS 在线"
      : "离线确定性引擎"
    : "引擎 -";

  return (
    <header className={`topbar${scrolled ? " is-scrolled" : ""}`}>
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
