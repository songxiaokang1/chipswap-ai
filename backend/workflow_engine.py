from __future__ import annotations

import base64
from concurrent.futures import ThreadPoolExecutor
import json
import math
import re
from typing import Any

import httpx
import pymupdf as fitz
from sqlalchemy import func
from sqlalchemy.orm import Session

from backend.config import settings
from backend.database import Component
from backend.live_catalog import lookup_live_component
from backend.taxonomy import get_category_label

# ==================== 1. 动态工况 Schema 定义 ====================

def _field(
    key: str,
    label: str,
    unit: str,
    required: bool,
    input_type: str = "number",
    default_value: Any = None,
    options: list[str] | None = None,
    placeholder: str = "",
    help_text: str = "",
) -> dict[str, Any]:
    return {
        "key": key,
        "label": label,
        "unit": unit,
        "required": required,
        "input_type": input_type,
        "default_value": default_value,
        "options": options or [],
        "placeholder": placeholder,
        "help_text": help_text,
    }


_F_VIN = _field(
    "design_vin_max",
    "最大输入母线电压 Vin_max",
    "V",
    True,
    "number",
    None,
    placeholder="如 12.0 / 24.0",
    help_text="电路实际最高输入电压（含电源波动），用于耐压 SOA 与最坏热功耗校验",
)
_F_VIN_MIN = _field(
    "design_vin_min",
    "最低输入母线电压 Vin_min",
    "V",
    False,
    "number",
    None,
    placeholder="选填，如 4.75 / 10.8",
    help_text="电路实际最低输入电压（欠压波动下限），用于最低启动电压、LDO 压差与 Buck 最大占空比校验",
)
_F_VIN_MODE = _field(
    "vin_mode",
    "输入电源模式",
    "",
    False,
    "select",
    "fixed",
    options=["fixed", "range"],
    placeholder="选择固定供电或波动范围",
    help_text="fixed=固定稳压供电；range=波动范围供电（必须填写最低输入电压 Vin_min）",
)
_F_VOUT = _field(
    "vout_target",
    "目标输出电压 Vout",
    "V",
    True,
    "number",
    None,
    placeholder="如 3.3 / 5.0",
    help_text="该电源轨期望稳压输出电压",
)
_F_ILOAD_REQ = _field(
    "iload_a",
    "最大持续负载电流 Iload",
    "A",
    True,
    "number",
    None,
    placeholder="如 0.5 / 2.0",
    help_text="持续工作最大负载电流，用于电流包络与结温功耗计算",
)
_F_ILOAD_OPT = _field(
    "iload_a",
    "最大持续负载电流 Iload",
    "A",
    False,
    "number",
    None,
    placeholder="如 0.05",
    help_text="选填，用于估算静态与带载温升",
)
_F_RTOP = _field(
    "rtop_kohm",
    "反馈上分压电阻 Rtop",
    "kΩ",
    True,
    "number",
    None,
    placeholder="如 30.9",
    help_text="FB 引脚至 Vout 的上分压电阻阻值，用于基准电压差异与 E96 补丁反解",
)
_F_RBOT = _field(
    "rbot_kohm",
    "反馈下分压电阻 Rbot",
    "kΩ",
    True,
    "number",
    None,
    placeholder="如 10.0",
    help_text="FB 引脚至 GND 的下分压电阻阻值（必须 > 0）",
)
_F_EN_NET = _field(
    "en_net",
    "使能引脚 EN 连接网络",
    "",
    False,
    "select",
    None,
    options=["FLOAT", "GPIO", "VIN", "GND"],
    placeholder="选择 EN 连接方式",
    help_text="用于校验 EN 引脚耐压击穿（如直连 VIN）及高/低有效极性死锁",
)
_F_INDUCTOR = _field(
    "inductor_uh",
    "功率电感感值 L",
    "µH",
    False,
    "number",
    None,
    placeholder="如 4.7 / 15.0",
    help_text="选填，用于核验开关频率变更后的电流纹波与峰值电感电流",
)
_F_COUT_TYPE = _field(
    "cout_type",
    "输出电容类型 Cout",
    "",
    True,
    "select",
    "MLCC",
    options=["MLCC", "Tantalum", "Electrolytic"],
    placeholder="选择输出电容类型",
    help_text="传统 LDO 对超低 ESR 陶瓷电容 (MLCC) 可能自激振荡",
)
_F_MCU_IO_REQ = _field(
    "mcu_io_v",
    "控制侧 MCU IO 电平",
    "V",
    True,
    "select",
    "3.3",
    options=["3.3", "5.0"],
    placeholder="选择 IO 逻辑电平",
    help_text="用于跨压逻辑接口（如 3.3V MCU 驱动 5V RS-485）噪声容限校验",
)
_F_MCU_IO_OPT = _field(
    "mcu_io_v",
    "控制侧 IO 逻辑电平",
    "V",
    False,
    "select",
    "3.3",
    options=["3.3", "5.0"],
    placeholder="选择 IO 逻辑电平",
    help_text="选填，用于核对接口逻辑电平兼容性",
)
_F_TAMB = _field(
    "tamb_c",
    "最高工作环境温度 Tamb",
    "°C",
    False,
    "number",
    55,
    placeholder="默认 55",
    help_text="机箱内最高环境温度，用于结温 Tj = Tamb + Pd * RθJA 热降额校验",
)

CATEGORY_CONDITION_SCHEMAS: dict[str, list[dict[str, Any]]] = {
    "DC-DC-Adj": [_F_VIN, _F_VIN_MIN, _F_VIN_MODE, _F_VOUT, _F_ILOAD_REQ, _F_RTOP, _F_RBOT, _F_EN_NET, _F_INDUCTOR, _F_TAMB],
    "DC-DC-SOT23": [_F_VIN, _F_VIN_MIN, _F_VIN_MODE, _F_VOUT, _F_ILOAD_REQ, _F_RTOP, _F_RBOT, _F_EN_NET, _F_INDUCTOR, _F_TAMB],
    "DC-DC-Fixed": [_F_VIN, _F_VIN_MIN, _F_VIN_MODE, _F_VOUT, _F_ILOAD_REQ, _F_EN_NET, _F_INDUCTOR, _F_TAMB],
    "DC-DC-Boost": [_F_VIN, _F_VIN_MIN, _F_VIN_MODE, _F_VOUT, _F_ILOAD_REQ, _F_RTOP, _F_RBOT, _F_EN_NET, _F_INDUCTOR, _F_TAMB],
    "LDO": [_F_VIN, _F_VIN_MIN, _F_VIN_MODE, _F_VOUT, _F_ILOAD_REQ, _F_COUT_TYPE, _F_TAMB],
    "Battery-Charger": [_F_VIN, _F_ILOAD_OPT, _F_TAMB],
    "OpAmp": [_F_VIN, _F_ILOAD_OPT, _F_TAMB],
    "Timer": [_F_VIN, _F_ILOAD_OPT, _F_TAMB],
    "Interface": [_F_VIN, _F_MCU_IO_REQ, _F_TAMB],
    "CAN": [_F_VIN, _F_MCU_IO_REQ, _F_TAMB],
    "EEPROM-I2C": [_F_VIN, _F_MCU_IO_OPT, _F_TAMB],
    "MCU": [_F_VIN, _F_MCU_IO_OPT, _F_TAMB],
    "USB-UART": [_F_VIN, _F_MCU_IO_OPT, _F_TAMB],
}

