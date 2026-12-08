"""
元器件入库四道治本防错闸门 (Component Integrity & Anti-Hallucination Provenance Gate)
所有入库通道（预置种子库、批量导入脚本、前端多模态 PDF 解析流水线）强制调用：
  Gate 1: 封装物理引脚数一致性与 {1..N} 全引脚完整性校验
  Gate 2: 有源芯片电源/地 (Power & Ground) 基本拓扑存在性校验
  Gate 3: 电气与热参数物理单调性校验（隔离推荐工作上限与绝对极限、环温与结温）
  Gate 4: PDF 原文页码与文本双向反查校验（杜绝 AI 编造参数/引脚或抄错页码）
"""
from __future__ import annotations

import math
import re
from pathlib import Path
from typing import Any

import pymupdf as fitz

KNOWN_PACKAGE_PINS: dict[str, int] = {
    "SOT-223": 3,
    "SOT-89": 3,
    "TO-252": 3,
    "SOT-23-3": 3,
    "SOT-23-5": 5,
    "SOT-23-6": 6,
    "TO-263-5": 5,
    "SOIC-8": 8,
    "SOIC-8-EP": 8,
    "SOP-8": 8,
    "ESOP-8": 8,
    "MSOP-8": 8,
    "DIP-8": 8,
    "SOP-16": 16,
    "SOIC-16": 16,
    "SSOP-28": 28,
    "TSSOP-28": 28,
    "LQFP-48": 48,
    "LQFP-64": 64,
}

POWER_ROLES = {"VIN", "VCC", "VDD", "VBAT", "VS", "VP"}
GROUND_ROLES = {"GND", "VSS", "PGND", "AGND", "VEE"}


def infer_package_pin_count(package: str) -> int | None:
    pkg = (package or "").strip().upper()
    if pkg in KNOWN_PACKAGE_PINS:
        return KNOWN_PACKAGE_PINS[pkg]
    m = re.search(r"-(\d+)(?:-EP)?$", pkg)
    if m:
        return int(m.group(1))
    return None


