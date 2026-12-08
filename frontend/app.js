let currentAudit = null;
let currentMode = "zero_mod";
let lastUploadedFile = null;
let selectedRowIndex = 0;

// 严格白名单映射，绝不将任意外部字符串拼接为 CSS class 或 HTML
const STATUS_MAP = {
  GREEN: { cls: "badge-GREEN", text: "🟢 绿灯 · L0零改直替" },
  YELLOW: { cls: "badge-YELLOW", text: "🟡 黄灯 · 需ECO/复核" },
  REVIEW_REQUIRED: { cls: "badge-REVIEW_REQUIRED", text: "🟠 待复核 · 禁自动采纳" },
  RED: { cls: "badge-RED", text: "🔴 红灯 · 硬阻断" },
  UNMATCHED: { cls: "badge-UNMATCHED", text: "⚪ 未收录" },
};

const VERIFY_MAP = {
  VERIFIED: { cls: "badge-VERIFIED", text: "VERIFIED" },
  EXTRACTED_UNVERIFIED: { cls: "badge-EXTRACTED_UNVERIFIED", text: "EXTRACTED_UNVERIFIED" },
  INCOMPLETE: { cls: "badge-INCOMPLETE", text: "INCOMPLETE" },
};

const ORIGIN_MAP = {
  domestic: { cls: "badge-domestic", text: "国产" },
  imported: { cls: "badge-imported", text: "进口" },
};

/** 纯安全 DOM 构建辅助函数：所有文本一律经 textContent 写入，零脚本注入风险 */
function el(tag, props = {}, children = []) {
  const node = document.createElement(tag);
  for (const [k, v] of Object.entries(props)) {
    if (k === "className") node.className = v;
    else if (k === "text") node.textContent = v == null ? "" : String(v);
    else if (k === "style" && typeof v === "object") Object.assign(node.style, v);
    else if (k === "onClick" && typeof v === "function") node.addEventListener("click", v);
    else if (v != null) node.setAttribute(k, String(v));
  }
  const list = Array.isArray(children) ? children : [children];
  for (const child of list) {
    if (child == null) continue;
    if (typeof child === "string" || typeof child === "number") {
      node.appendChild(document.createTextNode(String(child)));
    } else {
      node.appendChild(child);
    }
  }
  return node;
}

function clearNode(node) {
  while (node.firstChild) node.removeChild(node.firstChild);
}

function makeBadge(status) {
  const info = STATUS_MAP[status] || { cls: "badge-UNMATCHED", text: String(status || "UNKNOWN") };
  return el("span", { className: `badge ${info.cls}`, text: info.text });
}

function makeVerifyBadge(vStatus) {
  const info = VERIFY_MAP[vStatus] || VERIFY_MAP.EXTRACTED_UNVERIFIED;
  return el("span", { className: `badge ${info.cls}`, text: info.text });
}

function makeOriginBadge(origin) {
  const info = ORIGIN_MAP[origin] || ORIGIN_MAP.imported;
  return el("span", { className: `badge ${info.cls}`, text: info.text });
}

function getEngineerKey() {
  const inp = document.getElementById("engineerKeyInput");
  return inp ? inp.value.trim() : "";
}

document.querySelectorAll(".nav-tab").forEach((btn) => {
  btn.addEventListener("click", () => {
    document.querySelectorAll(".nav-tab").forEach((b) => b.classList.remove("active"));
    document.querySelectorAll(".tab-panel").forEach((p) => p.classList.remove("active"));
    btn.classList.add("active");
    document.getElementById(`tab-${btn.dataset.tab}`).classList.add("active");
    if (btn.dataset.tab === "library") loadLibrary();
  });
});

document.querySelectorAll(".mode-btn").forEach((btn) => {
  btn.addEventListener("click", async () => {
    document.querySelectorAll(".mode-btn").forEach((b) => b.classList.remove("active"));
    btn.classList.add("active");
    currentMode = btn.dataset.mode;
    if (currentAudit) {
      if (lastUploadedFile) await runUploadedBom(lastUploadedFile);
      else await runDemoBom();
    }
  });
});