DEFAULT_CONDITION_SCHEMA: list[dict[str, Any]] = [_F_VIN, _F_ILOAD_OPT, _F_TAMB]

# 按品类提供的典型工程假设工况（供前端“一键补全典型工况”使用，标注为假设值待工程师核对）
TYPICAL_CONDITIONS_BY_CATEGORY: dict[str, dict[str, Any]] = {
    "DC-DC-Adj": {"design_vin_max": 12.0, "vout_target": 5.0, "iload_a": 1.0, "rtop_kohm": 30.9, "rbot_kohm": 10.0, "en_net": "FLOAT", "tamb_c": 55},
    "DC-DC-SOT23": {"design_vin_max": 12.0, "vout_target": 3.3, "iload_a": 0.6, "rtop_kohm": 30.9, "rbot_kohm": 10.0, "en_net": "GPIO", "tamb_c": 55},
    "DC-DC-Fixed": {"design_vin_max": 24.0, "vout_target": 5.0, "iload_a": 1.5, "en_net": "GND", "tamb_c": 55},
    "DC-DC-Boost": {"design_vin_max": 5.0, "vout_target": 12.0, "iload_a": 0.5, "rtop_kohm": 191.0, "rbot_kohm": 10.0, "en_net": "VIN", "tamb_c": 55},
    "LDO": {"design_vin_max": 5.0, "vout_target": 3.3, "iload_a": 0.3, "cout_type": "MLCC", "tamb_c": 55},
    "Battery-Charger": {"design_vin_max": 5.0, "iload_a": 0.5, "tamb_c": 55},
    "OpAmp": {"design_vin_max": 12.0, "iload_a": 0.02, "tamb_c": 55},
    "Timer": {"design_vin_max": 5.0, "iload_a": 0.02, "tamb_c": 55},
    "Interface": {"design_vin_max": 5.0, "mcu_io_v": "3.3", "tamb_c": 55},
    "CAN": {"design_vin_max": 5.0, "mcu_io_v": "3.3", "tamb_c": 55},
    "EEPROM-I2C": {"design_vin_max": 3.3, "mcu_io_v": "3.3", "tamb_c": 55},
    "MCU": {"design_vin_max": 3.3, "mcu_io_v": "3.3", "tamb_c": 55},
    "USB-UART": {"design_vin_max": 5.0, "mcu_io_v": "3.3", "tamb_c": 55},
    "MOSFET": {"design_vin_max": 12.0, "iload_a": 1.0, "tamb_c": 55},
    "General-IC": {"design_vin_max": 5.0, "iload_a": 0.1, "tamb_c": 55},
}


def get_schema_for_category(category: str | None) -> list[dict[str, Any]]:
    if category and category in CATEGORY_CONDITION_SCHEMAS:
        return [dict(f) for f in CATEGORY_CONDITION_SCHEMAS[category]]
    return [dict(f) for f in DEFAULT_CONDITION_SCHEMA]


_COUT_TYPE_ALIASES: dict[str, str] = {
    "mlcc": "MLCC",
    "ceramic": "MLCC",
    "ceramic cap": "MLCC",
    "陶瓷": "MLCC",
    "陶瓷电容": "MLCC",
    "贴片电容": "MLCC",
    "瓷片电容": "MLCC",
    "多层陶瓷电容": "MLCC",
    "tantalum": "Tantalum",
    "tant": "Tantalum",
    "钽": "Tantalum",
    "钽电容": "Tantalum",
    "electrolytic": "Electrolytic",
    "elec": "Electrolytic",
    "aluminum": "Electrolytic",
    "电解": "Electrolytic",
    "电解电容": "Electrolytic",
    "铝电解": "Electrolytic",
    "铝电解电容": "Electrolytic",
}

_EN_NET_ALIASES: dict[str, str] = {
    "float": "FLOAT",
    "floating": "FLOAT",
    "nc": "FLOAT",
    "浮空": "FLOAT",
    "悬空": "FLOAT",
    "gpio": "GPIO",
    "mcu": "GPIO",
    "单片机": "GPIO",
    "io": "GPIO",
    "vin": "VIN",
    "vcc": "VIN",
    "电源": "VIN",
    "直连电源": "VIN",
    "gnd": "GND",
    "ground": "GND",
    "接地": "GND",
}


_VIN_MODE_ALIASES: dict[str, str] = {
    "fixed": "fixed",
    "fix": "fixed",
    "constant": "fixed",
    "固定": "fixed",
    "固定供电": "fixed",
    "恒定": "fixed",
    "稳压": "fixed",
    "range": "range",
    "variable": "range",
    "wide": "range",
    "波动": "range",
    "波动范围": "range",
    "波动供电": "range",
    "范围": "range",
    "宽压": "range",
}


def normalize_enum_field(key: str, raw_val: Any) -> tuple[str, str | None]:
    """N01 + BE-01：归一化常见中英文枚举别名，拒绝无法识别的非法枚举值"""
    if raw_val is None:
        return "", None
    s = str(raw_val).strip()
    if not s:
        return "", None
    sl = s.lower()
    if key == "cout_type":
        if sl in _COUT_TYPE_ALIASES:
            return _COUT_TYPE_ALIASES[sl], None
        return "", f"输出电容类型 Cout_Type='{s}' 不在支持枚举中（可选：MLCC/陶瓷电容、Tantalum/钽电容、Electrolytic/电解电容）"
    if key == "en_net":
        if sl in _EN_NET_ALIASES:
            return _EN_NET_ALIASES[sl], None
        return "", f"使能连接网络 EN_Net='{s}' 不在支持枚举中（可选：FLOAT/浮空、GPIO、VIN、GND）"
    if key == "vin_mode":
        if sl in _VIN_MODE_ALIASES:
            return _VIN_MODE_ALIASES[sl], None
        return "", f"输入电压模式 vin_mode='{s}' 非法（可选：fixed 固定供电 / range 波动范围）"
    return s, None


