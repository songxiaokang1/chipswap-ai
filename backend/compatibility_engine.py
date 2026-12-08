from __future__ import annotations

import csv
import io
import json
import math
import re
import time
import zipfile
from typing import Any

import httpx
import openpyxl
from sqlalchemy import func
from sqlalchemy.orm import Session

from backend.ca_zdsa_engine import RULE_ENGINE_VERSION, run_ca_zdsa_verification
from backend.cache import cache, compute_digest, make_pair_cache_key
from backend.config import settings
from backend.database import BomAudit, Component
from backend.workflow_engine import (
    build_bench_test_checklist,
    evaluate_package_match,
    get_verification_scope,
    normalize_package_preference,
)


def _pick_col(row: dict[str, Any], candidates: list[str], default: str = "") -> str:
    lower_map = {str(k).strip().lower(): v for k, v in row.items() if k is not None}
    for cand in candidates:
        val = lower_map.get(cand.lower())
        if val is not None and str(val).strip() != "":
            return str(val).strip()
    return default


def parse_unit_float(raw: str, kind: str, field_name: str, errors: list[str]) -> float | None:
    """
    带物理单位换算与严格有限性校验的解析器（彻底修复 350mA / 10kΩ / 4.7µH 被静默丢弃以及 inf/NaN 注入漏洞）。
    区分空字符串（返回 None，不报错）与非法格式（返回 None 并追加精确字段错误到 errors）。
    """
    if raw is None:
        return None
    s = str(raw).strip()
    if s == "" or s == "-":
        return None

    # 拦截 inf / nan 文本
    if re.match(r"^[+-]?(?:inf|infinity|nan)$", s, re.IGNORECASE):
        errors.append(f"字段 {field_name}='{s}' 非法（禁止无穷大或 NaN）")
        return None

    m = re.match(r"^([+-]?\d+(?:\.\d+)?(?:[eE][+-]?\d+)?)\s*([a-zA-ZµμΩ°/]*)$", s)
    if not m:
        errors.append(f"字段 {field_name}='{s}' 格式无法解析")
        return None

    try:
        val = float(m.group(1))
    except ValueError:
        errors.append(f"字段 {field_name}='{s}' 数值非法")
        return None

    if not math.isfinite(val):
        errors.append(f"字段 {field_name}='{s}' 数值溢出非有限")
        return None

    unit = m.group(2).strip().replace("μ", "u").replace("µ", "u").replace("Ω", "ohm").replace("°", "")
    ul = unit.lower()

    if kind == "voltage":
        if ul in ("", "v"):
            return val
        if ul == "mv":
            return val / 1000.0
        errors.append(f"电压字段 {field_name} 单位 '{unit}' 不受支持")
        return None

    if kind == "current":
        if ul in ("", "a"):
            return val
        if ul == "ma":
            return val / 1000.0
        if ul == "ua":
            return val / 1_000_000.0
        errors.append(f"电流字段 {field_name} 单位 '{unit}' 不受支持")
        return None

    if kind == "resistance_kohm":
        # 默认无单位或 k / kohm 均视为 kΩ；若显式写 ohm / R 则除以 1000；M / Mohm 乘以 1000
        if ul in ("", "k", "kohm"):
            return val
        if ul in ("ohm", "r"):
            return val / 1000.0
        if unit.startswith("M") or ul == "mohm":
            return val * 1000.0
        errors.append(f"电阻字段 {field_name} 单位 '{unit}' 不受支持")
        return None

    if kind == "inductance_uh":
        if ul in ("", "uh", "u"):
            return val
        if ul == "mh":
            return val * 1000.0
        if ul == "nh":
            return val / 1000.0
        errors.append(f"电感字段 {field_name} 单位 '{unit}' 不受支持")
        return None

    if kind == "temp":
        if ul in ("", "c"):
            return val
        errors.append(f"温度字段 {field_name} 单位 '{unit}' 不受支持")
        return None

    return val


def escape_like_literal(text: str) -> str:
    """转义 SQL LIKE 通配符 (\\, %, _)，防止用户输入被当作通配符误匹配无关器件"""
    return text.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


def match_component_by_mpn(db: Session, raw_mpn: str) -> tuple[Component | None, list[str]]:
    """严格精确匹配优先（禁用通配符），其次转义后安全前缀匹配"""
    q = (raw_mpn or "").strip()
    if not q:
        return None, []
    exact = db.query(Component).filter(func.lower(Component.mpn) == q.lower()).first()
    if exact:
        return exact, []
    # 拒绝纯通配符或过短字符串触发大范围前缀匹配
    if len(q) < 3 or set(q).issubset({"%", "_", "*", "?"}):
        return None, []
    escaped_prefix = escape_like_literal(q.lower()) + "%"
    prefix_hits = (
        db.query(Component)
        .filter(func.lower(Component.mpn).like(escaped_prefix, escape="\\"))
        .all()
    )
    if len(prefix_hits) == 1:
        return prefix_hits[0], []
    if len(prefix_hits) > 1:
        return None, [h.mpn for h in prefix_hits]
    return None, []