async function refreshHealth() {
  const box = document.getElementById("statusPills");
  clearNode(box);
  try {
    const res = await fetch("/health");
    const data = await res.json();
    box.appendChild(el("span", { className: "pill ok", text: `DB: ${data.database_mode} (已核验 ${data.verified_components_count}/${data.components_count}颗)` }));
    box.appendChild(el("span", { className: "pill ok", text: `Cache: ${data.cache.backend} (${data.cache.hit_rate_pct}%)` }));
    box.appendChild(el("span", { className: data.maas_enabled ? "pill ok" : "pill", text: `引擎: ${data.version}` }));
  } catch (e) {
    box.appendChild(el("span", { className: "pill", text: "后端连接失败" }));
  }
}

function openPdfDrawer(pdfFile, page, keyword, snippet, label) {
  if (!pdfFile) {
    alert("该芯片暂未绑定 PDF 原文文件");
    return;
  }
  document.getElementById("drawerTitle").textContent = `${label} · 原文页码溯源`;
  document.getElementById("drawerSub").textContent = `文件: ${pdfFile}  |  第 ${page} 页  |  高亮关键词: ${keyword || "无"}`;
  document.getElementById("drawerQuote").textContent = snippet ? `原文摘录：${snippet}` : "查看 Datasheet 原文区域。";
  document.getElementById("drawerPdfImg").src =
    `/api/datasheets/render?pdf=${encodeURIComponent(pdfFile)}&page=${encodeURIComponent(page)}&keyword=${encodeURIComponent(keyword || "")}&t=${Date.now()}`;
  document.getElementById("drawerBackdrop").classList.add("open");
  document.getElementById("pdfDrawer").classList.add("open");
}

function closePdfDrawer() {
  document.getElementById("drawerBackdrop").classList.remove("open");
  document.getElementById("pdfDrawer").classList.remove("open");
}
document.getElementById("closeDrawerBtn").addEventListener("click", closePdfDrawer);
document.getElementById("drawerBackdrop").addEventListener("click", closePdfDrawer);

function formatSubcircuitSummary(bi) {
  const parts = [];
  if (bi.design_vin_max) parts.push(`Vin=${bi.design_vin_max}V`);
  if (bi.vout_target) parts.push(`Vo=${bi.vout_target}V`);
  if (bi.iload_a) parts.push(`Io=${bi.iload_a}A`);
  if (bi.rtop_kohm && bi.rbot_kohm) parts.push(`FB=${bi.rtop_kohm}k/${bi.rbot_kohm}k`);
  if (bi.en_net) parts.push(`EN=${bi.en_net}`);
  return parts.join(" · ") || "-";
}