# ==================== 2. 封装族群分类与偏好策略 ====================

COMPACT_SMD_EXACT = {"SOT-23-3", "SOT-23-5", "SOT-23-6", "DFN", "QFN", "WLCSP", "SC-70"}
COMPACT_SMD_PREFIXES = ("SOT-23", "DFN-", "QFN-", "WLCSP", "SC-70", "BGA-", "CSP-")

EASY_SOLDER_EXACT = {
    "SOIC-8",
    "SOIC-8-EP",
    "SOP-8",
    "SOP-16",
    "SSOP-28",
    "SOT-223",
    "TO-263-5",
    "TO-252",
}
EASY_SOLDER_PREFIXES = ("SOIC-", "SOP-", "SSOP-", "TSSOP-", "SOT-223", "TO-263", "TO-252", "TO-220", "DIP-", "PDIP-")

PACKAGE_POLICIES: list[dict[str, str]] = [
    {"policy": "strict_same", "label": "严格同封装", "description": "仅匹配与原厂完全一致的封装（量产零改板首选）"},
    {"policy": "any", "label": "不限封装", "description": "允许所有封装参与评估与排序"},
    {"policy": "compact_smd", "label": "紧凑贴片优先", "description": "优先 SOT-23 / DFN / QFN / WLCSP / SC-70 等小体积贴片封装"},
    {"policy": "easy_solder", "label": "易焊接/通用封装优先", "description": "优先 SOIC / SOP / SSOP / SOT-223 / TO-263 / TO-252 / DIP 等易返修封装"},
    {"policy": "custom", "label": "自定义封装多选", "description": "按工程师手动勾选的目标封装列表进行过滤或加权"},
]


def classify_package_group(package: str) -> str:
    pkg = (package or "").strip().upper()
    if not pkg:
        return "multi_pin"
    if pkg in COMPACT_SMD_EXACT or any(pkg.startswith(p) for p in COMPACT_SMD_PREFIXES):
        return "compact_smd"
    if pkg in EASY_SOLDER_EXACT or any(pkg.startswith(p) for p in EASY_SOLDER_PREFIXES):
        return "easy_solder"
    return "multi_pin"


def get_available_packages(db: Session) -> dict[str, list[str]]:
    rows = db.query(Component.package).distinct().all()
    grouped: dict[str, list[str]] = {"compact_smd": [], "easy_solder": [], "multi_pin": []}
    seen: set[str] = set()
    for (pkg,) in rows:
        p = (pkg or "").strip()
        if not p:
            continue
        key = p.upper()
        if key in seen:
            continue
        seen.add(key)
        grp = classify_package_group(p)
        grouped[grp].append(p)
    for k in grouped:
        grouped[k].sort()
    return grouped


def _escape_like(text: str) -> str:
    return text.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


def _find_component_safe(db: Session, mpn: str) -> Component | None:
    q = (mpn or "").strip()
    if not q:
        return None
    comp = db.query(Component).filter(func.lower(Component.mpn) == q.lower()).first()
    if comp:
        return comp
    if len(q) < 3 or set(q).issubset({"%", "_", "*", "?"}):
        return None
    escaped = _escape_like(q.lower()) + "%"
    hits = db.query(Component).filter(func.lower(Component.mpn).like(escaped, escape="\\")).all()
    return hits[0] if len(hits) == 1 else None


def get_condition_schema_payload(
    db: Session,
    mpn: str | None = None,
    category: str | None = None,
) -> dict[str, Any]:
    available_packages = get_available_packages(db)
    comp_info: dict[str, Any] | None = None
    resolved_category = (category or "").strip() or None

    if mpn and mpn.strip():
        comp = _find_component_safe(db, mpn)
        if comp:
            comp_info = {
                "mpn": comp.mpn,
                "manufacturer": comp.manufacturer,
                "origin_type": comp.origin_type,
                "category": comp.category,
                "package": comp.package,
                "pin_count": comp.pin_count,
                "unit_price_cny": comp.unit_price_cny,
                "verification_status": comp.verification_status,
            }
            resolved_category = comp.category

    if resolved_category:
        fields = get_schema_for_category(resolved_category)
        return {
            "component": comp_info,
            "category": resolved_category,
            "fields": fields,
            "required_keys": [f["key"] for f in fields if f["required"]],
            "available_packages": available_packages,
            "package_policies": PACKAGE_POLICIES,
        }

    return {
        "component": comp_info,
        "category": None,
        "schemas": {cat: [dict(f) for f in fs] for cat, fs in CATEGORY_CONDITION_SCHEMAS.items()},
        "default_schema": [dict(f) for f in DEFAULT_CONDITION_SCHEMA],
        "available_packages": available_packages,
        "package_policies": PACKAGE_POLICIES,
    }


def normalize_package_preference(pref: dict[str, Any] | None) -> dict[str, Any]:
    if not pref:
        return {
            "policy": "strict_same",
            "preferred_packages": [],
            "filter_mode": "soft_boost",
        }
    policy = str(pref.get("policy") or "strict_same").strip()
    if policy not in ("any", "strict_same", "compact_smd", "easy_solder", "custom"):
        policy = "strict_same"
    filter_mode = str(pref.get("filter_mode") or "soft_boost").strip()
    if filter_mode not in ("hard_filter", "soft_boost"):
        filter_mode = "soft_boost"
    raw_pkgs = pref.get("preferred_packages") or []
    preferred_packages = [str(p).strip().upper() for p in raw_pkgs if str(p).strip()]
    return {
        "policy": policy,
        "preferred_packages": list(dict.fromkeys(preferred_packages)),
        "filter_mode": filter_mode,
    }