def parse_quantity(raw: str, errors: list[str]) -> int:
    s = str(raw if raw is not None else "1").strip()
    if s == "":
        return 1
    if re.match(r"^[+-]?(?:inf|infinity|nan)$", s, re.IGNORECASE):
        errors.append(f"数量 Quantity='{s}' 非法")
        return 1
    # 仅允许正整数文本（兼容 Excel 整数单元格读出的 '3.0'，严格拒绝 '1.5' 等小数）
    if not re.match(r"^\+?\d+(?:\.0+)?$", s):
        errors.append(f"数量 Quantity='{s}' 必须为正整数（禁止小数或负数）")
        return 1
    try:
        ival = int(s.split(".", 1)[0])
        if ival <= 0 or ival > 1_000_000:
            errors.append(f"数量 Quantity='{s}' 超出合法正整数范围 (1..1000000)")
            return 1
        return ival
    except (ValueError, OverflowError):
        errors.append(f"数量 Quantity='{s}' 无法解析为整数")
        return 1


def parse_bom_bytes(content: bytes, filename: str) -> list[dict[str, Any]]:
    if len(content) > settings.MAX_BOM_BYTES:
        raise ValueError(f"BOM 文件体积超过限制（最大 {round(settings.MAX_BOM_BYTES / (1024 * 1024), 1)} MB）")

    rows: list[dict[str, Any]] = []
    if filename.lower().endswith(".xlsx"):
        # 防 Zip Bomb：先检查 XLSX 压缩包内总解压体积
        try:
            with zipfile.ZipFile(io.BytesIO(content)) as zf:
                total_uncompressed = sum(info.file_size for info in zf.infolist())
                if total_uncompressed > settings.MAX_XLSX_UNCOMPRESSED_BYTES:
                    raise ValueError(
                        f"XLSX 解压后体积 ({total_uncompressed} bytes) 超过安全上限 ({settings.MAX_XLSX_UNCOMPRESSED_BYTES} bytes)"
                    )
        except zipfile.BadZipFile as exc:
            raise ValueError("非法或损坏的 XLSX 文件") from exc

        wb = openpyxl.load_workbook(io.BytesIO(content), read_only=True, data_only=True)
        try:
            ws = wb.active
            row_iter = ws.iter_rows(max_row=settings.MAX_BOM_ROWS + 2, max_col=settings.MAX_BOM_COLS, values_only=True)
            header_row = next(row_iter, None)
            if not header_row:
                return []
            headers = [str(h).strip() if h is not None else f"col_{i}" for i, h in enumerate(header_row)]
            for r_idx, r in enumerate(row_iter, start=1):
                if r_idx > settings.MAX_BOM_ROWS:
                    raise ValueError(f"BOM 行数超过最大限制 ({settings.MAX_BOM_ROWS} 行)")
                if not any(v is not None and str(v).strip() for v in r):
                    continue
                rows.append(dict(zip(headers, r)))
        finally:
            wb.close()
    else:
        text = content.decode("utf-8-sig", errors="replace")
        reader = csv.DictReader(io.StringIO(text))
        for r_idx, r in enumerate(reader, start=1):
            if r_idx > settings.MAX_BOM_ROWS:
                raise ValueError(f"BOM 行数超过最大限制 ({settings.MAX_BOM_ROWS} 行)")
            rows.append(r)

    parsed_items: list[dict[str, Any]] = []
    for idx, row in enumerate(rows, start=1):
        mpn = _pick_col(row, ["mpn", "manufacturer part", "part number", "型号", "器件型号", "value"])
        if not mpn:
            continue
        row_errors: list[str] = []
        designator = _pick_col(row, ["designator", "reference", "位号", "ref"], f"U{idx}")
        package = _pick_col(row, ["package", "footprint", "封装"], "")
        comment = _pick_col(row, ["comment", "description", "备注", "说明"], "")
        qty = parse_quantity(_pick_col(row, ["quantity", "qty", "数量"], "1"), row_errors)

        parsed_items.append(
            {
                "row_number": idx + 1,
                "designator": designator,
                "mpn": mpn,
                "package": package,
                "quantity": qty,
                "comment": comment,
                "design_vin_max": parse_unit_float(_pick_col(row, ["design_vin_max", "vin_max", "工作电压", "supply_voltage"]), "voltage", "Design_Vin_Max", row_errors),
                "vout_target": parse_unit_float(_pick_col(row, ["vout_target", "输出电压", "target_vout"]), "voltage", "Vout_Target", row_errors),
                "iload_a": parse_unit_float(_pick_col(row, ["iload_a", "负载电流", "load_current"]), "current", "Iload_A", row_errors),
                "tamb_c": parse_unit_float(_pick_col(row, ["tamb_c", "环境温度", "ambient_temp"]), "temp", "Tamb_C", row_errors),
                "rtop_kohm": parse_unit_float(_pick_col(row, ["rtop_kohm", "反馈上电阻", "r_top"]), "resistance_kohm", "Rtop_kohm", row_errors),
                "rbot_kohm": parse_unit_float(_pick_col(row, ["rbot_kohm", "反馈下电阻", "r_bot"]), "resistance_kohm", "Rbot_kohm", row_errors),
                "inductor_uh": parse_unit_float(_pick_col(row, ["inductor_uh", "电感值", "l_uh"]), "inductance_uh", "Inductor_uH", row_errors),
                "cout_type": _pick_col(row, ["cout_type", "输出电容类型", "cap_type"]),
                "en_net": _pick_col(row, ["en_net", "使能网络", "enable_net"]),
                "mcu_io_v": parse_unit_float(_pick_col(row, ["mcu_io_v", "控制电平", "io_voltage"]), "voltage", "MCU_IO_V", row_errors),
                "input_errors": row_errors,
            }
        )
    return parsed_items


