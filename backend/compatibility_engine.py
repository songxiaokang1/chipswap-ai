from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
import csv
import io
import json
import math
import re
import threading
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
from backend.live_catalog import lookup_live_component, search_live_domestic_candidates
from backend.taxonomy import normalize_component_category, normalize_pin_role
from backend.workflow_engine import (
    build_bench_test_checklist,
    evaluate_package_match,
    get_schema_for_category,
    get_verification_scope,
    normalize_enum_field,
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


_BOM_HEADER_TOKENS: set[str] = {
    "mpn",
    "manufacturer part",
    "manufacturer part number",
    "mfr part",
    "part number",
    "p/n",
    "pn",
    "型号",
    "器件型号",
    "规格型号",
    "物料型号",
    "原厂型号",
    "designator",
    "reference",
    "ref",
    "refdes",
    "位号",
    "元件位号",
    "package",
    "footprint",
    "封装",
    "封装规格",
    "quantity",
    "qty",
    "数量",
    "用量",
    "lcsc",
    "lcsc part",
    "supplier part",
    "jlcpcb part",
    "立创编号",
    "立创商城编号",
    "商品编号",
    "comment",
    "value",
    "description",
    "器件名称",
}

_LCSC_CODE_RE = re.compile(r"\b(C\d{4,9})\b", re.IGNORECASE)


def _decode_csv_bytes(content: bytes) -> str:
    for enc in ("utf-8-sig", "gb18030"):
        try:
            return content.decode(enc)
        except UnicodeDecodeError:
            continue
    return content.decode("utf-8-sig", errors="replace")


def _detect_header_index(raw_rows: list[list[Any]]) -> int:
    best_idx = 0
    best_score = -1
    for idx, row in enumerate(raw_rows[:20]):
        score = 0
        non_empty = 0
        for cell in row:
            s = str(cell or "").strip().lower()
            if not s:
                continue
            non_empty += 1
            if s in _BOM_HEADER_TOKENS or any(tok in s for tok in ("mpn", "designator", "footprint", "package", "lcsc", "位号", "型号", "封装", "数量", "立创")):
                score += 2
        if non_empty >= 2 and score > best_score:
            best_score = score
            best_idx = idx
    return best_idx if best_score > 0 else 0


def _infer_subcircuit_from_text(text: str) -> dict[str, float]:
    """从 Comment / Description 文本中保守抽取隐含工况（如 '24V转5V 2A'、'12V to 3.3V'）"""
    if not text:
        return {}
    s = str(text)
    inferred: dict[str, float] = {}

    # 匹配 "24V转5V" / "12V to 3.3V" / "5V->3.3V"
    m_conv = re.search(
        r"(\d+(?:\.\d+)?)\s*V\s*(?:转|to|->|=>|→)\s*(\d+(?:\.\d+)?)\s*V",
        s,
        re.IGNORECASE,
    )
    if m_conv:
        try:
            vin = float(m_conv.group(1))
            vout = float(m_conv.group(2))
            if 0.5 <= vin <= 100.0:
                inferred["design_vin_max"] = vin
            if 0.3 <= vout <= 60.0:
                inferred["vout_target"] = vout
        except ValueError:
            pass
    else:
        m_vin = re.search(r"(?:vin|输入|供电)\s*[:=]?\s*(\d+(?:\.\d+)?)\s*V", s, re.IGNORECASE)
        if m_vin:
            try:
                vin = float(m_vin.group(1))
                if 0.5 <= vin <= 100.0:
                    inferred["design_vin_max"] = vin
            except ValueError:
                pass
        m_vout = re.search(r"(?:vout|输出)\s*[:=]?\s*(\d+(?:\.\d+)?)\s*V", s, re.IGNORECASE)
        if m_vout:
            try:
                vout = float(m_vout.group(1))
                if 0.3 <= vout <= 60.0:
                    inferred["vout_target"] = vout
            except ValueError:
                pass

    m_i = re.search(r"(?:iload|负载|输出电流|电流)?\s*[:=]?\s*(\d+(?:\.\d+)?)\s*(mA|A)\b", s, re.IGNORECASE)
    if m_i:
        try:
            val = float(m_i.group(1))
            unit = m_i.group(2).lower()
            if unit == "ma":
                val = round(val / 1000.0, 4)
            if 0.001 <= val <= 50.0:
                inferred["iload_a"] = val
        except ValueError:
            pass

    return inferred


def parse_bom_bytes(content: bytes, filename: str) -> list[dict[str, Any]]:
    if len(content) > settings.MAX_BOM_BYTES:
        raise ValueError(f"BOM 文件体积超过限制（最大 {round(settings.MAX_BOM_BYTES / (1024 * 1024), 1)} MB）")

    raw_rows: list[list[Any]] = []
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
            for r_idx, r in enumerate(ws.iter_rows(max_row=settings.MAX_BOM_ROWS + 25, max_col=settings.MAX_BOM_COLS, values_only=True), start=1):
                if r_idx > settings.MAX_BOM_ROWS + 22:
                    raise ValueError(f"BOM 行数超过最大限制 ({settings.MAX_BOM_ROWS} 行)")
                if not any(v is not None and str(v).strip() for v in r):
                    continue
                raw_rows.append(list(r))
        finally:
            wb.close()
    else:
        text = _decode_csv_bytes(content)
        reader = csv.reader(io.StringIO(text))
        for r_idx, r in enumerate(reader, start=1):
            if r_idx > settings.MAX_BOM_ROWS + 22:
                raise ValueError(f"BOM 行数超过最大限制 ({settings.MAX_BOM_ROWS} 行)")
            if not any(str(v).strip() for v in r):
                continue
            raw_rows.append(list(r))

    if not raw_rows:
        return []

    header_idx = _detect_header_index(raw_rows)
    header_row = raw_rows[header_idx]
    headers = [str(h).strip() if h is not None and str(h).strip() else f"col_{i}" for i, h in enumerate(header_row)]

    data_rows = raw_rows[header_idx + 1 :]
    if len(data_rows) > settings.MAX_BOM_ROWS:
        raise ValueError(f"BOM 行数超过最大限制 ({settings.MAX_BOM_ROWS} 行)")

    rows: list[dict[str, Any]] = [dict(zip(headers, r)) for r in data_rows]

    parsed_items: list[dict[str, Any]] = []
    for idx, row in enumerate(rows, start=1):
        lcsc_raw = _pick_col(
            row,
            ["lcsc", "lcsc part", "lcsc part #", "supplier part", "jlcpcb part", "立创编号", "立创商城编号", "商品编号", "c_code"],
            "",
        )
        m_lcsc = _LCSC_CODE_RE.search(lcsc_raw)
        lcsc_code = m_lcsc.group(1).upper() if m_lcsc else ""

        mpn = _pick_col(
            row,
            [
                "mpn",
                "manufacturer part",
                "manufacturer part number",
                "mfr part",
                "part number",
                "p/n",
                "pn",
                "型号",
                "器件型号",
                "规格型号",
                "物料型号",
                "原厂型号",
                "value",
                "comment",
                "器件名称",
            ],
            "",
        )
        if not mpn and lcsc_code:
            mpn = lcsc_code
        if not mpn:
            continue

        row_errors: list[str] = []
        designator = _pick_col(row, ["designator", "reference", "ref", "refdes", "位号", "元件位号", "元件标号"], f"U{idx}")
        package = _pick_col(row, ["package", "footprint", "case", "封装", "封装规格", "封装形式"], "")
        manufacturer = _pick_col(row, ["manufacturer", "brand", "mfr", "厂商", "品牌", "制造商"], "")
        comment = _pick_col(row, ["comment", "description", "desc", "spec", "规格", "描述", "备注", "说明", "物料描述"], "")
        raw_qty_str = _pick_col(row, ["quantity", "qty", "count", "数量", "用量", "单板用量"], "1")
        qty = parse_quantity(raw_qty_str, row_errors)

        vin = parse_unit_float(_pick_col(row, ["design_vin_max", "vin_max", "工作电压", "supply_voltage"]), "voltage", "Design_Vin_Max", row_errors)
        vin_min = parse_unit_float(_pick_col(row, ["design_vin_min", "vin_min", "最低输入电压"]), "voltage", "Design_Vin_Min", row_errors)
        vin_mode_raw = _pick_col(row, ["vin_mode", "power_mode", "supply_mode", "供电模式", "电源模式", "输入模式"])
        vin_mode_norm, vin_mode_err = normalize_enum_field("vin_mode", vin_mode_raw)
        if vin_mode_err:
            row_errors.append(vin_mode_err)
        if vin is not None and vin <= 0:
            row_errors.append(f"最高输入电压 Design_Vin_Max({vin}V) 必须大于 0V")
        if vin_min is not None and vin_min <= 0:
            row_errors.append(f"最低输入电压 Design_Vin_Min({vin_min}V) 必须大于 0V")
        if vin is not None and vin_min is not None and vin_min > vin:
            row_errors.append(f"最低输入电压 Design_Vin_Min({vin_min}V) 不能大于最高输入电压 Design_Vin_Max({vin}V)")
        if vin_mode_norm == "range" and vin_min is None:
            row_errors.append("波动输入模式 (vin_mode=range) 必须填写最低输入电压 Design_Vin_Min，禁止以最高电压替代低压边界")
        vout = parse_unit_float(_pick_col(row, ["vout_target", "输出电压", "target_vout"]), "voltage", "Vout_Target", row_errors)
        iload = parse_unit_float(_pick_col(row, ["iload_a", "负载电流", "load_current"]), "current", "Iload_A", row_errors)
        cout_norm, cout_err = normalize_enum_field("cout_type", _pick_col(row, ["cout_type", "输出电容类型", "cap_type"]))
        if cout_err:
            row_errors.append(cout_err)
        en_norm, en_err = normalize_enum_field("en_net", _pick_col(row, ["en_net", "使能网络", "enable_net"]))
        if en_err:
            row_errors.append(en_err)

        # 若 BOM 未提供显式工况列，尝试从 Comment/描述中保守抽取隐含工况
        inferred_fields: list[str] = []
        inferred = _infer_subcircuit_from_text(comment)
        if vin is None and "design_vin_max" in inferred:
            vin = inferred["design_vin_max"]
            inferred_fields.append("design_vin_max")
        if vout is None and "vout_target" in inferred:
            vout = inferred["vout_target"]
            inferred_fields.append("vout_target")
        if iload is None and "iload_a" in inferred:
            iload = inferred["iload_a"]
            inferred_fields.append("iload_a")

        parsed_items.append(
            {
                "row_number": header_idx + idx + 1,
                "designator": designator,
                "mpn": mpn,
                "lcsc_code": lcsc_code,
                "manufacturer": manufacturer,
                "package": package,
                "quantity": qty,
                "raw_quantity": raw_qty_str,
                "comment": comment,
                "vin_mode": vin_mode_norm,
                "design_vin_max": vin,
                "design_vin_min": vin_min,
                "vout_target": vout,
                "iload_a": iload,
                "tamb_c": parse_unit_float(_pick_col(row, ["tamb_c", "环境温度", "ambient_temp"]), "temp", "Tamb_C", row_errors),
                "rtop_kohm": parse_unit_float(_pick_col(row, ["rtop_kohm", "反馈上电阻", "r_top"]), "resistance_kohm", "Rtop_kohm", row_errors),
                "rbot_kohm": parse_unit_float(_pick_col(row, ["rbot_kohm", "反馈下电阻", "r_bot"]), "resistance_kohm", "Rbot_kohm", row_errors),
                "inductor_uh": parse_unit_float(_pick_col(row, ["inductor_uh", "电感值", "l_uh"]), "inductance_uh", "Inductor_uH", row_errors),
                "cout_type": cout_norm,
                "en_net": en_norm,
                "mcu_io_v": parse_unit_float(_pick_col(row, ["mcu_io_v", "控制电平", "io_voltage"]), "voltage", "MCU_IO_V", row_errors),
                "inferred_fields": inferred_fields,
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


def _normalize_canonical_role(role: str | None, pin_name: str | None = None) -> str:
    return normalize_pin_role(role, pin_name)


def _infer_subfamily(comp: Component) -> str:
    return normalize_component_category(
        mpn=comp.mpn,
        category_hint=comp.category,
        description=getattr(comp, "description", ""),
        pinouts=comp.pinouts,
    )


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
    # BE-06：将证据文件、页数、核验来源与规格定位文本纳入指纹，确保更新 PDF/页数/定位后缓存立即失效
    parts = [
        f"{comp.mpn}|{comp.package}|{comp.pin_count}|{comp.unit_price_cny}|"
        f"{getattr(comp, 'verification_status', 'VERIFIED')}|{getattr(comp, 'partial_pinout', False)}|"
        f"{getattr(comp, 'datasheet_file', '')}|{getattr(comp, 'datasheet_pages', 0)}|"
        f"{getattr(comp, 'verified_by', '')}|{getattr(comp, 'integrity_notes', '')}"
    ]
    for s in comp.specs:
        parts.append(
            f"S:{s.param_key}={s.value_num}:{s.value_text}:{s.page_number}:"
            f"{getattr(s, 'highlight_keyword', '')}:{getattr(s, 'evidence_snippet', '')}"
        )
    for p in comp.pinouts:
        parts.append(f"P:{p.pin_number}={p.pin_name}:{p.canonical_role}:{p.page_number}")
    import hashlib
    return hashlib.sha256(";".join(sorted(parts)).encode("utf-8")).hexdigest()[:16]


def get_missing_required_conditions(category: str | None, subcircuit: dict[str, Any] | None) -> list[str]:
    """BE-02：直比接口与 BOM 流程共用的必填工况门禁检查"""
    sub = subcircuit or {}
    schema_fields = get_schema_for_category(category)
    missing: list[str] = []
    for sf in schema_fields:
        if not sf.get("required"):
            continue
        fval = sub.get(sf["key"])
        if fval is None or (isinstance(fval, str) and not fval.strip()):
            missing.append(sf["key"])
    return missing


_REVALIDATED_CONDITION_ERROR_TOKENS = (
    "Design_Vin_Max",
    "最高输入电压",
    "Design_Vin_Min",
    "最低输入电压",
    "Vout_Target",
    "目标输出电压",
    "Iload_A",
    "负载电流",
    "Rtop_kohm",
    "Rbot_kohm",
    "反馈下分压电阻",
    "Inductor_uH",
    "Tamb_C",
    "MCU_IO_V",
    "vin_mode",
    "输入电压模式",
    "波动输入模式",
    "Cout_Type",
    "输出电容类型",
    "EN_Net",
    "使能连接网络",
)

CONDITION_COMPARE_KEYS = (
    "vin_mode",
    "design_vin_max",
    "design_vin_min",
    "vout_target",
    "iload_a",
    "tamb_c",
    "rtop_kohm",
    "rbot_kohm",
    "inductor_uh",
    "cout_type",
    "en_net",
    "mcu_io_v",
)


def normalize_and_validate_subcircuit(
    raw_subcircuit: dict[str, Any] | None,
    category: str | None = None,
    existing_errors: list[str] | None = None,
) -> tuple[dict[str, Any], list[str], list[str]]:
    """
    P1-02 统一工况解析与校验入口（供 /api/compare、/api/workflow/audit-confirmed、/api/workflow/deep-verify-live 共用）：
    - 统一解析带物理单位数值并拦截非法单位与 inf/NaN
    - 统一校验正数/非负边界与 Vin_min <= Vin_max
    - 统一归一化枚举（vin_mode / cout_type / en_net）并拒绝未知枚举
    - 统一校验条件必填：vin_mode=range 必须提供 design_vin_min
    - 若传入 category，同时返回静态必填缺失字段列表
    """
    sub = dict(raw_subcircuit or {})
    errors: list[str] = [
        str(e)
        for e in (existing_errors or [])
        if str(e).strip() and not any(tok in str(e) for tok in _REVALIDATED_CONDITION_ERROR_TOKENS)
    ]

    def _pnum(key: str, kind: str, label: str) -> float | None:
        val = sub.get(key)
        if val is None or val == "":
            return None
        return parse_unit_float(str(val), kind, label, errors)

    vin_max = _pnum("design_vin_max", "voltage", "Design_Vin_Max")
    vin_min = _pnum("design_vin_min", "voltage", "Design_Vin_Min")
    vout_target = _pnum("vout_target", "voltage", "Vout_Target")
    iload_a = _pnum("iload_a", "current", "Iload_A")
    tamb_c = _pnum("tamb_c", "temp", "Tamb_C")
    rtop_kohm = _pnum("rtop_kohm", "resistance_kohm", "Rtop_kohm")
    rbot_kohm = _pnum("rbot_kohm", "resistance_kohm", "Rbot_kohm")
    inductor_uh = _pnum("inductor_uh", "inductance_uh", "Inductor_uH")
    mcu_io_v = _pnum("mcu_io_v", "voltage", "MCU_IO_V")

    if vin_max is not None and vin_max <= 0:
        errors.append(f"最高输入电压 Design_Vin_Max({vin_max}V) 必须大于 0V")
    if vin_min is not None and vin_min <= 0:
        errors.append(f"最低输入电压 Design_Vin_Min({vin_min}V) 必须大于 0V")
    if vin_max is not None and vin_min is not None and vin_min > vin_max:
        errors.append(f"最低输入电压 Design_Vin_Min({vin_min}V) 不能大于最高输入电压 Design_Vin_Max({vin_max}V)")
    if vout_target is not None and vout_target <= 0:
        errors.append(f"目标输出电压 Vout_Target({vout_target}V) 必须大于 0V")
    if iload_a is not None and iload_a < 0:
        errors.append(f"负载电流 Iload_A({iload_a}A) 不能为负数")
    if rtop_kohm is not None and rtop_kohm < 0:
        errors.append(f"反馈上分压电阻 Rtop_kohm({rtop_kohm}kΩ) 不能为负数")
    if rbot_kohm is not None and rbot_kohm <= 0:
        errors.append(f"反馈下分压电阻 Rbot_kohm({rbot_kohm}kΩ) 必须大于 0")
    if inductor_uh is not None and inductor_uh <= 0:
        errors.append(f"功率电感 Inductor_uH({inductor_uh}µH) 必须大于 0")
    if mcu_io_v is not None and mcu_io_v <= 0:
        errors.append(f"逻辑电平 MCU_IO_V({mcu_io_v}V) 必须大于 0V")

    raw_vin_mode = sub.get("vin_mode")
    vin_mode_norm, vin_mode_err = normalize_enum_field("vin_mode", raw_vin_mode)
    if vin_mode_err:
        errors.append(vin_mode_err)
        vin_mode = str(raw_vin_mode or "").strip().lower()
    else:
        vin_mode = vin_mode_norm or "fixed"
        if vin_mode == "range" and vin_min is None:
            errors.append("波动输入模式 (vin_mode=range) 必须填写最低输入电压 Design_Vin_Min，禁止以最高电压替代低压边界")

    cout_norm, cout_err = normalize_enum_field("cout_type", sub.get("cout_type"))
    if cout_err:
        errors.append(cout_err)
    en_norm, en_err = normalize_enum_field("en_net", sub.get("en_net"))
    if en_err:
        errors.append(en_err)

    normalized = {
        "vin_mode": vin_mode,
        "design_vin_max": vin_max,
        "design_vin_min": vin_min,
        "vout_target": vout_target,
        "iload_a": iload_a,
        "tamb_c": tamb_c,
        "rtop_kohm": rtop_kohm,
        "rbot_kohm": rbot_kohm,
        "inductor_uh": inductor_uh,
        "cout_type": cout_norm,
        "en_net": en_norm,
        "mcu_io_v": mcu_io_v,
    }
    if sub.get("designator"):
        normalized["designator"] = str(sub.get("designator")).strip()
    if sub.get("comment"):
        normalized["comment"] = str(sub.get("comment")).strip()

    missing_req = get_missing_required_conditions(category, normalized) if category else []
    return normalized, errors, missing_req


def apply_condition_gate_to_eval(
    eval_res: dict[str, Any],
    input_errors: list[str],
    missing_req: list[str],
) -> dict[str, Any]:
    """P1-02：将统一的工况输入错误与必填缺失门禁施加到单个评估结果，保证三入口结论一致"""
    if not input_errors and not missing_req:
        return eval_res

    out = dict(eval_res)
    out["can_adopt_zero_mod"] = False
    out["can_adopt_max_saving"] = False
    issues = list(out.get("issues") or [])

    if missing_req:
        out["missing_required_fields"] = list(missing_req)
        miss_msg = f"缺少必填工况字段: {', '.join(missing_req)}（禁止自动采纳，请补全后复审）"
        if miss_msg not in issues:
            issues.insert(0, miss_msg)

    if input_errors:
        out["input_errors"] = list(input_errors)
        for err in reversed(input_errors):
            if err not in issues:
                issues.insert(0, err)
        out["status"] = "RED"
        out["engineering_advice"] = "【红灯硬阻断】违背电路物理或输入合法性约束，严禁替换！原因：" + "；".join(issues) + "。"
    elif out.get("status") != "RED":
        out["status"] = "REVIEW_REQUIRED"
        out["engineering_advice"] = "【待工程复核 · 禁止自动采纳】" + "；".join(issues) + "。"

    out["issues"] = issues
    return out


def subcircuits_match(base_sub: dict[str, Any] | None, target_sub: dict[str, Any] | None) -> bool:
    """P1-01：核对深度核验请求工况与原审查记录工况是否一致"""
    a_norm, a_errs, _ = normalize_and_validate_subcircuit(base_sub)
    b_norm, b_errs, _ = normalize_and_validate_subcircuit(target_sub)
    if bool(a_errs) != bool(b_errs):
        return False
    for k in CONDITION_COMPARE_KEYS:
        av = a_norm.get(k)
        bv = b_norm.get(k)
        if isinstance(av, (int, float)) and isinstance(bv, (int, float)):
            if abs(float(av) - float(bv)) > 1e-6:
                return False
        else:
            sa = "" if av is None else str(av).strip().upper()
            sb = "" if bv is None else str(bv).strip().upper()
            if sa != sb:
                return False
    return True


def _call_maas_engineering_advice(orig_mpn: str, cand_mpn: str, status: str, issues: list[str], eco_patches: list[dict[str, Any]]) -> str | None:
    if not settings.maas_enabled or not settings.MAAS_ADVICE_ENABLED or (not issues and not eco_patches):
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
    pin_conflict_nums: list[int] = []
    pin_missing_nums: list[int] = []
    pin_matched_count = 0
    all_pin_nums = sorted(set(orig_pins.keys()) | set(cand_pins.keys()))
    for pnum in all_pin_nums:
        op = orig_pins.get(pnum)
        cp = cand_pins.get(pnum)
        if op and cp:
            op_role_norm = _normalize_canonical_role(op["canonical_role"], op["pin_name"])
            cp_role_norm = _normalize_canonical_role(cp["canonical_role"], cp["pin_name"])
            matched = op_role_norm == cp_role_norm
            p_status = "GREEN" if matched else ("YELLOW" if not same_pkg else "RED")
            if matched:
                pin_matched_count += 1
            else:
                pin_to_pin = False
                if same_pkg:
                    pin_conflict_nums.append(pnum)
                    escalate("RED")
                    issues.append(f"同封装 Pin {pnum} 功能冲突（原 {op['pin_name']}[{op_role_norm}] vs 国产 {cp['pin_name']}[{cp_role_norm}]），原板直贴存在短路烧板风险")
            pin_comparisons.append(
                {
                    "pin_number": pnum,
                    "orig_name": op["pin_name"],
                    "cand_name": cp["pin_name"],
                    "orig_role": op_role_norm,
                    "cand_role": cp_role_norm,
                    "status": p_status,
                    "orig_page": op["page_number"],
                    "cand_page": cp["page_number"],
                }
            )
        else:
            pin_to_pin = False
            if same_pkg:
                pin_missing_nums.append(pnum)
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
                        note = f"高风险告警：候选上限 {cv}V 低于电路工作电压 {eff_vin}V，存在耐压超限及电路失效风险"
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
    pin_check_summary = {
        "compared_count": len(all_pin_nums),
        "matched_count": pin_matched_count,
        "conflict_pins": pin_conflict_nums,
        "missing_pins": pin_missing_nums,
    }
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
        pin_check_summary=pin_check_summary,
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
            thermal_chk = next((c for c in ca_res["subcircuit_checks"] if c.get("rule_id") == "R_THERMAL_SOA"), None)
            if thermal_chk and thermal_chk.get("status") == "GREEN":
                advice = (
                    f"【L0 零改板预审通过】封装 {cand.package} 全引脚同构、推荐工作边界与热降额均通过确定性校验，"
                    "原理图与 PCB 零改动（量产切换前建议做常规上电与温升确认）。"
                )
            else:
                advice = (
                    f"【L0 零改板预审通过】封装 {cand.package} 全引脚同构与推荐工作边界通过确定性校验"
                    "（当前品类不适用功率热结温模型，量产切换前建议做常规上电确认）。"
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
        "orig_pdf_pages": int(orig.datasheet_pages or 3),
        "orig_is_demo_pdf": (orig.verified_by == "seed-demo-reference") or ("内置演示参考" in (orig.integrity_notes or "")),
        "cand_mpn": cand.mpn,
        "cand_manufacturer": cand.manufacturer,
        "cand_package": cand.package,
        "cand_price_cny": cand.unit_price_cny,
        "cand_pdf": cand.datasheet_file,
        "cand_pdf_pages": int(cand.datasheet_pages or 3),
        "cand_is_demo_pdf": (cand.verified_by == "seed-demo-reference") or ("内置演示参考" in (cand.integrity_notes or "")),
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


def _build_live_evaluation(
    live_orig: dict[str, Any],
    live_cand: dict[str, Any],
    bom_item: dict[str, Any],
    norm_pkg_pref: dict[str, Any],
) -> dict[str, Any]:
    """为库外芯片 + 在线召回国产候选构建同构预审结果（物理硬限超标即 RED，未超标诚实标 REVIEW_REQUIRED 待手册核验）"""
    orig_p = live_orig.get("params") or {}
    cand_p = live_cand.get("params") or {}
    vin_req = bom_item.get("design_vin_max")
    vout_req = bom_item.get("vout_target")
    iload_req = bom_item.get("iload_a")

    issues: list[str] = []
    subcircuit_checks: list[dict[str, Any]] = []
    hard_red = False

    # 1. 输入耐压初筛
    cand_vin = cand_p.get("vin_max")
    if isinstance(vin_req, (int, float)) and isinstance(cand_vin, (int, float)):
        if cand_vin < vin_req:
            hard_red = True
            msg = f"输入电压 {vin_req:g}V 超过候选标称上限 {cand_vin:g}V"
            issues.append(msg)
            subcircuit_checks.append(
                {
                    "rule_id": "R_LIVE_VIN_SOA",
                    "dimension": "在线参数 · 输入耐压 SOA",
                    "formula": f"Vin_cand({cand_vin:g}V) ≥ Vin_req({vin_req:g}V)",
                    "result": msg,
                    "status": "RED",
                    "detail": msg,
                }
            )
        else:
            msg = f"标称耐压 {cand_vin:g}V ≥ 工况 {vin_req:g}V"
            subcircuit_checks.append(
                {
                    "rule_id": "R_LIVE_VIN_SOA",
                    "dimension": "在线参数 · 输入耐压 SOA",
                    "formula": f"Vin_cand({cand_vin:g}V) ≥ Vin_req({vin_req:g}V)",
                    "result": msg,
                    "status": "GREEN",
                    "detail": f"{msg}（仍须在手册复核绝对极限与推荐上限）",
                }
            )

    # 2. 负载电流初筛
    cand_iout = cand_p.get("iout_max")
    if isinstance(iload_req, (int, float)) and isinstance(cand_iout, (int, float)):
        if cand_iout < iload_req:
            hard_red = True
            msg = f"负载电流 {iload_req:g}A 超过候选最大输出电流 {cand_iout:g}A"
            issues.append(msg)
            subcircuit_checks.append(
                {
                    "rule_id": "R_LIVE_IOUT_SOA",
                    "dimension": "在线参数 · 负载电流包络",
                    "formula": f"Iout_cand({cand_iout:g}A) ≥ Iload({iload_req:g}A)",
                    "result": msg,
                    "status": "RED",
                    "detail": msg,
                }
            )
        else:
            msg = f"最大电流 {cand_iout:g}A ≥ 工况 {iload_req:g}A"
            subcircuit_checks.append(
                {
                    "rule_id": "R_LIVE_IOUT_SOA",
                    "dimension": "在线参数 · 负载电流包络",
                    "formula": f"Iout_cand({cand_iout:g}A) ≥ Iload({iload_req:g}A)",
                    "result": msg,
                    "status": "GREEN",
                    "detail": msg,
                }
            )

    # 3. 固定输出电压初筛
    cand_vout = cand_p.get("vout")
    if live_orig.get("category") in ("LDO", "DC-DC-Fixed") and isinstance(vout_req, (int, float)) and isinstance(cand_vout, (int, float)):
        if abs(cand_vout - vout_req) / max(vout_req, 0.1) > 0.05:
            hard_red = True
            msg = f"候选固定输出 {cand_vout:g}V 与目标输出 {vout_req:g}V 不匹配"
            issues.append(msg)
            subcircuit_checks.append(
                {
                    "rule_id": "R_LIVE_VOUT_MATCH",
                    "dimension": "在线参数 · 固定输出电压",
                    "formula": f"Vout_cand({cand_vout:g}V) ≈ Vout_req({vout_req:g}V)",
                    "result": msg,
                    "status": "RED",
                    "detail": msg,
                }
            )
        else:
            msg = f"输出电压 {cand_vout:g}V 匹配目标 {vout_req:g}V"
            subcircuit_checks.append(
                {
                    "rule_id": "R_LIVE_VOUT_MATCH",
                    "dimension": "在线参数 · 固定输出电压",
                    "formula": f"Vout_cand({cand_vout:g}V) ≈ Vout_req({vout_req:g}V)",
                    "result": msg,
                    "status": "GREEN",
                    "detail": msg,
                }
            )

    # 4. 诚实声明：在线召回尚未完成逐引脚 PDF 核验
    subcircuit_checks.append(
        {
            "rule_id": "R_LIVE_PINOUT_PENDING",
            "dimension": "引脚与热阻 · 待手册核验",
            "formula": "Pin-to-Pin & RθJA 需原厂/国产 PDF 复核",
            "result": "在线实时库已召回同品类国产在售料与公开参数，尚未完成 PDF 全引脚核对，须核验官方 Datasheet 后采纳。",
            "status": "YELLOW",
            "detail": "点击右侧「国产候选 PDF / 原厂官方 PDF」核对引脚顺序与极限结温后即可采纳。",
        }
    )

    pkg_match = evaluate_package_match(live_orig.get("package", ""), live_cand.get("package", ""), norm_pkg_pref)
    same_pkg = bool(pkg_match.get("same_as_orig"))
    if not same_pkg:
        issues.append(f"封装由 {live_orig.get('package') or '未知'} 变为 {live_cand.get('package') or '未知'}，需确认焊盘兼容性")
    if not hard_red:
        issues.append("在线实时召回候选尚未完成 PDF 全引脚与热阻入库核验（待核验）")

    severity = "RED" if hard_red else "REVIEW_REQUIRED"

    orig_price = float(live_orig.get("unit_price_cny") or 0.0)
    cand_price = float(live_cand.get("unit_price_cny") or 0.0)
    saving_pct = round(((orig_price - cand_price) / orig_price) * 100.0, 1) if (orig_price > 0 and cand_price > 0) else 0.0

    # 构建参数对比表（仅列真实提取到的参数）
    param_meta = [
        ("vin_max", "最大输入电压 Vin_max", "V"),
        ("vout", "输出电压 Vout", "V"),
        ("iout_max", "最大输出电流 Iout_max", "A"),
        ("dropout_v", "压差 Vdropout", "V"),
        ("fsw", "开关频率 fsw", "kHz"),
        ("temp_min", "最低工作温度", "°C"),
        ("temp_max", "最高工作温度", "°C"),
    ]
    param_comparisons: list[dict[str, Any]] = []
    for pkey, plabel, unit in param_meta:
        ov = orig_p.get(pkey)
        cv = cand_p.get(pkey)
        if ov is None and cv is None:
            continue
        pstatus = "GREEN"
        if pkey == "vin_max" and isinstance(vin_req, (int, float)) and isinstance(cv, (int, float)) and cv < vin_req:
            pstatus = "RED"
        elif pkey == "iout_max" and isinstance(iload_req, (int, float)) and isinstance(cv, (int, float)) and cv < iload_req:
            pstatus = "RED"
        elif ov is None or cv is None:
            pstatus = "YELLOW"
        param_comparisons.append(
            {
                "param_key": pkey,
                "param_label": plabel,
                "rating_type": "CATALOG",
                "status": pstatus,
                "note": "立创官方公开参数初筛",
                "orig": {
                    "value": f"{ov:g}{unit}" if isinstance(ov, (int, float)) else "—",
                    "page": 1,
                    "snippet": f"立创官方规格书 ({live_orig.get('lcsc_code', '')})",
                    "keyword": "",
                    "pdf": "",
                },
                "cand": {
                    "value": f"{cv:g}{unit}" if isinstance(cv, (int, float)) else "—",
                    "page": 1,
                    "snippet": f"立创官方规格书 ({live_cand.get('lcsc_code', '')})",
                    "keyword": "",
                    "pdf": "",
                },
            }
        )

    base_score = 0.0 if hard_red else (72.0 if same_pkg else 58.0)
    if not hard_red and saving_pct > 0:
        base_score = min(84.0, base_score + min(saving_pct * 0.15, 10.0))

    if hard_red:
        advice = f"【在线参数红灯硬阻断】违背工况硬约束，不可替代！原因：{'；'.join(issues)}。"
    else:
        stock_txt = f"库存 {live_cand.get('stock', 0):,}" if live_cand.get("stock") is not None else ""
        price_txt = f"参考单价 ¥{cand_price:.3f}（较原厂 ¥{orig_price:.3f} {('降本 ' + str(saving_pct) + '%') if saving_pct > 0 else '价差 ' + str(saving_pct) + '%'}）" if (orig_price > 0 and cand_price > 0) else ""
        advice = (
            f"【在线实时召回 · 待手册核验】已从立创实时库匹配国产在售料 {live_cand['mpn']}（{live_cand['manufacturer']}，{live_cand.get('lcsc_code', '')}，{stock_txt}）。"
            f"{price_txt}。基础电参数已初筛通过，点击右侧官方 Datasheet 核对引脚与热阻后即可一键入库升级为确定性预审。"
        )

    return {
        "rule_version": RULE_ENGINE_VERSION,
        "catalog_source": "live_lcsc",
        "orig_mpn": live_orig["mpn"],
        "orig_manufacturer": live_orig["manufacturer"],
        "orig_package": live_orig.get("package", ""),
        "orig_price_cny": orig_price,
        "orig_pdf": "",
        "orig_pdf_url": live_orig.get("pdf_url", ""),
        "orig_lcsc_code": live_orig.get("lcsc_code", ""),
        "orig_lcsc_url": live_orig.get("lcsc_url", ""),
        "cand_mpn": live_cand["mpn"],
        "cand_manufacturer": live_cand["manufacturer"],
        "cand_package": live_cand.get("package", ""),
        "cand_price_cny": cand_price,
        "cand_pdf": "",
        "cand_pdf_url": live_cand.get("pdf_url", ""),
        "cand_lcsc_code": live_cand.get("lcsc_code", ""),
        "cand_lcsc_url": live_cand.get("lcsc_url", ""),
        "cand_stock": int(live_cand.get("stock") or 0),
        "cand_verification_status": "PROVISIONAL_LIVE",
        "category": live_orig.get("category", "General-IC"),
        "status": severity,
        "pin_to_pin": False,
        "partial_pinout": True,
        "mod_level": 0 if same_pkg else 2,
        "mod_code": "L0*" if same_pkg else "L2*",
        "mod_desc": "在线同封装候选（待核对引脚）" if same_pkg else "在线跨封装候选（待核对引脚与焊盘）",
        "can_adopt_zero_mod": False,
        "can_adopt_max_saving": False,
        "subcircuit_checks": subcircuit_checks,
        "eco_patches": [],
        "scores": {"zero_mod": round(base_score, 1), "max_saving": round(base_score, 1)},
        "price_saving_pct": saving_pct,
        "issues": issues,
        "engineering_advice": advice,
        "used_maas": False,
        "param_comparisons": param_comparisons,
        "pin_comparisons": [],
        "package_match": pkg_match,
        "verification_scope": {
            "level": "LIVE_CATALOG_PROVISIONAL",
            "label": "在线实时元器件库初筛（待拉取官方 PDF 核验引脚与极限热阻）",
            "covered": ["立创实时在售料号与参考价", "封装匹配初筛", "公开标称耐压/电流/输出电压初筛"],
            "not_covered": ["逐引脚 Pin-to-Pin 核验", "绝对最大极限与热阻结温计算", "SPICE 动态仿真与实板测试"],
        },
        "bench_test_checklist": [
            {
                "id": "LIVE-01",
                "category": "手册引脚核验",
                "priority": "HIGH",
                "title": "核对原厂与国产候选官方 Datasheet 引脚定义与极限参数",
                "reason": "该芯片来自立创实时元器件库初筛，尚未入本地核验库，量产替换前须核对引脚顺序、EN 极性与热阻 RθJA。",
            },
            {
                "id": "LIVE-02",
                "category": "实板验证",
                "priority": "MEDIUM",
                "title": "样机上电带载温升与瞬态纹波实测",
                "reason": "确认替换器件在实际工况下的稳态温升与动态响应满足整机余量。",
            },
        ],
        "cache_hit": False,
    }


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
    live_matched_c = 0
    maas_recall_calls = 0
    eco_patch_total = 0
    cost_before = 0.0
    cost_after = 0.0
    priced_items_count = 0
    used_maas_any = False
    cache_hits_in_run = 0

    # 预先识别未命中本地 DB 的库外器件，并发预热立创实时库 + 国产候选召回（带 MaaS 预算线程锁）
    prefetched_live_audit: dict[int, tuple[dict[str, Any] | None, list[dict[str, Any]], bool]] = {}
    if settings.LIVE_CATALOG_ENABLED:
        live_targets: list[tuple[int, str, str, str]] = []
        for idx_i, it_i in enumerate(bom_items):
            mq = it_i["mpn"].strip()
            orig_i, amb_i = match_component_by_mpn(db, mq)
            if orig_i is None and not amb_i:
                live_targets.append((idx_i, mq, str(it_i.get("lcsc_code") or ""), str(it_i.get("package") or "")))

        if live_targets:
            maas_budget_lock = threading.Lock()
            maas_reserved = [0]

            def _prefetch_one(target: tuple[int, str, str, str]) -> tuple[int, dict[str, Any] | None, list[dict[str, Any]], bool]:
                idx_t, mq_t, lcsc_t, pkg_t = target
                l_orig = lookup_live_component(mq_t, lcsc_code=lcsc_t, package=pkg_t)
                if not l_orig or l_orig.get("origin_type") == "domestic" or l_orig.get("category") == "Non-IC-Passive":
                    return idx_t, l_orig, [], False
                with maas_budget_lock:
                    allow_m = maas_reserved[0] < settings.MAAS_MAX_RECALL_CALLS_PER_BOM
                    if allow_m:
                        maas_reserved[0] += 1
                cands_t, spent_m = search_live_domestic_candidates(l_orig, max_candidates=4, allow_maas_recall=allow_m)
                if allow_m and not spent_m:
                    # 命中磁盘缓存未实际消耗 MaaS 额度，归还预算
                    with maas_budget_lock:
                        maas_reserved[0] = max(0, maas_reserved[0] - 1)
                return idx_t, l_orig, cands_t, spent_m

            with ThreadPoolExecutor(max_workers=4) as pool:
                for idx_r, l_o, l_c, s_m in pool.map(_prefetch_one, live_targets):
                    prefetched_live_audit[idx_r] = (l_o, l_c, s_m)

    for idx_item, item in enumerate(bom_items):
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
            # Tier 2：使用并发预热后的立创实时库结果完成库外芯片国产候选初筛
            if idx_item in prefetched_live_audit:
                live_orig, prefetched_cands, spent_maas = prefetched_live_audit[idx_item]
            else:
                live_orig = (
                    lookup_live_component(
                        mpn_query,
                        lcsc_code=str(item.get("lcsc_code") or ""),
                        package=str(item.get("package") or ""),
                    )
                    if settings.LIVE_CATALOG_ENABLED
                    else None
                )
                prefetched_cands = []
                spent_maas = False
            if live_orig:
                live_matched_c += 1
                if live_orig.get("origin_type") == "domestic":
                    green_c += 1
                    results.append(
                        {
                            "bom_item": item,
                            "matched": True,
                            "catalog_source": "live_lcsc",
                            "adopted": False,
                            "best_status": "GREEN",
                            "best_candidate": None,
                            "all_candidates": [],
                            "live_orig": live_orig,
                            "note": (
                                f"经立创实时库核对，{live_orig['mpn']}（{live_orig['manufacturer']}，{live_orig.get('lcsc_code', '')}）"
                                f"本身已是国产芯片（库存 {live_orig.get('stock', 0):,}），无需再做国产替代。"
                            ),
                        }
                    )
                    continue

                if live_orig.get("category") == "Non-IC-Passive":
                    unmatched_c += 1
                    results.append(
                        {
                            "bom_item": item,
                            "matched": False,
                            "catalog_source": "live_lcsc",
                            "adopted": False,
                            "best_status": "UNMATCHED",
                            "best_candidate": None,
                            "all_candidates": [],
                            "live_orig": live_orig,
                            "note": (
                                f"经立创实时库核对，{live_orig['mpn']}（{live_orig.get('catalog_name') or '无源/非IC器件'}）"
                                "属于无源或非核心芯片器件，不纳入国产 IC 替代预审。"
                            ),
                        }
                    )
                    continue

                if idx_item in prefetched_live_audit:
                    live_cands = prefetched_cands
                else:
                    allow_maas = maas_recall_calls < settings.MAAS_MAX_RECALL_CALLS_PER_BOM
                    live_cands, spent_maas = search_live_domestic_candidates(
                        live_orig, max_candidates=4, allow_maas_recall=allow_maas
                    )
                if spent_maas:
                    maas_recall_calls += 1
                    used_maas_any = True
                raw_live_evals = [_build_live_evaluation(live_orig, lc, item, norm_pkg_pref) for lc in live_cands]
                if has_pkg_pref and norm_pkg_pref["filter_mode"] == "hard_filter":
                    live_evals = [ev for ev in raw_live_evals if (ev.get("package_match") or {}).get("matched")]
                else:
                    live_evals = raw_live_evals
                live_evals = _rank_candidates(
                    live_evals,
                    norm_mode,
                    mod_tolerance=norm_tol,
                    apply_pkg_bonus=has_pkg_pref,
                )
                best_live = live_evals[0] if live_evals else None
                if best_live:
                    st_live = best_live["status"]
                    if st_live == "RED":
                        red_c += 1
                    else:
                        review_c += 1
                    results.append(
                        {
                            "bom_item": item,
                            "matched": True,
                            "catalog_source": "live_lcsc",
                            "adopted": False,
                            "best_status": st_live,
                            "best_candidate": best_live,
                            "all_candidates": live_evals,
                            "live_orig": live_orig,
                            "note": (
                                f"已通过立创实时库识别原厂 {live_orig['mpn']}（{live_orig['manufacturer']} / {live_orig['category']} / {live_orig['package']}），"
                                f"召回 {len(live_evals)} 颗在售国产候选（待手册引脚核验后可一键入库升级为确定性预审）。"
                            ),
                        }
                    )
                    continue
                else:
                    review_c += 1
                    results.append(
                        {
                            "bom_item": item,
                            "matched": True,
                            "catalog_source": "live_lcsc",
                            "adopted": False,
                            "best_status": "REVIEW_REQUIRED",
                            "best_candidate": None,
                            "all_candidates": [],
                            "live_orig": live_orig,
                            "note": (
                                f"已通过立创实时库识别原厂 {live_orig['mpn']}（{live_orig['manufacturer']} / {live_orig['category']} / {live_orig['package']}），"
                                "当前筛选条件下暂未召回同规在售国产料，建议放宽封装策略或上传原厂 PDF 手册入库核验。"
                            ),
                        }
                    )
                    continue

            unmatched_c += 1
            results.append(
                {
                    "bom_item": item,
                    "matched": False,
                    "adopted": False,
                    "best_status": "UNMATCHED",
                    "best_candidate": None,
                    "all_candidates": [],
                    "note": "RDS 芯片库及在线实时库暂未收录该型号（未计入已核价 BOM 分母），可上传原厂 PDF 手册入库核验。",
                }
            )
            continue

        # 若本地库命中的原件本身已是国产芯片，直接标记为无需再做国产替代（与 live_lcsc 口径一致）
        if getattr(orig, "origin_type", "imported") == "domestic":
            green_c += 1
            results.append(
                {
                    "bom_item": item,
                    "item_uid": item.get("item_uid") or f"{item.get('designator', '')}-{item.get('mpn', '')}",
                    "matched": True,
                    "adopted": False,
                    "best_status": "GREEN",
                    "best_candidate": None,
                    "all_candidates": [],
                    "note": f"经 RDS 芯片库核对，{orig.mpn}（{orig.manufacturer}）本身已是国产芯片，无需再做国产替代。",
                }
            )
            continue

        # F01 + BE-02：按解析出的器件品类严格校验必填工况字段（与 /api/compare 共用同一门禁）
        missing_req_keys = get_missing_required_conditions(orig.category, item)
        if missing_req_keys:
            item["missing_required_fields"] = missing_req_keys
            miss_msg = f"缺少必填工况字段: {', '.join(missing_req_keys)}（禁止自动采纳，请补全后复审）"
            row_errs.append(miss_msg)
            # 同步汇总到 input_errors_summary
            existing_err_entry = next(
                (e for e in input_errors_summary if e.get("row_number") == item.get("row_number") and e.get("mpn") == item.get("mpn", "")),
                None,
            )
            if existing_err_entry is not None:
                existing_err_entry["errors"].append(miss_msg)
            else:
                input_errors_summary.append(
                    {
                        "row_number": item.get("row_number"),
                        "designator": item.get("designator", ""),
                        "mpn": item.get("mpn", ""),
                        "errors": [miss_msg],
                    }
                )

        has_qty_error = any("Quantity" in e or "数量" in e for e in row_errs)
        item["has_quantity_error"] = has_qty_error
        qty = item["quantity"]
        if not has_qty_error:
            priced_items_count += 1
            cost_before += orig.unit_price_cny * qty

        orig_subfamily = _infer_subfamily(orig)
        domestic_cands = [
            c
            for c in db.query(Component)
            .filter(Component.category == orig.category, Component.origin_type == "domestic", Component.mpn != orig.mpn)
            .all()
            if _infer_subfamily(c) == orig_subfamily
        ]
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
            # F01 + F05：缺失必填工况或存在输入解析错误时，同步降级整行所有候选（best 与 all_candidates 100% 一致），严禁自动采纳
            blocked_by_input = bool(missing_req_keys or row_errs)
            if blocked_by_input:
                patched_evals: list[dict[str, Any]] = []
                for ev_item in evaluations:
                    ev_copy = dict(ev_item)
                    ev_copy["can_adopt_zero_mod"] = False
                    ev_copy["can_adopt_max_saving"] = False
                    if ev_copy["status"] != "RED":
                        ev_copy["status"] = "REVIEW_REQUIRED"
                    patched_evals.append(ev_copy)
                evaluations = patched_evals
                best = evaluations[0]
                item_note = "；".join(row_errs)

            st = best["status"]

            if st == "GREEN":
                green_c += 1
            elif st == "YELLOW":
                yellow_c += 1
            elif st == "REVIEW_REQUIRED":
                review_c += 1
            else:
                red_c += 1

            # 严格按模式可采纳门禁决策（L2 及缺参/错误输入绝不自动采纳）
            if not blocked_by_input:
                if norm_mode == "zero_mod" and best["can_adopt_zero_mod"]:
                    adopted = True
                elif norm_mode == "max_saving" and best["can_adopt_max_saving"]:
                    adopted = True

            if not has_qty_error:
                if adopted:
                    adopted_c += 1
                    cost_after += best["cand_price_cny"] * qty
                    eco_patch_total += len([p for p in best.get("eco_patches", []) if p.get("verified")])
                else:
                    cost_after += orig.unit_price_cny * qty
        else:
            unmatched_c += 1
            st = "UNMATCHED"
            if not has_qty_error:
                cost_after += orig.unit_price_cny * qty
            if filtered_out_all:
                item_note = "当前封装硬过滤条件下无候选料，建议切换为偏好加权或放宽封装选择"

        entry_obj: dict[str, Any] = {
            "bom_item": item,
            "item_uid": item.get("item_uid") or f"{item.get('designator', '')}-{item.get('mpn', '')}",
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
        "live_matched_count": live_matched_c,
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


def recompute_audit_summary(stored: dict[str, Any]) -> dict[str, Any]:
    """
    P1-01：深度核验回写后，按原审查记录的 mode / mod_tolerance / package_preference
    完整重排所有条目候选、重判 adopted、重算状态计数与成本汇总，确保明细、汇总、数据库列与 Excel 100% 一致。
    """
    norm_tol = (str(stored.get("mod_tolerance") or "")).strip().upper() or None
    raw_mode = str(stored.get("mode") or "zero_mod")
    if norm_tol in ("L0", "L1", "L2"):
        norm_mode = "zero_mod" if norm_tol == "L0" else "max_saving"
    else:
        norm_mode = "max_saving" if raw_mode == "max_saving" else "zero_mod"
        norm_tol = "L1" if norm_mode == "max_saving" else "L0"

    has_pkg_pref = stored.get("package_preference") is not None
    items = stored.get("items") or []

    green_c = yellow_c = red_c = review_c = unmatched_c = adopted_c = 0
    eco_patch_total = 0
    cost_before = 0.0
    cost_after = 0.0
    priced_items_count = 0

    for entry in items:
        bi = entry.get("bom_item") or {}
        row_errs = list(bi.get("input_errors") or [])
        missing_req = list(bi.get("missing_required_fields") or [])
        has_qty_error = bool(bi.get("has_quantity_error")) or any("Quantity" in e or "数量" in e for e in row_errs)
        blocked_by_input = bool(row_errs or missing_req)
        qty = int(bi.get("quantity") or 1)

        matched = bool(entry.get("matched"))
        if not matched:
            entry["adopted"] = False
            if entry.get("best_status") == "REVIEW_REQUIRED":
                review_c += 1
            else:
                unmatched_c += 1
            continue

        cands = list(entry.get("all_candidates") or [])
        if cands:
            if blocked_by_input:
                patched_cands: list[dict[str, Any]] = []
                for ev_item in cands:
                    ev_copy = dict(ev_item)
                    ev_copy["can_adopt_zero_mod"] = False
                    ev_copy["can_adopt_max_saving"] = False
                    if ev_copy.get("status") != "RED":
                        ev_copy["status"] = "REVIEW_REQUIRED"
                    patched_cands.append(ev_copy)
                cands = patched_cands

            cands = _rank_candidates(
                cands,
                norm_mode,
                mod_tolerance=norm_tol,
                apply_pkg_bonus=has_pkg_pref,
            )
            entry["all_candidates"] = cands
            best = cands[0]
            entry["best_candidate"] = best
            st = str(best.get("status") or "REVIEW_REQUIRED")
            entry["best_status"] = st

            is_provisional_only = (
                entry.get("catalog_source") == "live_lcsc"
                and str(best.get("cand_verification_status") or "") == "PROVISIONAL_LIVE"
            )

            if is_provisional_only:
                entry["adopted"] = False
                if st == "RED":
                    red_c += 1
                else:
                    review_c += 1
                continue

            # 本地核验或已完成深度核验升级的条目：按与 audit_bom 一致的口径计入汇总与成本
            if st == "GREEN":
                green_c += 1
            elif st == "YELLOW":
                yellow_c += 1
            elif st == "REVIEW_REQUIRED":
                review_c += 1
            else:
                red_c += 1

            adopted = False
            if not blocked_by_input:
                if norm_mode == "zero_mod" and bool(best.get("can_adopt_zero_mod")):
                    adopted = True
                elif norm_mode == "max_saving" and bool(best.get("can_adopt_max_saving")):
                    adopted = True
            entry["adopted"] = adopted

            orig_price = float(best.get("orig_price_cny") or 0.0)
            cand_price = float(best.get("cand_price_cny") or 0.0)
            if not has_qty_error:
                priced_items_count += 1
                cost_before += orig_price * qty
                if adopted:
                    adopted_c += 1
                    cost_after += cand_price * qty
                    eco_patch_total += len([p for p in (best.get("eco_patches") or []) if p.get("verified")])
                else:
                    cost_after += orig_price * qty
        else:
            entry["adopted"] = False
            st = str(entry.get("best_status") or "UNMATCHED")
            if st == "GREEN":
                green_c += 1
            elif st == "REVIEW_REQUIRED":
                review_c += 1
            elif st == "RED":
                red_c += 1
            else:
                unmatched_c += 1

    total_n = len(items)
    priced_cov_pct = round((priced_items_count / total_n) * 100.0, 1) if total_n > 0 else 0.0
    saving_pct = round(((cost_before - cost_after) / cost_before) * 100.0, 1) if cost_before > 0 else 0.0

    stored["total_items"] = total_n
    stored["adopted_count"] = adopted_c
    stored["green_count"] = green_c
    stored["yellow_count"] = yellow_c
    stored["review_count"] = review_c
    stored["red_count"] = red_c
    stored["unmatched_count"] = unmatched_c
    stored["priced_items_count"] = priced_items_count
    stored["priced_coverage_pct"] = priced_cov_pct
    stored["eco_patch_total"] = eco_patch_total
    stored["cost_before_cny"] = round(cost_before, 2)
    stored["cost_after_cny"] = round(cost_after, 2)
    stored["cost_saving_cny"] = round(cost_before - cost_after, 2)
    stored["cost_saving_pct"] = saving_pct
    return stored