def evaluate_package_match(
    orig_pkg: str,
    cand_pkg: str,
    pref: dict[str, Any],
) -> dict[str, Any]:
    norm_pref = normalize_package_preference(pref)
    policy = norm_pref["policy"]
    filter_mode = norm_pref["filter_mode"]
    preferred = norm_pref["preferred_packages"]

    orig_u = (orig_pkg or "").strip().upper()
    cand_u = (cand_pkg or "").strip().upper()
    same_as_orig = bool(orig_u and cand_u and orig_u == cand_u)
    cand_group = classify_package_group(cand_u)

    matched = False
    reason = ""
    bonus = 0.0

    if policy == "any":
        matched = True
        reason = f"不限封装策略（候选封装 {cand_pkg}）"
        bonus = 2.0 if same_as_orig else 0.0
    elif policy == "strict_same":
        matched = same_as_orig
        reason = f"命中严格同封装 {cand_pkg}" if matched else f"候选封装 {cand_pkg} 与原厂 {orig_pkg} 不一致"
        bonus = 10.0 if matched else 0.0
    elif policy == "compact_smd":
        matched = cand_group == "compact_smd"
        reason = f"命中紧凑贴片封装族 {cand_pkg}" if matched else f"封装 {cand_pkg} 不属于紧凑贴片封装族"
        bonus = 12.0 if matched else 0.0
    elif policy == "easy_solder":
        matched = cand_group == "easy_solder"
        reason = f"命中易焊接/通用封装族 {cand_pkg}" if matched else f"封装 {cand_pkg} 不属于易焊接封装族"
        bonus = 12.0 if matched else 0.0
    elif policy == "custom":
        if not preferred:
            matched = True
            reason = f"未指定自定义封装列表，默认放行 {cand_pkg}"
            bonus = 0.0
        else:
            matched = cand_u in preferred
            reason = f"命中自定义偏好封装 {cand_pkg}" if matched else f"封装 {cand_pkg} 未在自定义偏好列表中"
            bonus = 12.0 if matched else 0.0

    return {
        "policy": policy,
        "filter_mode": filter_mode,
        "matched": matched,
        "same_as_orig": same_as_orig,
        "cand_package": cand_pkg,
        "match_reason": reason,
        "preference_bonus": bonus,
    }


# ==================== 3. 动态特性与仿真待实测清单生成器 ====================

def get_verification_scope() -> dict[str, Any]:
    return {
        "level": "STATIC_BOUNDARY_PRE_AUDIT",
        "label": "静态物理边界预审（不替代 SPICE 动态仿真与实板测试）",
        "covered": [
            "极限/推荐耐压 SOA",
            "Pin-to-Pin 引脚冲突",
            "反馈分压最坏容差",
            "热阻结温降额",
            "EN 逻辑与耐压",
        ],
        "not_covered": [
            "环路相位裕度/波特图",
            "负载阶跃瞬态响应",
            "EMI/EMC 辐射与传导",
            "PCB 布局寄生参数",
        ],
    }


_PKG_SIZE_RANK: dict[str, int] = {
    "compact_smd": 1,
    "easy_solder": 2,
    "multi_pin": 3,
}


def _extract_estimated_tj(eval_result: dict[str, Any]) -> tuple[float | None, bool]:
    """从 CA-ZDSA subcircuit_checks 提取估算结温与热告警状态"""
    tj_val: float | None = None
    thermal_warn = False
    for chk in eval_result.get("subcircuit_checks", []):
        if chk.get("rule_id") == "R_THERMAL_SOA":
            if chk.get("status") in ("YELLOW", "RED"):
                thermal_warn = True
            res_str = str(chk.get("result") or "")
            m = re.search(r"Tj\s*≈?\s*([0-9]+(?:\.[0-9]+)?)\s*°?C", res_str)
            if m:
                try:
                    tj_val = float(m.group(1))
                except ValueError:
                    pass
    return tj_val, thermal_warn


def _has_fsw_change(eval_result: dict[str, Any]) -> bool:
    for pc in eval_result.get("param_comparisons", []):
        if pc.get("param_key") == "fsw":
            ov = str((pc.get("orig") or {}).get("value") or "").strip()
            cv = str((pc.get("cand") or {}).get("value") or "").strip()
            if ov and cv and ov != cv:
                return True
    return False