def _specs_map(comp: Component) -> dict[str, dict[str, Any]]:
    return {
        s.param_key: {
            "param_key": s.param_key,
            "param_label": s.param_label,
            "rating_type": getattr(s, "rating_type", "RECOMMENDED"),
            "value_num": s.value_num,
            "value_text": s.value_text,
            "unit": s.unit,
            "test_condition": s.test_condition,
            "page_number": s.page_number,
            "evidence_snippet": s.evidence_snippet,
            "highlight_keyword": s.highlight_keyword or s.value_text,
        }
        for s in comp.specs
    }


def _pinouts_map(comp: Component) -> dict[int, dict[str, Any]]:
    return {
        p.pin_number: {
            "pin_number": p.pin_number,
            "pin_name": p.pin_name,
            "pin_function": p.pin_function,
            "canonical_role": p.canonical_role,
            "page_number": p.page_number,
        }
        for p in comp.pinouts
    }


def _component_fingerprint(comp: Component) -> str:
    parts = [
        f"{comp.mpn}|{comp.package}|{comp.pin_count}|{comp.unit_price_cny}|"
        f"{getattr(comp, 'verification_status', 'VERIFIED')}|{getattr(comp, 'partial_pinout', False)}"
    ]
    for s in comp.specs:
        parts.append(f"S:{s.param_key}={s.value_num}:{s.value_text}:{s.page_number}")
    for p in comp.pinouts:
        parts.append(f"P:{p.pin_number}={p.pin_name}:{p.canonical_role}:{p.page_number}")
    import hashlib
    return hashlib.sha256(";".join(sorted(parts)).encode("utf-8")).hexdigest()[:16]


def _call_maas_engineering_advice(orig_mpn: str, cand_mpn: str, status: str, issues: list[str], eco_patches: list[dict[str, Any]]) -> str | None:
    if not settings.maas_enabled or (not issues and not eco_patches):
        return None
    try:
        eco_str = "；".join(f"{p['target']}: {p['action']}" for p in eco_patches)
        prompt = (
            f"原厂料号 {orig_mpn} 拟国产替代为 {cand_mpn}，CA-ZDSA v2.1 确定性引擎判定为 {status}。"
            f"差异点：{'；'.join(issues)}。原理图补丁：{eco_str}。"
            "请用 2 句精炼专业的硬件工程审查与改板验证总结，最终判定以确定性引擎为准，禁止编造任何数值。"
        )
        resp = httpx.post(
            f"{settings.MAAS_BASE_URL}/chat/completions",
            headers={"Authorization": f"Bearer {settings.MAAS_API_KEY}", "Content-Type": "application/json"},
            json={
                "model": settings.MAAS_MODEL,
                "messages": [{"role": "user", "content": prompt}],
                "temperature": 0.1,
                "max_tokens": 180,
            },
            timeout=12.0,
        )
        resp.raise_for_status()
        return resp.json()["choices"][0]["message"]["content"].strip()
    except Exception:
        return None