function renderAuditResult(data) {
  currentAudit = data;
  document.getElementById("kpiGrid").style.display = "grid";
  document.getElementById("bomEmptyState").style.display = "none";
  document.getElementById("bomTableWrap").style.display = "block";
  document.getElementById("exportBomBtn").disabled = !data.audit_id;

  document.getElementById("kpiTotal").textContent = `采纳 ${data.adopted_count}/${data.total_items} 项`;
  document.getElementById("kpiDist").textContent =
    `🟢 ${data.green_count} · 🟡 ${data.yellow_count} · 🟠 ${data.review_count || 0} · 🔴 ${data.red_count} (核价覆盖 ${data.priced_coverage_pct}%)`;
  document.getElementById("kpiSavingPct").textContent = `${data.cost_saving_pct}%`;
  document.getElementById("kpiSavingMoney").textContent =
    `¥${data.cost_before_cny.toFixed(2)} → ¥${data.cost_after_cny.toFixed(2)} (物料省 ¥${data.cost_saving_cny.toFixed(2)})`;
  document.getElementById("kpiEcoCount").textContent = `${data.eco_patch_total} 项已复验补丁`;
  document.getElementById("kpiModeSub").textContent = data.mode_label;
  document.getElementById("kpiLatency").textContent = `${data.elapsed_ms} ms`;
  document.getElementById("kpiCacheInfo").textContent = `${data.cache_stats.backend} · 命中率 ${data.cache_stats.hit_rate_pct}%`;

  const tbody = document.getElementById("bomTableBody");
  clearNode(tbody);

  data.items.forEach((entry, idx) => {
    const bi = entry.bom_item;
    const best = entry.best_candidate;
    const tr = el("tr", { className: "clickable", onClick: () => selectBomRow(idx, 0) }, [
      el("td", {}, el("strong", { text: bi.designator })),
      el("td", {}, [
        el("strong", { text: bi.mpn }),
        el("div", { style: { color: "var(--text-muted)", fontSize: "11.5px" }, text: `${bi.package || (best ? best.orig_package : "-")} · ¥${best ? best.orig_price_cny : "-"}` }),
      ]),
      el("td", { style: { fontSize: "12px", color: "#334155" }, text: formatSubcircuitSummary(bi) }),
      el("td", {}, best
        ? [
            el("strong", { text: best.cand_mpn }),
            el("div", { style: { color: "var(--text-muted)", fontSize: "11.5px" }, text: `${best.cand_manufacturer} · ¥${best.cand_price_cny}` }),
          ]
        : [entry.note || "未收录"]),
      el("td", {}, best ? el("span", { className: "badge badge-mod", text: best.mod_code }) : "-"),
      el("td", {}, makeBadge(entry.best_status)),
      el("td", {}, best
        ? el("span", {
            style: { color: entry.adopted ? "var(--green)" : "#64748b", fontWeight: entry.adopted ? "700" : "600" },
            text: entry.adopted ? `✅ 自动采纳 (x${bi.quantity})` : "🔒 保留原件 (需人工复核)",
          })
        : "-"),
      el("td", {
        style: { fontWeight: "700", color: best && best.price_saving_pct > 0 ? "var(--green)" : "var(--text-muted)" },
        text: best ? `-${best.price_saving_pct}%` : "-",
      }),
      el("td", {}, el("button", { className: "btn btn-sm", text: "物理验算" })),
    ]);
    tbody.appendChild(tr);
  });

  const targetIdx = selectedRowIndex >= 0 && selectedRowIndex < data.items.length ? selectedRowIndex : 0;
  selectBomRow(targetIdx, 0);
  refreshHealth();
}