def build_bench_test_checklist(
    orig: Component,
    cand: Component,
    eval_result: dict[str, Any],
    subcircuit: dict[str, Any] | None = None,
) -> list[dict[str, Any]]:
    sub = subcircuit or {}
    category = (orig.category or cand.category or "").strip()
    checklist: list[dict[str, Any]] = []
    seq = 1

    def add_item(cat: str, priority: str, title: str, reason: str) -> None:
        nonlocal seq
        checklist.append(
            {
                "id": f"BT-{seq:02d}",
                "category": cat,
                "priority": priority,
                "title": title,
                "reason": reason,
            }
        )
        seq += 1

    mod_level = int(eval_result.get("mod_level") or 0)
    has_l1_fb = mod_level == 1 or any(
        "反馈" in str(p.get("type") or "") or "Rtop" in str(p.get("target") or "")
        for p in eval_result.get("eco_patches", [])
    )
    fsw_changed = _has_fsw_change(eval_result)

    if category.startswith("DC-DC"):
        add_item(
            "动态瞬态响应",
            "HIGH",
            "满载/50%-100% 负载阶跃瞬态响应与输出纹波实测",
            "静态边界预审不覆盖开关环路瞬态过冲与下冲，须使用示波器实测输出纹波峰峰值与恢复时间。",
        )
        if has_l1_fb or fsw_changed:
            reasons = []
            if has_l1_fb:
                reasons.append("存在 L1 反馈分压电阻变更")
            if fsw_changed:
                reasons.append("原厂与候选开关频率存在差异")
            add_item(
                "环路稳定性",
                "HIGH",
                "复核环路补偿相位裕度与轻载啸叫/电感饱和电流",
                f"{'且'.join(reasons)}，需实测波特图（相位裕度 ≥45°）、轻载跳周期噪音及峰值电感电流不饱和。",
            )
        else:
            add_item(
                "启动与电磁兼容",
                "MEDIUM",
                "冷启动上电时序与近场 EMI 传导/辐射摸底测试",
                "不同厂商内部软启动斜率与开关边沿振铃存在差异，量产前建议核查上电浪涌与 EMI 裕量。",
            )
    elif category == "LDO":
        cout_type = str(sub.get("cout_type") or "").strip().upper()
        if cout_type == "MLCC" or any(c.get("rule_id") == "R_LDO_ESR" for c in eval_result.get("subcircuit_checks", [])):
            add_item(
                "环路稳定性",
                "HIGH",
                "实测冷启动与负载跳变下的输出振荡/稳定性（ESR 窗口验证）",
                "LDO 替换涉及输出电容类型/ESR 补偿特性（如 MLCC 低 ESR 场景），须实测全负载段无自激振荡。",
            )
        add_item(
            "电源抑制与瞬态",
            "MEDIUM",
            "实测负载瞬态响应与电源纹波抑制比 (PSRR)",
            "不同工艺 LDO 的动态负载瞬态与高频 PSRR 存在差异，建议在目标负载电流下示波器复核。",
        )
    elif category == "OpAmp":
        add_item(
            "模拟小信号特性",
            "HIGH",
            "闭环带宽、压摆率及输入失调电压实测",
            "静态规格无法替代实板反馈网络寄生效应验证，须实测信号链增益带宽积、阶跃压摆与零点漂移。",
        )
        add_item(
            "噪声与稳定性",
            "MEDIUM",
            "容性负载稳定性与输出噪声基底测试",
            "验证实际后级负载电容下运放无振铃，且满足传感器调理信噪比要求。",
        )
    elif category == "Interface":
        add_item(
            "通信信号完整性",
            "HIGH",
            "目标波特率下总线眼图/共模抗扰及 ESD 防护复测",
            "RS-485/接口收发器的边沿斜率、共模抑制与 ESD/浪涌钳位特性须在实板线缆环境下复测。",
        )
        add_item(
            "失效保护验证",
            "MEDIUM",
            "总线开路/短路/空闲状态失效保护电平核验",
            "确认国产收发器在总线浮空或终端匹配电阻接入时接收端逻辑不误触发。",
        )
    elif category in ("MCU", "USB-UART"):
        add_item(
            "固件与外设回归",
            "HIGH",
            "全量外设驱动兼容性、时钟精度与冷启动复位时序回归测试",
            f"{category} 涉及内部寄存器微差异、晶振起振裕度与 USB/外设枚举时序，须完成全功能回归验证。",
        )
        add_item(
            "高低温与异常恢复",
            "MEDIUM",
            "高低温上电复位、看门狗及掉电重启压力测试",
            "验证冷启动与电压跌落边界下固件启动与通信链路 100% 稳定。",
        )
    else:
        add_item(
            "实板功能验证",
            "MEDIUM",
            "实板上电时序与全工况功能回归测试",
            "静态边界预审通过后仍需完成样机实板带载与高低温功能验证。",
        )

    # 热裕度紧张或封装变小：自动追加 HIGH 优先级红外热成像烤机项
    tj_est, thermal_warn = _extract_estimated_tj(eval_result)
    orig_grp = classify_package_group(orig.package)
    cand_grp = classify_package_group(cand.package)
    smaller_pkg = _PKG_SIZE_RANK.get(cand_grp, 2) < _PKG_SIZE_RANK.get(orig_grp, 2)
    if (tj_est is not None and tj_est > 85.0) or thermal_warn or smaller_pkg:
        t_reasons = []
        if tj_est is not None and tj_est > 85.0:
            t_reasons.append(f"估算结温 Tj≈{tj_est:.1f}°C > 85°C")
        if thermal_warn:
            t_reasons.append("存在热降额告警")
        if smaller_pkg:
            t_reasons.append(f"封装由 {orig.package} 缩小为 {cand.package}（散热能力下降）")
        add_item(
            "热成像温升验证",
            "HIGH",
            "满载连续烤机 30 分钟红外热成像温升实测",
            f"{'，'.join(t_reasons)}，必须实测稳态壳温与 PCB 铜皮温升，确认未触及降额红线。",
        )

    return checklist[:4]


# ==================== 4. Step 1 入口 B：BOM / 原理图粗筛预填 ====================

_PASSIVE_DESIGNATOR_RE = re.compile(
    r"^(?:R|RN|RP|RV|RT|C|CP|CE|L|FB|BEAD|J|P|CN|CON|DC|D|LED|TVS|ZD|ESD|TP|SW|S|K|F|FU|X|Y|XTAL|B|BT|BUZ|BZ|H|MH|FID|NT)\d*$",
    re.IGNORECASE,
)

_VALUE_AS_DESIGNATOR_RE = re.compile(
    r"^\d+(?:\.\d+)?\s*(?:pF|nF|uF|µF|p|n|k|kΩ|M|MΩ|Ω|R|uH|mH|nH)$",
    re.IGNORECASE,
)

_IMAGE_EXTS = {".png", ".jpg", ".jpeg", ".webp"}
_BOM_EXTS = {".csv", ".xlsx"}


_PASSIVE_SMD_PKG_RE = re.compile(r"^(?:R|C|L)?(?:0201|0402|0603|0805|1206|1210|2010|2512)$", re.IGNORECASE)
_PASSIVE_SPEC_RE = re.compile(
    r"(?:贴片电阻|贴片电容|瓷片电容|电解电容|钽电容|贴片电感|磁珠|排阻|晶振|接插件|排针|排母|按键|拨码开关|蜂鸣器|电源插座|OLED模块|LCD模块|"
    r"\bresistor\b|\bcapacitor\b|\bmlcc\b|\binductor\b|\bferrite\s+bead\b|\bcrystal\b|\bheader\b|\bconnector\b|\bbuzzer\b|\btest\s*point\b|"
    r"^\d+(?:\.\d+)?\s*(?:pF|nF|uF|µF|kΩ|MΩ|Ω|kR|R|nH|uH|µH|mH)$)",
    re.IGNORECASE,
)


def is_passive_designator(designator: str) -> bool:
    d = (designator or "").strip()
    if not d:
        return False
    first_token = re.split(r"[\s,;/_\-]+", d)[0]
    if _VALUE_AS_DESIGNATOR_RE.match(first_token):
        return True
    return bool(_PASSIVE_DESIGNATOR_RE.match(first_token))


def is_passive_by_spec(mpn: str, package: str, comment: str) -> bool:
    m = (mpn or "").strip()
    p = (package or "").strip()
    c = (comment or "").strip()
    pu = p.upper()
    mu = m.upper()
    if _PASSIVE_SPEC_RE.search(m) or _PASSIVE_SPEC_RE.search(c):
        return True
    if any(k in pu for k in ("BUZ-", "DC-IN", "OLED", "LCD", "HDR-", "CONN")):
        return True
    if re.match(r"^(?:BLM\d|FCC0\d|GRM\d|RC0\d|CL\d{2}[A-Z]|DC005)", mu):
        return True
    if _PASSIVE_SMD_PKG_RE.match(p) and (re.match(r"^(?:RC|CR|CL|GRM|CC|VJ|ERJ|BLM|FCC)\d{2,4}", m, re.IGNORECASE) or p[0:1].upper() in ("R", "C", "L")):
        return True
    return False


def _match_component_in_db(db: Session, mpn: str) -> Component | None:
    return _find_component_safe(db, mpn)