def validate_component_record(
    record: dict[str, Any],
    pdf_path: Path | None = None,
    trusted_source: bool = False,
) -> dict[str, Any]:
    """
    校验元器件记录的物理自洽性、引脚完整性与 PDF 原文真实性。
    返回:
      {
        "verification_status": "VERIFIED" | "EXTRACTED_UNVERIFIED" | "INCOMPLETE",
        "partial_pinout": bool,
        "hard_errors": list[str],
        "warnings": list[str],
        "integrity_notes": str,
      }
    """
    hard_errors: list[str] = []
    warnings: list[str] = []
    partial_pinout = False

    mpn = str(record.get("mpn") or "").strip()
    package = str(record.get("package") or "").strip()
    category = str(record.get("category") or "").strip()
    pin_count = int(record.get("pin_count") or 0)
    specs = record.get("specs") or []
    pinouts = record.get("pinouts") or []

    if not mpn:
        hard_errors.append("缺少器件型号 MPN")

    # ---------------- Gate 1: 封装物理引脚数与引脚集合校验 ----------------
    inferred_pins = infer_package_pin_count(package)
    if inferred_pins is not None and pin_count != inferred_pins:
        hard_errors.append(f"封装 {package} 物理引脚数应为 {inferred_pins}，但记录声明 pin_count={pin_count}")
    if pin_count <= 0:
        hard_errors.append(f"非法引脚总数 pin_count={pin_count}")

    if not pinouts:
        hard_errors.append("引脚定义表为空（禁止无引脚数据入库为已核验）")
    else:
        pin_nums: list[int] = []
        roles: set[str] = set()
        for p in pinouts:
            if isinstance(p, (list, tuple)):
                pnum, _pname, _pfunc, role = int(p[0]), str(p[1]), str(p[2]), str(p[3])
            else:
                pnum = int(p["pin_number"])
                role = str(p.get("canonical_role") or p.get("pin_name") or "")
            pin_nums.append(pnum)
            roles.add(role.strip().upper())

        if len(pin_nums) != len(set(pin_nums)):
            hard_errors.append("引脚表中存在重复的引脚编号")
        invalid_nums = [n for n in pin_nums if n < 1 or (pin_count > 0 and n > pin_count)]
        if invalid_nums:
            hard_errors.append(f"存在越界引脚编号: {invalid_nums} (合法范围 1..{pin_count})")

        if pin_count > 0 and set(pin_nums) != set(range(1, pin_count + 1)):
            partial_pinout = True
            if pin_count <= 8:
                hard_errors.append(f"8脚及以下芯片({package})必须 100% 录齐全部引脚 1..{pin_count}，当前仅录入 {sorted(set(pin_nums))}")
            else:
                warnings.append(f"多引脚封装({package}, {pin_count}p)当前仅录入 {len(set(pin_nums))} 个关键引脚，已标记 partial_pinout=True（禁止直判 L0 原位替换）")

        # ---------------- Gate 2: 电源与地基本拓扑校验 ----------------
        if not (roles & POWER_ROLES):
            hard_errors.append(f"引脚表缺少供电引脚角色 (期望包含 {sorted(POWER_ROLES)} 之一)")
        if not (roles & GROUND_ROLES):
            hard_errors.append(f"引脚表缺少接地引脚角色 (期望包含 {sorted(GROUND_ROLES)} 之一)")

    # ---------------- Gate 3: 电气与热参数物理单调性校验 ----------------
    spec_nums: dict[str, float] = {}
    if not specs:
        hard_errors.append("电气参数表为空")

    for sp in specs:
        if isinstance(sp, (list, tuple)):
            key = str(sp[0])
            vnum = sp[2]
        else:
            key = str(sp["param_key"])
            vnum = sp.get("value_num")
        if vnum is not None:
            try:
                fval = float(vnum)
                if not math.isfinite(fval):
                    hard_errors.append(f"参数 {key} 存在非有限数值 {vnum}")
                else:
                    spec_nums[key] = fval
            except (TypeError, ValueError):
                hard_errors.append(f"参数 {key} 数值无法解析: {vnum}")

    vin_min = spec_nums.get("vin_min")
    vin_max = spec_nums.get("vin_max")
    vin_abs = spec_nums.get("vin_abs_max")

    if vin_min is None or vin_max is None:
        warnings.append("缺少推荐工作电压上下限 vin_min / vin_max")
    else:
        if vin_min <= 0 or vin_max <= 0 or vin_min > vin_max:
            hard_errors.append(f"工作电压区间违背物理单调性: vin_min={vin_min}V, vin_max={vin_max}V")
        if vin_abs is not None and vin_abs < vin_max:
            hard_errors.append(f"绝对最大耐压 vin_abs_max({vin_abs}V) 小于推荐工作上限 vin_max({vin_max}V)")

    if category in ("LDO", "DC-DC-Fixed"):
        vout = spec_nums.get("vout")
        if vout is None or vout <= 0:
            hard_errors.append(f"固定输出稳压器({category})缺少正值 vout")
        elif vin_max is not None and vout >= vin_max:
            hard_errors.append(f"降压稳压器输出电压 vout({vout}V) 不得大于或等于最大输入电压 vin_max({vin_max}V)")
    elif category == "DC-DC-Adj":
        vref = spec_nums.get("vref")
        if vref is None or not (0.3 <= vref <= 3.0):
            hard_errors.append(f"可调稳压器缺少合法反馈基准电压 vref (当前: {vref})")

    t_min = spec_nums.get("temp_min")
    t_amb_max = spec_nums.get("temp_max")
    tj_max = spec_nums.get("tj_max")
    if t_min is not None and t_amb_max is not None:
        if t_min < -65 or t_amb_max > 175 or t_min >= t_amb_max:
            hard_errors.append(f"工作温度区间异常: [{t_min}, {t_amb_max}] °C")
    if t_amb_max is not None and tj_max is not None and tj_max < t_amb_max:
        hard_errors.append(f"极限结温 tj_max({tj_max}°C) 不得低于推荐工作环温上限 temp_max({t_amb_max}°C)")

    # ---------------- Gate 4: PDF 原文页码与文本双向反查防幻觉校验 ----------------
    if pdf_path is not None and pdf_path.exists():
        doc = fitz.open(pdf_path.as_posix())
        total_pages = len(doc)
        page_texts = {i + 1: (doc[i].get_text("text") or "") for i in range(total_pages)}
        doc.close()

        for sp in specs:
            if isinstance(sp, (list, tuple)):
                key, vtext, pg, snippet, kw = str(sp[0]), str(sp[3]), int(sp[6]), str(sp[7]), str(sp[8])
            else:
                key = str(sp["param_key"])
                vtext = str(sp.get("value_text") or "")
                pg = int(sp.get("page_number") or 1)
                snippet = str(sp.get("evidence_snippet") or "")
                kw = str(sp.get("highlight_keyword") or vtext)
            if pg < 1 or pg > total_pages:
                hard_errors.append(f"参数 {key} 溯源页码 P.{pg} 越界 (PDF 共 {total_pages} 页)")
                continue
            txt = page_texts[pg]
            norm_txt = " ".join(txt.lower().split())
            probe = kw.strip() or vtext.strip()
            val_hit = bool(probe and (probe.lower() in txt.lower() or vtext.strip().lower() in txt.lower()))
            if not val_hit:
                warnings.append(f"参数 {key} 数值 '{probe}' 未在 PDF 第 {pg} 页原文文本中直接命中，需人工复核")
                continue

            # 进一步验证参数与数值的上下文关联（防页面无关数字误匹配）
            norm_snip = " ".join(snippet.lower().split())
            snippet_hit = bool(norm_snip and len(norm_snip) >= 8 and norm_snip[:36] in norm_txt)
            if not snippet_hit:
                # 若未提供完整可匹配的原文句段，则要求参数键或其语义锚词与数值出现在同一行或相邻窗口
                anchor_map = {
                    "vin_min": ("vin", "input", "supply", "vdd"),
                    "vin_max": ("vin", "input", "supply", "vdd"),
                    "vin_abs_max": ("abs", "maximum", "vin", "input", "supply"),
                    "vout": ("vout", "output"),
                    "vref": ("vref", "vfb", "vsense", "reference", "feedback"),
                    "vref_tol_pct": ("tol", "accuracy", "reference", "vref", "vsense"),
                    "iout_max": ("iout", "current", "load"),
                    "dropout_v": ("dropout",),
                    "fsw": ("freq", "fsw", "oscillator", "khz", "mhz"),
                    "en_active_high": ("en", "on/off", "enable", "active"),
                    "en_vmax": ("en", "on/off", "enable", "ena"),
                    "r_theta_ja": ("theta", "thermal", "rθja", "°c/w"),
                    "cout_mlcc_ok": ("mlcc", "ceramic", "esr", "tantalum", "capacitor"),
                    "temp_min": ("temp", "operating", "ambient", "junction"),
                    "temp_max": ("temp", "operating", "ambient", "junction"),
                    "tj_max": ("tj", "junction", "maximum"),
                }
                anchors = (key.lower(),) + anchor_map.get(key.lower(), ())
                lines = [ln.lower() for ln in txt.splitlines() if ln.strip()]
                bound_hit = False
                p_low = probe.lower()
                v_low = vtext.strip().lower()
                for idx_l, ln in enumerate(lines):
                    if (p_low and p_low in ln) or (v_low and v_low in ln):
                        window = " ".join(lines[max(0, idx_l - 1) : min(len(lines), idx_l + 2)])
                        if any(a in window for a in anchors):
                            bound_hit = True
                            break
                if not bound_hit:
                    warnings.append(
                        f"参数 {key} 数值 '{probe}' 虽在 P.{pg} 出现，但未与参数语义上下文关联命中，需人工复核"
                    )

        for p in pinouts:
            if isinstance(p, (list, tuple)):
                pnum, pname, pg = int(p[0]), str(p[1]), int(p[4])
            else:
                pnum = int(p["pin_number"])
                pname = str(p["pin_name"])
                pg = int(p.get("page_number") or 1)
            if pg < 1 or pg > total_pages:
                hard_errors.append(f"引脚 Pin {pnum}({pname}) 溯源页码 P.{pg} 越界 (PDF 共 {total_pages} 页)")
                continue
            txt = page_texts[pg]
            if pname.strip() and pname.strip().lower() not in txt.lower():
                warnings.append(f"引脚 Pin {pnum} 名称 '{pname}' 未在 PDF 第 {pg} 页原文文本中命中，需人工复核")
    else:
        warnings.append("尚未绑定本地可反查的 PDF 手册文件")

    if hard_errors:
        status = "INCOMPLETE"
    elif warnings and not trusted_source:
        status = "EXTRACTED_UNVERIFIED"
    elif not trusted_source:
        status = "EXTRACTED_UNVERIFIED"
    else:
        # trusted_source=True 时，若存在原文反查失配也不允许直接标 VERIFIED（除了 partial_pinout 明确告警外）
        non_partial_warnings = [w for w in warnings if "partial_pinout" not in w]
        status = "VERIFIED" if not non_partial_warnings else "EXTRACTED_UNVERIFIED"

    notes_parts = [f"[ERROR] {e}" for e in hard_errors] + [f"[WARN] {w}" for w in warnings]
    return {
        "verification_status": status,
        "partial_pinout": partial_pinout,
        "hard_errors": hard_errors,
        "warnings": warnings,
        "integrity_notes": " | ".join(notes_parts) if notes_parts else "4道入库防错与PDF原文反查全部通过",
    }