function selectBomRow(rowIdx, candIdx) {
  selectedRowIndex = rowIdx;
  document.querySelectorAll("#bomTableBody tr").forEach((tr, i) => {
    tr.classList.toggle("selected", i === rowIdx);
  });

  const entry = currentAudit.items[rowIdx];
  const detailCard = document.getElementById("detailCard");
  if (!entry || !entry.all_candidates || entry.all_candidates.length === 0) {
    detailCard.style.display = "none";
    return;
  }
  detailCard.style.display = "block";
  const ev = entry.all_candidates[candIdx] || entry.all_candidates[0];

  document.getElementById("detailTitle").textContent =
    `${entry.bom_item.designator}：${ev.orig_mpn} (${ev.orig_package})  ↔  ${ev.cand_mpn} (${ev.cand_package})`;

  const badgeWrap = document.getElementById("detailBadgeWrap");
  clearNode(badgeWrap);
  const vBadge = makeVerifyBadge(ev.cand_verification_status || "VERIFIED");
  vBadge.style.marginRight = "6px";
  badgeWrap.appendChild(vBadge);
  badgeWrap.appendChild(el("span", { className: "badge badge-mod", style: { marginRight: "6px" }, text: ev.mod_desc }));
  badgeWrap.appendChild(makeBadge(ev.status));

  const switcher = document.getElementById("candSwitcher");
  clearNode(switcher);
  entry.all_candidates.forEach((c, ci) => {
    const scoreVal = currentMode === "max_saving" ? c.scores.max_saving : c.scores.zero_mod;
    const chip = el("button", { className: `cand-chip ${ci === candIdx ? "active" : ""}`, onClick: () => selectBomRow(rowIdx, ci) }, [
      `${c.cand_mpn} `,
      makeBadge(c.status),
      el("span", { style: { color: "#475569", fontSize: "11.5px", marginLeft: "4px" }, text: `¥${c.cand_price_cny} · 评分 ${scoreVal}` }),
    ]);
    switcher.appendChild(chip);
  });

  const adviceBox = document.getElementById("adviceBox");
  const adviceCls = ev.status === "GREEN" ? "advice-GREEN" : ev.status === "RED" ? "advice-RED" : "advice-YELLOW";
  adviceBox.className = `advice-box ${adviceCls}`;
  clearNode(adviceBox);
  adviceBox.appendChild(el("strong", { text: "CA-ZDSA v2.2 工程预审结论：" }));
  adviceBox.appendChild(document.createTextNode(ev.engineering_advice || ""));

  const ecoPanel = document.getElementById("ecoPanel");
  const ecoList = document.getElementById("ecoList");
  clearNode(ecoList);
  if (ev.eco_patches && ev.eco_patches.length > 0 && ev.status !== "RED") {
    ecoPanel.style.display = "block";
    ev.eco_patches.forEach((p) => {
      ecoList.appendChild(
        el("div", { className: "eco-item" }, [
          el("span", {
            className: `badge ${p.verified ? "badge-GREEN" : "badge-REVIEW_REQUIRED"}`,
            style: { marginRight: "6px" },
            text: p.verified ? "已通过最坏工况复验" : "需人工工程复核",
          }),
          el("strong", { text: `[${p.type}] ${p.target}：` }),
          p.action,
        ])
      );
    });
  } else {
    ecoPanel.style.display = "none";
  }

  const subBox = document.getElementById("subcircuitBox");
  const subBody = document.getElementById("subcircuitTableBody");
  clearNode(subBody);
  if (ev.subcircuit_checks && ev.subcircuit_checks.length > 0) {
    subBox.style.display = "block";
    ev.subcircuit_checks.forEach((chk) => {
      subBody.appendChild(
        el("tr", {}, [
          el("td", {}, [
            el("code", { style: { fontSize: "11px", color: "#1d4ed8" }, text: chk.rule_id || "-" }),
            el("div", {}, el("strong", { text: chk.dimension })),
          ]),
          el("td", { style: { fontFamily: "Consolas,monospace", fontSize: "12px", color: "#1e293b" }, text: chk.formula }),
          el("td", {}, el("strong", { text: chk.result })),
          el("td", {}, makeBadge(chk.status)),
          el("td", { style: { fontSize: "12px", color: "#475569" }, text: chk.detail }),
        ])
      );
    });
  } else {
    subBox.style.display = "none";
  }

  const paramBody = document.getElementById("paramTableBody");
  clearNode(paramBody);
  ev.param_comparisons.forEach((p) => {
    paramBody.appendChild(
      el("tr", {}, [
        el("td", {}, [
          el("strong", { text: p.param_label }),
          el("span", { style: { fontSize: "10.5px", color: "#64748b", marginLeft: "4px" }, text: `[${p.rating_type || "REC"}]` }),
          el("div", { style: { fontSize: "11.5px", color: "var(--text-muted)" }, text: p.note }),
        ]),
        el("td", {}, [
          el("strong", { text: p.orig.value }),
          el("button", {
            className: "page-btn",
            text: `P.${p.orig.page} 溯源`,
            onClick: () => openPdfDrawer(p.orig.pdf, p.orig.page, p.orig.keyword, p.orig.snippet, `${ev.orig_mpn} · ${p.param_label}`),
          }),
        ]),
        el("td", {}, [
          el("strong", { text: p.cand.value }),
          el("button", {
            className: "page-btn",
            text: `P.${p.cand.page} 溯源`,
            onClick: () => openPdfDrawer(p.cand.pdf, p.cand.page, p.cand.keyword, p.cand.snippet, `${ev.cand_mpn} · ${p.param_label}`),
          }),
        ]),
        el("td", {}, makeBadge(p.status)),
      ])
    );
  });

  const pinBody = document.getElementById("pinTableBody");
  clearNode(pinBody);
  ev.pin_comparisons.forEach((pin) => {
    pinBody.appendChild(
      el("tr", {}, [
        el("td", {}, el("strong", { text: `Pin ${pin.pin_number}` })),
        el("td", {}, [
          `${pin.orig_name} `,
          el("span", { style: { color: "#64748b", fontSize: "11px" }, text: `(${pin.orig_role})` }),
          el("button", {
            className: "page-btn",
            text: `P.${pin.orig_page}`,
            onClick: () => openPdfDrawer(ev.orig_pdf, pin.orig_page, pin.orig_name, `Pin ${pin.pin_number}: ${pin.orig_name}`, `${ev.orig_mpn} · Pin ${pin.pin_number}`),
          }),
        ]),
        el("td", {}, [
          `${pin.cand_name} `,
          el("span", { style: { color: "#64748b", fontSize: "11px" }, text: `(${pin.cand_role})` }),
          el("button", {
            className: "page-btn",
            text: `P.${pin.cand_page}`,
            onClick: () => openPdfDrawer(ev.cand_pdf, pin.cand_page, pin.cand_name, `Pin ${pin.pin_number}: ${pin.cand_name}`, `${ev.cand_mpn} · Pin ${pin.pin_number}`),
          }),
        ]),
        el("td", {}, makeBadge(pin.status)),
      ])
    );
  });
}