def _build_prefilled_item(
    db: Session,
    designator: str,
    mpn: str,
    package: str,
    quantity: int,
    raw_subcircuit: dict[str, Any],
    source_tag: str,
    field_confidences: dict[str, str] | None = None,
    lcsc_code: str = "",
    inferred_fields: list[str] | None = None,
    enable_live_lookup: bool = True,
    preloaded_live_info: dict[str, Any] | None = None,
    row_number: int | None = None,
    raw_quantity: str | None = None,
    input_errors: list[str] | None = None,
) -> dict[str, Any]:
    comp = _match_component_in_db(db, mpn)
    live_info: dict[str, Any] | None = preloaded_live_info
    if comp is None and live_info is None and enable_live_lookup:
        live_info = lookup_live_component(mpn, lcsc_code=lcsc_code, package=package)

    matched_category = comp.category if comp else (live_info.get("category") if live_info else None)
    schema = get_schema_for_category(matched_category)
    conf_map = dict(field_confidences or {})
    inferred_set = set(inferred_fields or [])

    # 若库外芯片在立创查到固定输出电压且 BOM 未显式填写 vout_target，保守预填并标 medium
    merged_sub = dict(raw_subcircuit)
    if live_info and merged_sub.get("vout_target") in (None, ""):
        live_vout = (live_info.get("params") or {}).get("vout")
        if isinstance(live_vout, (int, float)):
            merged_sub["vout_target"] = live_vout
            inferred_set.add("vout_target")

    prefilled: dict[str, dict[str, Any]] = {}
    missing_required: list[str] = []

    for f in schema:
        key = f["key"]
        val = merged_sub.get(key)
        has_val = val is not None and str(val).strip() != ""
        if has_val:
            is_inf = key in inferred_set
            prefilled[key] = {
                "value": val,
                "source": "bom_desc_inferred" if is_inf else source_tag,
                "confidence": "medium" if is_inf else conf_map.get(key, "high" if source_tag == "bom_csv" else "medium"),
            }
        else:
            if f["required"]:
                missing_required.append(key)
                prefilled[key] = {
                    "value": None,
                    "source": "missing",
                    "confidence": "low",
                }
            elif f["default_value"] is not None:
                prefilled[key] = {
                    "value": f["default_value"],
                    "source": "default",
                    "confidence": "medium",
                }
            else:
                prefilled[key] = {
                    "value": None,
                    "source": "optional_empty",
                    "confidence": "low",
                }

    catalog_source = "local_verified" if comp is not None else ("live_lcsc" if live_info is not None else "unknown")
    resolved_mpn = comp.mpn if comp else (live_info["mpn"] if live_info else mpn)
    resolved_pkg = package or (comp.package if comp else (live_info.get("package", "") if live_info else ""))
    resolved_origin = (
        getattr(comp, "origin_type", "imported")
        if comp is not None
        else (str(live_info.get("origin_type") or "unknown") if live_info else "unknown")
    )
    is_already_domestic = resolved_origin == "domestic"

    return {
        "designator": designator or "U1",
        "mpn": resolved_mpn,
        "raw_mpn": mpn,
        "lcsc_code": lcsc_code or (live_info.get("lcsc_code", "") if live_info else ""),
        "manufacturer": comp.manufacturer if comp else (live_info.get("manufacturer", "") if live_info else ""),
        "origin_type": resolved_origin,
        "is_already_domestic": is_already_domestic,
        "matched_in_db": comp is not None,
        "matched_live": live_info is not None,
        "catalog_source": catalog_source,
        "live_pdf_url": live_info.get("pdf_url", "") if live_info else "",
        "live_lcsc_url": live_info.get("lcsc_url", "") if live_info else "",
        "live_unit_price_cny": live_info.get("unit_price_cny") if live_info else None,
        "matched_category": matched_category,
        "category_label": get_category_label(matched_category),
        "package": resolved_pkg,
        "quantity": max(1, int(quantity or 1)),
        "raw_quantity": raw_quantity,
        "row_number": row_number,
        "input_errors": [] if is_already_domestic else list(input_errors or []),
        "selected_by_default": False if is_already_domestic else (comp is not None or live_info is not None),
        "prefilled_subcircuit": prefilled,
        "missing_required_fields": [] if is_already_domestic else missing_required,
        "typical_defaults": TYPICAL_CONDITIONS_BY_CATEGORY.get(matched_category or "General-IC", TYPICAL_CONDITIONS_BY_CATEGORY["General-IC"]),
        "condition_schema": schema,
    }