def evaluate_pair(
    orig: Component,
    cand: Component,
    design_vin_max: float | None = None,
    subcircuit: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """执行完整性门禁 + 单颗参数包络 + CA-ZDSA v2.1 五维耦合验算 + 严格状态聚合"""
    sub = dict(subcircuit or {})
    if design_vin_max is not None and sub.get("design_vin_max") is None:
        sub["design_vin_max"] = design_vin_max
    eff_vin = sub.get("design_vin_max")

    # 内容指纹版本化缓存键：在构建重型字典前先做极速指纹命中检查，同时保证任何规格/引脚/报价变更立刻自动失效！
    orig_fp = _component_fingerprint(orig)
    cand_fp = _component_fingerprint(cand)
    sub_fp = compute_digest(sub)
    cache_key = make_pair_cache_key(RULE_ENGINE_VERSION, orig_fp, cand_fp, sub_fp)

    cached = cache.get_json(cache_key)
    if cached is not None:
        out = dict(cached)
        out["cache_hit"] = True
        return out

    orig_specs = _specs_map(orig)
    cand_specs = _specs_map(cand)
    orig_pins = _pinouts_map(orig)
    cand_pins = _pinouts_map(cand)

    param_comparisons: list[dict[str, Any]] = []
    pin_comparisons: list[dict[str, Any]] = []
    issues: list[str] = []

    # 严重度偏序：GREEN (0) < YELLOW (1) < REVIEW_REQUIRED (2) < RED (3)
    severity_order = {"GREEN": 0, "YELLOW": 1, "REVIEW_REQUIRED": 2, "RED": 3}
    severity = "GREEN"

    def escalate(new_level: str) -> None:
        nonlocal severity
        if severity_order[new_level] > severity_order[severity]:
            severity = new_level

    # ---------------- 门禁 A：引脚完整性与器件核验状态检查（封死空引脚表假绿 P0 漏洞） ----------------
    orig_vstatus = getattr(orig, "verification_status", "VERIFIED")
    cand_vstatus = getattr(cand, "verification_status", "VERIFIED")
    partial_pinout = bool(getattr(orig, "partial_pinout", False) or getattr(cand, "partial_pinout", False))

    if not orig_pins or not cand_pins:
        escalate("REVIEW_REQUIRED")
        issues.append("原件或候选芯片引脚定义表为空，数据不完整，强制进入待复核状态（禁止自动放行）")

    if orig_vstatus != "VERIFIED" or cand_vstatus != "VERIFIED":
        escalate("REVIEW_REQUIRED")
        issues.append(f"器件入库数据尚未完成核验（orig={orig_vstatus}, cand={cand_vstatus}），需人工核对 Datasheet 原文确认后方可自动采纳")

    same_pkg = orig.package.strip().upper() == cand.package.strip().upper()
    if not same_pkg:
        escalate("YELLOW")
        issues.append(f"封装由 {orig.package} 变为 {cand.package}，需修改 PCB 封装焊盘")

    pin_to_pin = bool(same_pkg and orig_pins and cand_pins and not partial_pinout)
    all_pin_nums = sorted(set(orig_pins.keys()) | set(cand_pins.keys()))
    for pnum in all_pin_nums:
        op = orig_pins.get(pnum)
        cp = cand_pins.get(pnum)
        if op and cp:
            matched = op["canonical_role"].upper() == cp["canonical_role"].upper()
            p_status = "GREEN" if matched else ("YELLOW" if not same_pkg else "RED")
            if not matched:
                pin_to_pin = False
                if same_pkg:
                    escalate("RED")
                    issues.append(f"同封装 Pin {pnum} 功能冲突（原 {op['pin_name']}[{op['canonical_role']}] vs 国产 {cp['pin_name']}[{cp['canonical_role']}]），原板直贴存在短路烧板风险")
            pin_comparisons.append(
                {
                    "pin_number": pnum,
                    "orig_name": op["pin_name"],
                    "cand_name": cp["pin_name"],
                    "orig_role": op["canonical_role"],
                    "cand_role": cp["canonical_role"],
                    "status": p_status,
                    "orig_page": op["page_number"],
                    "cand_page": cp["page_number"],
                }
            )
        else:
            pin_to_pin = False
            if same_pkg:
                escalate("REVIEW_REQUIRED")
                issues.append(f"同封装引脚 Pin {pnum} 存在单侧缺漏，需人工复核手册引脚图")
            pin_comparisons.append(
                {
                    "pin_number": pnum,
                    "orig_name": op["pin_name"] if op else "-",
                    "cand_name": cp["pin_name"] if cp else "-",
                    "orig_role": op["canonical_role"] if op else "-",
                    "cand_role": cp["canonical_role"] if cp else "-",
                    "status": "YELLOW",
                    "orig_page": op["page_number"] if op else 3,
                    "cand_page": cp["page_number"] if cp else 3,
                }
            )

    # ---------------- 单颗规格对比（无原件参数时展示候选已知参数，硬约束由 CA-ZDSA 独立兜底） ----------------
    all_keys = list(dict.fromkeys(list(orig_specs.keys()) + list(cand_specs.keys())))
    for key in all_keys:
        ospec = orig_specs.get(key)
        cspec = cand_specs.get(key)
        if not ospec or not cspec:
            continue

        ov = ospec["value_num"]
        cv = cspec["value_num"]
        p_status = "GREEN"
        note = "满足规格对比要求"

        if ov is not None and cv is not None:
            if key in ("vin_max", "vin_abs_max"):
                margin_mult = 1.25 if key == "vin_abs_max" else 1.05
                if eff_vin is not None and math.isfinite(eff_vin):
                    if cv < eff_vin:
                        p_status = "RED"
                        note = f"致命风险：候选上限 {cv}V 低于电路工作电压 {eff_vin}V，必超限烧毁！"
                        escalate("RED")
                        issues.append(note)
                    elif cv < ov and cv < eff_vin * margin_mult:
                        p_status = "YELLOW"
                        note = f"候选上限 {cv}V 距电路电压 {eff_vin}V 裕量偏紧（原厂 {ov}V），需留意输入浪涌"
                        escalate("YELLOW")
                        issues.append(note)
                    else:
                        note = f"候选上限 {cv}V 对当前 {eff_vin}V 工况留有充足安全裕量"
                elif cv < ov * 0.85:
                    p_status = "RED"
                    note = f"未提供板端电压且候选耐压 {cv}V 远低于原厂 {ov}V，高压场景不可直替"
                    escalate("RED")
                    issues.append(note)
                elif cv < ov:
                    p_status = "YELLOW"
                    note = f"未提供板端电压且候选上限 {cv}V 低于原厂 {ov}V，需核对实际母线电压"
                    escalate("YELLOW")
                    issues.append(note)
                else:
                    note = f"国产上限 {cv}V ≥ 原厂 {ov}V"
            elif key == "vin_min":
                if cv > ov:
                    p_status = "YELLOW"
                    note = f"最低工作电压 {cv}V 高于原厂 {ov}V，需核对欠压掉电门限"
                    escalate("YELLOW")
                    issues.append(note)
            elif key == "vout":
                if abs(cv - ov) > 0.05:
                    p_status = "RED"
                    note = f"固定输出电压不一致（原 {ov}V vs 国产 {cv}V）"
                    escalate("RED")
                    issues.append(note)
            elif key == "vref":
                if abs(cv - ov) / max(ov, 0.1) > 0.02:
                    p_status = "YELLOW"
                    note = f"反馈基准电压不同（{ov}V → {cv}V），须重算分压电阻"
                    escalate("YELLOW")
                    issues.append(note)
            elif key == "en_active_high":
                if cv != ov:
                    p_status = "YELLOW"
                    note = "使能有效极性相反"
                    escalate("YELLOW")
                    issues.append(note)
            elif key == "iout_max":
                if cv < ov * 0.9 and (sub.get("iload_a") is None):
                    p_status = "YELLOW"
                    note = f"额定电流 {cv}A 低于原厂 {ov}A（未提供实际负载电流，需复核）"
                    escalate("YELLOW")
                    issues.append(note)
            elif key in ("temp_max", "tj_max"):
                if cv < ov:
                    p_status = "YELLOW"
                    note = f"温度上限 {cv}°C 低于原厂 {ov}°C"
                    escalate("YELLOW")
            elif key in ("data_rate", "gbw", "fcpu", "flash_kb"):
                if cv < ov * 0.8:
                    p_status = "YELLOW"
                    note = f"性能指标 {cv}{cspec['unit']} 低于原厂 {ov}{ospec['unit']}"
                    escalate("YELLOW")
                elif cv > ov:
                    note = f"国产性能 ({cv}{cspec['unit']}) 优于原厂 ({ov}{ospec['unit']})"

        param_comparisons.append(
            {
                "param_key": key,
                "param_label": ospec["param_label"],
                "rating_type": cspec.get("rating_type", "RECOMMENDED"),
                "status": p_status,
                "note": note,
                "orig": {
                    "value": f"{ospec['value_text']} {ospec['unit']}".strip(),
                    "page": ospec["page_number"],
                    "snippet": ospec["evidence_snippet"],
                    "keyword": ospec["highlight_keyword"],
                    "pdf": orig.datasheet_file,
                },
                "cand": {
                    "value": f"{cspec['value_text']} {cspec['unit']}".strip(),
                    "page": cspec["page_number"],
                    "snippet": cspec["evidence_snippet"],
                    "keyword": cspec["highlight_keyword"],
                    "pdf": cand.datasheet_file,
                },
            }
        )

    # ---------------- 调用 CA-ZDSA v2.1 五维电路耦合与最坏工况复验引擎 ----------------
    ca_res = run_ca_zdsa_verification(
        orig_mpn=orig.mpn,
        orig_pkg=orig.package,
        orig_price=orig.unit_price_cny,
        orig_specs=orig_specs,
        cand_mpn=cand.mpn,
        cand_pkg=cand.package,
        cand_category=cand.category,
        cand_price=cand.unit_price_cny,
        cand_specs=cand_specs,
        pin_to_pin=pin_to_pin,
        partial_pinout=partial_pinout,
        subcircuit=sub,
    )

    # 严格向上聚合所有子检查状态（彻底消灭“热子项黄灯但总体 GREEN”的 P0 漏洞！）
    if ca_res["hard_red_reasons"]:
        escalate("RED")
        for r in ca_res["hard_red_reasons"]:
            if r not in issues:
                issues.append(r)
    for chk in ca_res["subcircuit_checks"]:
        if chk["status"] in severity_order:
            escalate(chk["status"])
    if ca_res["mod_level"] > 0 or ca_res["has_sub_yellow"] or partial_pinout:
        escalate("YELLOW")
        for w in ca_res["unpatched_warnings"]:
            if w not in issues:
                issues.append(w)

    # 最终可采纳标志必须同时满足总状态与 CA-ZDSA 门禁
    can_zero_mod = bool(severity == "GREEN" and ca_res["can_adopt_zero_mod"])
    # max_saving 允许 L0 GREEN，或仅因 L1 已复验反馈电阻导致的 YELLOW（绝不允许存在其他无补丁黄灯告警或 REVIEW_REQUIRED）
    has_non_fb_param_yellow = any(
        p["status"] == "YELLOW" and p["param_key"] != "vref" for p in param_comparisons
    )
    can_max_saving = bool(
        severity in ("GREEN", "YELLOW")
        and severity != "REVIEW_REQUIRED"
        and ca_res["can_adopt_max_saving"]
        and not has_non_fb_param_yellow
    )

    maas_advice = _call_maas_engineering_advice(orig.mpn, cand.mpn, severity, issues, ca_res["eco_patches"])
    if maas_advice:
        advice = maas_advice
        used_maas = True
    else:
        used_maas = False
        if severity == "GREEN":
            advice = (
                f"【L0 零改板预审通过】封装 {cand.package} 全引脚同构、推荐工作边界与热降额均通过确定性校验，"
                "原理图与 PCB 零改动（量产切换前建议做常规上电与温升确认）。"
            )
        elif severity == "REVIEW_REQUIRED":
            advice = "【待工程复核 · 禁止自动采纳】" + "；".join(issues) + "。"
        elif severity == "YELLOW":
            patch_txt = "；".join(f"{p['target']}：{p['action']}" for p in ca_res["eco_patches"])
            extra = f" 原理图补丁：{patch_txt}。" if patch_txt else ""
            adopt_hint = "（L1 补丁已通过最坏容差复验，新研模式可采纳）" if can_max_saving else "（含未闭环告警或跨封装/多引脚差异，需工程师人工复核后决策）"
            advice = f"【{ca_res['mod_desc']}】{adopt_hint} 关注点：{'；'.join(issues)}。{extra}"
        else:
            advice = "【红灯硬阻断】违背电路物理或引脚安全约束，严禁替换！原因：" + "；".join(issues) + "。"

    saving_pct = round(((orig.unit_price_cny - cand.unit_price_cny) / orig.unit_price_cny) * 100, 1) if orig.unit_price_cny > 0 else 0.0

    result = {
        "rule_version": RULE_ENGINE_VERSION,
        "orig_mpn": orig.mpn,
        "orig_manufacturer": orig.manufacturer,
        "orig_package": orig.package,
        "orig_price_cny": orig.unit_price_cny,
        "orig_pdf": orig.datasheet_file,
        "cand_mpn": cand.mpn,
        "cand_manufacturer": cand.manufacturer,
        "cand_package": cand.package,
        "cand_price_cny": cand.unit_price_cny,
        "cand_pdf": cand.datasheet_file,
        "cand_verification_status": cand_vstatus,
        "category": orig.category,
        "status": severity,
        "pin_to_pin": pin_to_pin,
        "partial_pinout": partial_pinout,
        "mod_level": ca_res["mod_level"],
        "mod_code": ca_res["mod_code"],
        "mod_desc": ca_res["mod_desc"],
        "can_adopt_zero_mod": can_zero_mod,
        "can_adopt_max_saving": can_max_saving,
        "subcircuit_checks": ca_res["subcircuit_checks"],
        "eco_patches": ca_res["eco_patches"],
        "scores": ca_res["scores"],
        "price_saving_pct": saving_pct,
        "issues": issues,
        "engineering_advice": advice,
        "used_maas": used_maas,
        "param_comparisons": param_comparisons,
        "pin_comparisons": pin_comparisons,
        "verification_scope": get_verification_scope(),
        "cache_hit": False,
    }
    result["bench_test_checklist"] = build_bench_test_checklist(orig, cand, result, sub)
    cache.set_json(cache_key, result, ttl_seconds=600)
    return dict(result)


def _rank_candidates(
    evaluations: list[dict[str, Any]],
    mode: str,
    mod_tolerance: str | None = None,
    apply_pkg_bonus: bool = False,
) -> list[dict[str, Any]]:
    status_rank = {"GREEN": 0, "YELLOW": 1, "REVIEW_REQUIRED": 2, "RED": 3}

    def _bonus(e: dict[str, Any]) -> float:
        if not apply_pkg_bonus or e["status"] == "RED":
            return 0.0
        pm = e.get("package_match") or {}
        return float(pm.get("preference_bonus") or 0.0)

    # 安全铁律：RED 硬阻断永远排在所有非 RED 候选之后，严禁因封装加权把 RED 排到 GREEN/YELLOW 前面
    if mod_tolerance == "L2":
        return sorted(
            evaluations,
            key=lambda e: (
                1 if e["status"] == "RED" else 0,
                -(e["scores"]["max_saving"] + _bonus(e)),
                0 if e["can_adopt_max_saving"] else 1,
                status_rank[e["status"]],
                -e["price_saving_pct"],
                e["cand_mpn"],
            ),
        )

    if mode == "max_saving":
        # 在已通过可采纳门禁 (L0 GREEN 或 L1 最坏工况复验闭环) 的安全集合内，按净降本效用分(+封装偏好加权)降序优选
        return sorted(
            evaluations,
            key=lambda e: (
                1 if e["status"] == "RED" else 0,
                0 if e["can_adopt_max_saving"] else 1,
                -(e["scores"]["max_saving"] + _bonus(e)),
                -e["price_saving_pct"],
                status_rank[e["status"]],
                e["cand_mpn"],
            ),
        )
    return sorted(
        evaluations,
        key=lambda e: (
            1 if e["status"] == "RED" else 0,
            0 if e["can_adopt_zero_mod"] else 1,
            status_rank[e["status"]],
            e["mod_level"],
            -(e["scores"]["zero_mod"] + _bonus(e)),
            -e["price_saving_pct"],
            e["cand_mpn"],
        ),
    )


def audit_bom(
    db: Session,
    bom_items: list[dict[str, Any]],
    filename: str,
    mode: str = "zero_mod",
    owner_id: str | None = None,
    mod_tolerance: str | None = None,
    package_preference: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """执行整份 BOM 的 CA-ZDSA v2.1 预审，支持改板容忍度与封装偏好（与底层物理缓存严格隔离）"""
    t0 = time.perf_counter()
    norm_tol = (mod_tolerance or "").strip().upper() or None
    if norm_tol in ("L0", "L1", "L2"):
        norm_mode = "zero_mod" if norm_tol == "L0" else "max_saving"
    else:
        norm_mode = "max_saving" if mode == "max_saving" else "zero_mod"
        norm_tol = "L1" if norm_mode == "max_saving" else "L0"

    has_pkg_pref = package_preference is not None
    norm_pkg_pref = normalize_package_preference(package_preference)

    results: list[dict[str, Any]] = []
    input_errors_summary: list[dict[str, Any]] = []
    green_c = yellow_c = red_c = review_c = unmatched_c = adopted_c = 0
    eco_patch_total = 0
    cost_before = 0.0
    cost_after = 0.0
    priced_items_count = 0
    used_maas_any = False
    cache_hits_in_run = 0

    for item in bom_items:
        row_errs = list(item.get("input_errors") or [])
        if row_errs:
            input_errors_summary.append(
                {
                    "row_number": item.get("row_number"),
                    "designator": item.get("designator", ""),
                    "mpn": item.get("mpn", ""),
                    "errors": row_errs,
                }
            )
        mpn_query = item["mpn"].strip()
        orig, ambiguous_matches = match_component_by_mpn(db, mpn_query)

        if ambiguous_matches:
            review_c += 1
            results.append(
                {
                    "bom_item": item,
                    "matched": False,
                    "adopted": False,
                    "best_status": "REVIEW_REQUIRED",
                    "best_candidate": None,
                    "all_candidates": [],
                    "note": f"料号前缀 '{mpn_query}' 命中多个不同型号 {ambiguous_matches}，请填写完整原厂订货料号后复核。",
                }
            )
            continue

        if not orig:
            unmatched_c += 1
            results.append(
                {
                    "bom_item": item,
                    "matched": False,
                    "adopted": False,
                    "best_status": "UNMATCHED",
                    "best_candidate": None,
                    "all_candidates": [],
                    "note": "RDS 芯片库暂未收录该型号（未计入已核价 BOM 分母），可上传原厂 PDF 手册入库核验。",
                }
            )
            continue

        priced_items_count += 1
        qty = item["quantity"]
        cost_before += orig.unit_price_cny * qty

        domestic_cands = (
            db.query(Component)
            .filter(Component.category == orig.category, Component.origin_type == "domestic", Component.mpn != orig.mpn)
            .all()
        )
        raw_evaluations: list[dict[str, Any]] = []
        for c in domestic_cands:
            ev = dict(evaluate_pair(orig, c, design_vin_max=item.get("design_vin_max"), subcircuit=item))
            if ev.get("cache_hit"):
                cache_hits_in_run += 1
            if ev.get("used_maas"):
                used_maas_any = True
            ev["package_match"] = evaluate_package_match(orig.package, c.package, norm_pkg_pref)
            raw_evaluations.append(ev)

        filtered_out_all = False
        if has_pkg_pref and norm_pkg_pref["filter_mode"] == "hard_filter":
            evaluations = [ev for ev in raw_evaluations if ev["package_match"]["matched"]]
            if raw_evaluations and not evaluations:
                filtered_out_all = True
        else:
            evaluations = raw_evaluations

        evaluations = _rank_candidates(
            evaluations,
            norm_mode,
            mod_tolerance=norm_tol,
            apply_pkg_bonus=has_pkg_pref,
        )

        best = evaluations[0] if evaluations else None
        adopted = False
        item_note: str | None = None
        if best:
            st = best["status"]
            if st == "GREEN":
                green_c += 1
            elif st == "YELLOW":
                yellow_c += 1
            elif st == "REVIEW_REQUIRED":
                review_c += 1
            else:
                red_c += 1

            # 严格按模式可采纳门禁决策（L2 绝不自动采纳，保持人工复核标识）
            if norm_mode == "zero_mod" and best["can_adopt_zero_mod"]:
                adopted = True
            elif norm_mode == "max_saving" and best["can_adopt_max_saving"]:
                adopted = True

            if adopted:
                adopted_c += 1
                cost_after += best["cand_price_cny"] * qty
                eco_patch_total += len([p for p in best.get("eco_patches", []) if p.get("verified")])
            else:
                cost_after += orig.unit_price_cny * qty
        else:
            unmatched_c += 1
            st = "UNMATCHED"
            cost_after += orig.unit_price_cny * qty
            if filtered_out_all:
                item_note = "当前封装硬过滤条件下无候选料，建议切换为偏好加权或放宽封装选择"

        entry_obj: dict[str, Any] = {
            "bom_item": item,
            "matched": True,
            "adopted": adopted,
            "best_status": st,
            "best_candidate": best,
            "all_candidates": evaluations,
        }
        if item_note:
            entry_obj["note"] = item_note
        results.append(entry_obj)

    total_n = len(bom_items)
    priced_cov_pct = round((priced_items_count / total_n) * 100.0, 1) if total_n > 0 else 0.0
    saving_pct = round(((cost_before - cost_after) / cost_before) * 100.0, 1) if cost_before > 0 else 0.0
    elapsed_ms = round((time.perf_counter() - t0) * 1000.0, 2)

    mode_label_map = {
        "L0": "量产板 · L0 零改板直替模式",
        "L1": "新研板 · 可复验 ECO 降本模式",
        "L2": "改板评估 · L2 跨封装/改板优选模式（L2 须人工复核）",
    }

    summary = {
        "rule_version": RULE_ENGINE_VERSION,
        "filename": filename,
        "mode": norm_mode,
        "mod_tolerance": norm_tol,
        "package_preference": norm_pkg_pref,
        "mode_label": mode_label_map.get(norm_tol, "量产板 · L0 零改板直替模式"),
        "total_items": total_n,
        "adopted_count": adopted_c,
        "green_count": green_c,
        "yellow_count": yellow_c,
        "review_count": review_c,
        "red_count": red_c,
        "unmatched_count": unmatched_c,
        "priced_items_count": priced_items_count,
        "priced_coverage_pct": priced_cov_pct,
        "eco_patch_total": eco_patch_total,
        "cost_before_cny": round(cost_before, 2),
        "cost_after_cny": round(cost_after, 2),
        "cost_saving_cny": round(cost_before - cost_after, 2),
        "cost_saving_pct": saving_pct,
        "cost_note": "仅统计已核价物料参考单价差（不含改板制版与工程台架验证成本）",
        "elapsed_ms": elapsed_ms,
        "cache_hits_in_run": cache_hits_in_run,
        "cache_stats": cache.stats(),
        "input_errors_count": len(input_errors_summary),
        "input_errors_summary": input_errors_summary,
        "items": results,
    }

    audit_row = BomAudit(
        owner_id=owner_id,
        filename=f"{filename} [{norm_mode}]",
        total_items=total_n,
        green_count=green_c,
        yellow_count=yellow_c + review_c,
        red_count=red_c,
        unmatched_count=unmatched_c,
        cost_before_cny=summary["cost_before_cny"],
        cost_after_cny=summary["cost_after_cny"],
        cost_saving_pct=saving_pct,
        result_json=json.dumps(summary, ensure_ascii=False),
        used_maas=used_maas_any,
    )
    db.add(audit_row)
    db.commit()
    summary["audit_id"] = audit_row.id
    return summary