async function runDemoBom() {
  lastUploadedFile = null;
  const btn = document.getElementById("demoBomBtn");
  btn.disabled = true;
  btn.textContent = "正在执行 v2.2 物理预审...";
  try {
    const res = await fetch(`/api/bom/demo?mode=${encodeURIComponent(currentMode)}`, { method: "POST" });
    const data = await res.json();
    renderAuditResult(data);
  } finally {
    btn.disabled = false;
    btn.textContent = "加载工业控制板演示 BOM";
  }
}

async function runUploadedBom(file) {
  lastUploadedFile = file;
  const fd = new FormData();
  fd.append("file", file);
  fd.append("mode", currentMode);
  const res = await fetch("/api/bom/audit", { method: "POST", body: fd });
  if (!res.ok) {
    const err = await res.json().catch(() => ({}));
    alert(err.detail || "BOM 解析失败");
    return;
  }
  const data = await res.json();
  renderAuditResult(data);
}

document.getElementById("demoBomBtn").addEventListener("click", runDemoBom);
document.getElementById("uploadBomBtn").addEventListener("click", () => document.getElementById("bomFileInput").click());
document.getElementById("bomFileInput").addEventListener("change", async (e) => {
  const file = e.target.files[0];
  if (!file) return;
  await runUploadedBom(file);
  e.target.value = "";
});

document.getElementById("exportBomBtn").addEventListener("click", () => {
  if (!currentAudit || !currentAudit.audit_id) return;
  window.location.href = `/api/bom/export/${encodeURIComponent(currentAudit.audit_id)}`;
});

// TAB 2: PDF 多模态入库（携带工程师口令，纯 DOM 安全渲染）
document.getElementById("ingestForm").addEventListener("submit", async (e) => {
  e.preventDefault();
  const file = document.getElementById("pdfFileInput").files[0];
  if (!file) return;
  const engKey = getEngineerKey();
  if (!engKey) {
    alert("请输入工程师权限口令 (X-Engineer-Key) 后再执行入库操作");
    return;
  }
  const btn = document.getElementById("ingestSubmitBtn");
  btn.disabled = true;
  btn.textContent = "正在执行关键页抽取与四道防错核验...";
  try {
    const fd = new FormData();
    fd.append("file", file);
    fd.append("hint_mpn", document.getElementById("hintMpnInput").value.trim());
    fd.append("origin_type", document.getElementById("originTypeSelect").value);

    const res = await fetch("/api/datasheets/ingest", {
      method: "POST",
      headers: { "X-Engineer-Key": engKey },
      body: fd,
    });
    const data = await res.json().catch(() => ({}));
    if (!res.ok) {
      alert(typeof data.detail === "string" ? data.detail : JSON.stringify(data.detail || "解析失败"));
      return;
    }

    document.getElementById("ingestResultArea").style.display = "block";
    const stepsWrap = document.getElementById("pipelineSteps");
    clearNode(stepsWrap);
    const pagesStr = data.locator.selected_pages.map((p) => `P.${p.page}`).join(", ");
    const stepDefs = [
      ["① 关键页定位", `锁定 ${pagesStr} / 共 ${data.locator.total_pages} 页（省 ${data.locator.token_saving_pct}% Token）`],
      ["② 多模态/规则抽取", `${data.extractor_mode}（${data.elapsed_ms} ms）`],
      ["③ 器件识别与归一化", `${data.mpn} · ${data.category} · ${data.package}`],
    ];
    stepDefs.forEach(([t, v]) => {
      stepsWrap.appendChild(el("div", { className: "step-box done" }, [el("div", { className: "step-title", text: t }), el("div", { className: "step-val", text: v })]));
    });
    stepsWrap.appendChild(
      el("div", { className: "step-box done" }, [
        el("div", { className: "step-title", text: "④ 四道防错与原文反查门禁" }),
        el("div", { className: "step-val" }, [makeVerifyBadge(data.verification_status), ` (${data.extracted_specs_count}参数/${data.extracted_pinouts_count}引脚)`]),
      ])
    );

    const tbody = document.getElementById("ingestSpecsBody");
    clearNode(tbody);
    data.specs.forEach((sp) => {
      tbody.appendChild(
        el("tr", {}, [
          el("td", {}, el("code", { text: sp.param_key })),
          el("td", { text: sp.param_label }),
          el("td", {}, el("strong", { text: `${sp.value_text} ${sp.unit}` })),
          el("td", {}, el("button", {
            className: "page-btn",
            text: `P.${sp.page_number} 原文高亮`,
            onClick: () => openPdfDrawer(data.datasheet_file, sp.page_number, sp.highlight_keyword || sp.value_text, sp.evidence_snippet, `${data.mpn} · ${sp.param_label}`),
          })),
          el("td", { style: { fontSize: "12px", color: "var(--text-muted)" }, text: sp.evidence_snippet }),
        ])
      );
    });
    refreshHealth();
  } finally {
    btn.disabled = false;
    btn.textContent = "启动多模态解析并入库 RDS";
  }
});