def prescreen_bom_items(
    db: Session,
    parsed_items: list[dict[str, Any]],
    prescreen_mode: str = "bom_csv",
) -> dict[str, Any]:
    detected: list[dict[str, Any]] = []
    filtered_designators: list[str] = []
    live_hits = 0

    # 先筛选需要在线识别的库外候选行，并发预热立创实时库（3~4x 提速）
    active_rows: list[tuple[dict[str, Any], Component | None]] = []
    to_prefetch: list[tuple[int, str, str, str]] = []
    for item in parsed_items:
        mpn = str(item.get("mpn") or "").strip()
        designator = str(item.get("designator") or "").strip()
        pkg = str(item.get("package") or "").strip()
        comment = str(item.get("comment") or "").strip()
        comp = _match_component_in_db(db, mpn)

        # 自动过滤非 IC 无源器件（位号规则 + 封装/描述无源特征），除非明确命中芯片库 MPN
        if comp is None and (is_passive_designator(designator) or is_passive_by_spec(mpn, pkg, comment)):
            filtered_designators.append(designator or mpn)
            continue

        row_idx = len(active_rows)
        active_rows.append((item, comp))
        if comp is None and prescreen_mode != "demo_bom":
            to_prefetch.append((row_idx, mpn, str(item.get("lcsc_code") or ""), pkg))

    prefetched_live: dict[int, dict[str, Any] | None] = {}
    if to_prefetch:
        with ThreadPoolExecutor(max_workers=4) as pool:
            fut_map = {
                pool.submit(lookup_live_component, mpn, lcsc, pkg): r_idx
                for (r_idx, mpn, lcsc, pkg) in to_prefetch
            }
            for fut, r_idx in fut_map.items():
                try:
                    prefetched_live[r_idx] = fut.result()
                except Exception:
                    prefetched_live[r_idx] = None

    for r_idx, (item, _comp) in enumerate(active_rows):
        mpn = str(item.get("mpn") or "").strip()
        designator = str(item.get("designator") or "").strip()
        pkg = str(item.get("package") or "").strip()

        raw_sub = {
            "design_vin_max": item.get("design_vin_max"),
            "design_vin_min": item.get("design_vin_min"),
            "vin_mode": item.get("vin_mode") or None,
            "vout_target": item.get("vout_target"),
            "iload_a": item.get("iload_a"),
            "tamb_c": item.get("tamb_c"),
            "rtop_kohm": item.get("rtop_kohm"),
            "rbot_kohm": item.get("rbot_kohm"),
            "inductor_uh": item.get("inductor_uh"),
            "cout_type": item.get("cout_type") or None,
            "en_net": item.get("en_net") or None,
            "mcu_io_v": item.get("mcu_io_v"),
        }
        built = _build_prefilled_item(
            db=db,
            designator=designator,
            mpn=mpn,
            package=pkg,
            quantity=int(item.get("quantity") or 1),
            raw_subcircuit=raw_sub,
            source_tag="bom_csv",
            lcsc_code=str(item.get("lcsc_code") or ""),
            inferred_fields=list(item.get("inferred_fields") or []),
            enable_live_lookup=(prescreen_mode != "demo_bom"),
            preloaded_live_info=prefetched_live.get(r_idx),
            row_number=item.get("row_number"),
            raw_quantity=item.get("raw_quantity"),
            input_errors=list(item.get("input_errors") or []),
        )
        # 第二层过滤：若立创官方分类确认为无源/接插/蜂鸣器/机械件，自动过滤不进 IC 列表
        if not built.get("matched_in_db") and built.get("matched_category") == "Non-IC-Passive":
            filtered_designators.append(designator or mpn)
            continue
        if built.get("matched_live"):
            live_hits += 1
        detected.append(built)

    already_domestic_count = sum(1 for d in detected if d.get("is_already_domestic"))
    need_sub_count = len(detected) - already_domestic_count
    input_errors_summary = [
        {
            "row_number": d.get("row_number"),
            "designator": d.get("designator", ""),
            "mpn": d.get("mpn", ""),
            "errors": d.get("input_errors", []),
        }
        for d in detected
        if d.get("input_errors") and not d.get("is_already_domestic")
    ]
    dom_hint = f"、标出 {already_domestic_count} 颗已是国产芯片（自动跳过，不进入工况确认）" if already_domestic_count else ""
    live_hint = f"，其中 {live_hits} 颗库外型号已通过立创实时库自动识别" if live_hits else ""
    err_hint = f"；发现 {len(input_errors_summary)} 行解析异常（请修正数量/单位后再确认）" if input_errors_summary else ""
    return {
        "prescreen_mode": prescreen_mode,
        "total_rows_scanned": len(parsed_items),
        "filtered_passive_count": len(filtered_designators),
        "filtered_designators": filtered_designators[:50],
        "already_domestic_count": already_domestic_count,
        "live_matched_count": live_hits,
        "input_errors_count": len(input_errors_summary),
        "input_errors_summary": input_errors_summary,
        "detected_items": detected,
        "message": (
            f"已扫描 {len(parsed_items)} 行 BOM，自动过滤 {len(filtered_designators)} 颗无源/接插件{dom_hint}，"
            f"识别 {need_sub_count} 颗待替代 IC{live_hint}{err_hint}。"
        ),
    }


def validate_magic_header(content: bytes, ext: str) -> None:
    if not content:
        raise ValueError("上传文件为空")
    ext_l = ext.lower()
    if ext_l == ".pdf":
        if not content.startswith(b"%PDF-"):
            raise ValueError("PDF 文件头校验失败，请上传合法 PDF 文件")
    elif ext_l == ".png":
        if not content.startswith(b"\x89PNG\r\n\x1a\n"):
            raise ValueError("PNG 文件头校验失败，请上传合法 PNG 图片")
    elif ext_l in (".jpg", ".jpeg"):
        if not content.startswith(b"\xff\xd8\xff"):
            raise ValueError("JPEG 文件头校验失败，请上传合法 JPG/JPEG 图片")
    elif ext_l == ".webp":
        if not (len(content) >= 12 and content[:4] == b"RIFF" and content[8:12] == b"WEBP"):
            raise ValueError("WEBP 文件头校验失败，请上传合法 WEBP 图片")
    elif ext_l == ".xlsx":
        if not content.startswith(b"PK\x03\x04"):
            raise ValueError("XLSX 文件头校验失败，请上传合法 Excel 文件")
    elif ext_l == ".csv":
        if b"\x00" in content[:4096]:
            raise ValueError("CSV 文件包含二进制空字节，请上传 UTF-8/GBK 文本 CSV")
    else:
        raise ValueError(f"不支持的文件扩展名: {ext}")


def _pdf_page_to_png(pdf_bytes: bytes, page_1based: int = 1) -> tuple[bytes, int, int]:
    doc = fitz.open(stream=pdf_bytes, filetype="pdf")
    try:
        total = doc.page_count
        if total < 1:
            raise ValueError("PDF 文件无有效页面")
        if page_1based < 1 or page_1based > total:
            raise ValueError(f"PDF 页码 {page_1based} 越界（共 {total} 页）")
        page = doc.load_page(page_1based - 1)
        rect = page.rect
        max_dim = max(rect.width, rect.height, 1.0)
        zoom = min(2.0, settings.MAX_RENDER_PIXELS / max_dim)
        pix = page.get_pixmap(matrix=fitz.Matrix(zoom, zoom), alpha=False)
        return pix.tobytes("png"), page_1based, total
    finally:
        doc.close()


def _coerce_optional_float(val: Any) -> float | None:
    if val is None or val == "" or isinstance(val, bool):
        return None
    try:
        f = float(val)
        return f if math.isfinite(f) else None
    except (TypeError, ValueError):
        return None


def _coerce_positive_int(val: Any, default: int = 1) -> int:
    if val is None or isinstance(val, bool):
        return default
    if isinstance(val, int):
        return val if 1 <= val <= 1_000_000 else default
    s = str(val).strip()
    if re.match(r"^\+?\d+(?:\.0+)?$", s):
        iv = int(s.split(".", 1)[0])
        if 1 <= iv <= 1_000_000:
            return iv
    return default


def prescreen_schematic_bytes(
    db: Session,
    content: bytes,
    filename: str,
    ext: str,
    page: int = 1,
) -> dict[str, Any]:
    """AI 原理图视觉粗筛：仅提取 IC 与周边工况并标注置信度，绝不输出红绿灯或替代结论"""
    validate_magic_header(content, ext)

    pdf_page_scanned: int | None = None
    pdf_total_pages: int | None = None
    if ext.lower() == ".pdf":
        img_bytes, pdf_page_scanned, pdf_total_pages = _pdf_page_to_png(content, page_1based=page)
        mime = "image/png"
    else:
        img_bytes = content
        mime = {
            ".png": "image/png",
            ".jpg": "image/jpeg",
            ".jpeg": "image/jpeg",
            ".webp": "image/webp",
        }.get(ext.lower(), "image/png")

    if not settings.maas_enabled:
        extra_page = (
            f"（PDF 共 {pdf_total_pages} 页，当前指定第 {pdf_page_scanned} 页）"
            if pdf_total_pages is not None
            else ""
        )
        return {
            "prescreen_mode": "offline_fallback",
            "filename": filename,
            "pdf_page_scanned": pdf_page_scanned,
            "pdf_total_pages": pdf_total_pages,
            "detected_items": [],
            "message": f"未配置 MaaS 视觉模型凭据{extra_page}，请切换单颗精准选型、上传 BOM 或使用演示预筛样例",
        }

    b64 = base64.b64encode(img_bytes).decode("ascii")
    prompt = (
        "你是硬件原理图信息提取助手。请仅从图中识别核心 IC（忽略纯无源电阻/电容/接插件），"
        "以及可辨识的周边工况参数（Vin/Vout/Iload/Rtop/Rbot/Inductor/EN/Cout/MCU_IO_V）。"
        "严格要求：1) 仅输出合法 JSON；2) 为每个识别出的字段标注 confidence（high/medium/low）；"
        "3) 禁止输出任何国产替代推荐或红绿灯判定；4) 看不清的字段填 null，严禁编造。\n"
        '返回 JSON 格式：{"items":[{"designator":"U1","mpn":"...","package":"...","quantity":1,'
        '"subcircuit":{"design_vin_max":{"value":12.0,"confidence":"high"},'
        '"vout_target":{"value":3.3,"confidence":"high"},'
        '"iload_a":{"value":null,"confidence":"low"},'
        '"rtop_kohm":{"value":30.9,"confidence":"medium"},'
        '"rbot_kohm":{"value":10.0,"confidence":"medium"},'
        '"inductor_uh":{"value":4.7,"confidence":"medium"},'
        '"en_net":{"value":"GPIO","confidence":"medium"},'
        '"cout_type":{"value":"MLCC","confidence":"low"},'
        '"mcu_io_v":{"value":3.3,"confidence":"medium"},'
        '"tamb_c":{"value":null,"confidence":"low"}}}]}'
    )

    try:
        resp = httpx.post(
            f"{settings.MAAS_BASE_URL}/chat/completions",
            headers={"Authorization": f"Bearer {settings.MAAS_API_KEY}", "Content-Type": "application/json"},
            json={
                "model": settings.MAAS_VISION_MODEL,
                "messages": [
                    {
                        "role": "user",
                        "content": [
                            {"type": "text", "text": prompt},
                            {"type": "image_url", "image_url": {"url": f"data:{mime};base64,{b64}"}},
                        ],
                    }
                ],
                "temperature": 0.1,
                "max_tokens": 1200,
            },
            timeout=30.0,
        )
        resp.raise_for_status()
        raw_text = resp.json()["choices"][0]["message"]["content"].strip()
        m = re.search(r"\{.*\}", raw_text, re.DOTALL)
        parsed = json.loads(m.group(0) if m else raw_text)
    except Exception as exc:
        return {
            "prescreen_mode": "maas_error_fallback",
            "filename": filename,
            "pdf_page_scanned": pdf_page_scanned,
            "pdf_total_pages": pdf_total_pages,
            "detected_items": [],
            "message": f"MaaS 视觉模型调用失败（{type(exc).__name__}），请改用单颗精准选型或上传 BOM 文件。",
        }

    detected: list[dict[str, Any]] = []
    skipped_items = 0
    raw_items = parsed.get("items") if isinstance(parsed, dict) else []
    if not isinstance(raw_items, list):
        raw_items = []
    for raw_item in raw_items:
        if not isinstance(raw_item, dict):
            skipped_items += 1
            continue
        mpn = str(raw_item.get("mpn") or "").strip()
        if not mpn:
            skipped_items += 1
            continue
        sub_obj = raw_item.get("subcircuit")
        if not isinstance(sub_obj, dict):
            sub_obj = {}
        raw_sub: dict[str, Any] = {}
        confs: dict[str, str] = {}
        for k in ("design_vin_max", "vout_target", "iload_a", "tamb_c", "rtop_kohm", "rbot_kohm", "inductor_uh", "mcu_io_v"):
            entry = sub_obj.get(k)
            if isinstance(entry, dict):
                raw_sub[k] = _coerce_optional_float(entry.get("value"))
                c = str(entry.get("confidence") or "low").lower()
                confs[k] = c if c in ("high", "medium", "low") else "low"
            else:
                raw_sub[k] = _coerce_optional_float(entry)
        for k in ("cout_type", "en_net"):
            entry = sub_obj.get(k)
            if isinstance(entry, dict):
                v = entry.get("value")
                raw_sub[k] = str(v).strip() if v is not None and str(v).strip() else None
                c = str(entry.get("confidence") or "low").lower()
                confs[k] = c if c in ("high", "medium", "low") else "low"
            elif entry is not None and str(entry).strip():
                raw_sub[k] = str(entry).strip()

        detected.append(
            _build_prefilled_item(
                db=db,
                designator=str(raw_item.get("designator") or f"U{len(detected) + 1}"),
                mpn=mpn,
                package=str(raw_item.get("package") or ""),
                quantity=_coerce_positive_int(raw_item.get("quantity"), default=1),
                raw_subcircuit=raw_sub,
                source_tag="ai_vision",
                field_confidences=confs,
            )
        )

    page_hint = (
        f"（已扫描 PDF 第 {pdf_page_scanned}/{pdf_total_pages} 页，如需识别其他页请指定页码或上传局部截图）"
        if pdf_total_pages and pdf_total_pages > 1
        else ""
    )
    skip_hint = f"（已自动忽略 {skipped_items} 条格式异常的模型输出）" if skipped_items else ""
    return {
        "prescreen_mode": "maas_vision",
        "filename": filename,
        "pdf_page_scanned": pdf_page_scanned,
        "pdf_total_pages": pdf_total_pages,
        "detected_items": detected,
        "message": f"AI 视觉粗筛识别到 {len(detected)} 颗 IC{page_hint}{skip_hint}，请工程师逐项核对工况参数后再提交 CA-ZDSA 确定性预审。",
    }