// TAB 3: RDS 芯片库（纯 DOM 渲染，彻底消除存储型 XSS）
async function loadLibrary() {
  const cat = document.getElementById("libCategoryFilter").value;
  const url = cat ? `/api/components?category=${encodeURIComponent(cat)}` : "/api/components";
  const res = await fetch(url);
  const items = await res.json();
  const tbody = document.getElementById("libTableBody");
  clearNode(tbody);

  items.forEach((c) => {
    const pinTag = c.partial_pinout ? "子集引脚" : `全${c.pin_count}脚`;
    const statusCellChildren = [makeVerifyBadge(c.verification_status)];
    if (c.verification_status === "EXTRACTED_UNVERIFIED") {
      statusCellChildren.push(
        el("button", {
          className: "btn btn-sm",
          style: { marginLeft: "6px" },
          text: "工程师核验激活",
          onClick: async () => {
            const key = getEngineerKey() || prompt("请输入工程师权限口令 (X-Engineer-Key)：") || "";
            if (!key.trim()) return;
            const r = await fetch(`/api/components/${encodeURIComponent(c.id)}/verify`, {
              method: "POST",
              headers: { "X-Engineer-Key": key.trim() },
            });
            if (!r.ok) {
              const err = await r.json().catch(() => ({}));
              alert(typeof err.detail === "string" ? err.detail : JSON.stringify(err.detail || "核验未通过"));
              return;
            }
            await loadLibrary();
            refreshHealth();
          },
        })
      );
    }

    tbody.appendChild(
      el("tr", {}, [
        el("td", {}, el("strong", { text: c.mpn })),
        el("td", { text: c.manufacturer }),
        el("td", {}, makeOriginBadge(c.origin_type)),
        el("td", { text: c.category }),
        el("td", { text: `${c.package} (${pinTag})` }),
        el("td", { text: `¥${Number(c.unit_price_cny || 0).toFixed(2)}` }),
        el("td", {}, statusCellChildren),
        el("td", {}, [
          el("button", { className: "page-btn", text: "P.2 规格", onClick: () => openPdfDrawer(c.datasheet_file, 2, "", c.integrity_notes, `${c.mpn} 规格页`) }),
          el("button", { className: "page-btn", text: "P.3 引脚", onClick: () => openPdfDrawer(c.datasheet_file, 3, "", c.integrity_notes, `${c.mpn} 引脚页`) }),
        ]),
      ])
    );
  });
}

document.getElementById("libCategoryFilter").addEventListener("change", loadLibrary);
document.getElementById("refreshLibBtn").addEventListener("click", loadLibrary);

refreshHealth();
