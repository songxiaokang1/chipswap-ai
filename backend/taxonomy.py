"""
芯片规范分类体系、自动归类与引脚角色全链路统一规范化模块。
供 seed_data、pdf_pipeline、workflow_engine、compatibility_engine、main 全链路共用。
"""
from __future__ import annotations

from typing import Any, Iterable

# 标准分类目录（保持既有大类键向后兼容，拆分所有跨协议/跨拓扑混放品类）
CATEGORY_CATALOG: list[dict[str, str]] = [
    {"key": "DC-DC-Adj", "label": "降压 DC-DC (可调 Buck)", "group": "电源管理"},
    {"key": "DC-DC-Fixed", "label": "降压 DC-DC (固定 Buck)", "group": "电源管理"},
    {"key": "DC-DC-SOT23", "label": "降压 DC-DC (SOT-23 Buck)", "group": "电源管理"},
    {"key": "DC-DC-Boost", "label": "升压 DC-DC (Boost)", "group": "电源管理"},
    {"key": "LDO", "label": "线性稳压器 (LDO)", "group": "电源管理"},
    {"key": "Battery-Charger", "label": "锂电充电管理 IC", "group": "电源管理"},
    {"key": "OpAmp", "label": "运算放大器 (OpAmp)", "group": "信号链"},
    {"key": "Timer", "label": "定时器 (555 等)", "group": "信号链"},
    {"key": "Interface", "label": "RS-485 接口收发器", "group": "接口通信"},
    {"key": "CAN", "label": "CAN 总线收发器", "group": "接口通信"},
    {"key": "USB-UART", "label": "USB 转串口桥接", "group": "接口通信"},
    {"key": "EEPROM-I2C", "label": "I2C EEPROM 存储器", "group": "存储与逻辑"},
    {"key": "MCU", "label": "微控制器 (MCU)", "group": "主控计算"},
    {"key": "MOSFET", "label": "功率 MOSFET", "group": "功率器件"},
    {"key": "General-IC", "label": "通用控制 IC", "group": "其他"},
]

CATEGORY_LABEL_MAP: dict[str, str] = {c["key"]: c["label"] for c in CATEGORY_CATALOG}
VALID_CATEGORY_KEYS: set[str] = set(CATEGORY_LABEL_MAP.keys())

_CATEGORY_ALIASES: dict[str, str] = {
    "rs485": "Interface",
    "rs-485": "Interface",
    "interface": "Interface",
    "transceiver": "Interface",
    "can": "CAN",
    "can-transceiver": "CAN",
    "eeprom": "EEPROM-I2C",
    "eeprom-i2c": "EEPROM-I2C",
    "i2c-eeprom": "EEPROM-I2C",
    "ldo": "LDO",
    "charger": "Battery-Charger",
    "battery-charger": "Battery-Charger",
    "boost": "DC-DC-Boost",
    "dc-dc-boost": "DC-DC-Boost",
    "buck": "DC-DC-Adj",
    "dc-dc-adj": "DC-DC-Adj",
    "dc-dc-fixed": "DC-DC-Fixed",
    "dc-dc-sot23": "DC-DC-SOT23",
    "opamp": "OpAmp",
    "op-amp": "OpAmp",
    "timer": "Timer",
    "mcu": "MCU",
    "usb-uart": "USB-UART",
    "mosfet": "MOSFET",
    "general-ic": "General-IC",
}

# 全链路统一引脚规范角色字典
PIN_ROLE_ALIASES: dict[str, str] = {
    # RS-485 总线与控制
    "A": "BUS_A",
    "BUS_A": "BUS_A",
    "RS485_A": "BUS_A",
    "D+": "BUS_A",
    "B": "BUS_B",
    "BUS_B": "BUS_B",
    "RS485_B": "BUS_B",
    "D-": "BUS_B",
    "RE": "RE",
    "RE#": "RE",
    "RE_N": "RE",
    "/RE": "RE",
    "~RE": "RE",
    "DE": "DE",
    "RO": "RO",
    "DI": "DI",
    # CAN 总线
    "CANH": "CANH",
    "CAN_H": "CANH",
    "CANL": "CANL",
    "CAN_L": "CANL",
    # USB 差分
    "USBDP": "USB_DP",
    "USB_DP": "USB_DP",
    "UD+": "USB_DP",
    "DP": "USB_DP",
    "USBDM": "USB_DM",
    "USB_DM": "USB_DM",
    "UD-": "USB_DM",
    "DM": "USB_DM",
    # 电源与地
    "VCC": "VCC",
    "VDD": "VCC",
    "VS": "VCC",
    "V+": "VCC",
    "AVCC": "VCC",
    "AVDD": "VCC",
    "VDD_1": "VCC",
    "GND": "GND",
    "VSS": "GND",
    "V-": "GND",
    "AGND": "GND",
    "PGND": "GND",
    "VSS_1": "GND",
    "GND/ADJ": "GND",
    "ADJ/GND": "GND",
    "VIN": "VIN",
    "IN": "VIN",
    "VOUT": "VOUT",
    "OUT_REG": "VOUT",
    # 开关电源控制脚
    "BST": "BOOT",
    "BS": "BOOT",
    "BOOT": "BOOT",
    "LX": "SW",
    "PH": "SW",
    "SW": "SW",
    "VSENSE": "FB",
    "FB": "FB",
    "ENA": "EN",
    "CE": "EN",
    "ON/OFF": "EN",
    "SHDN": "EN",
    "STB": "EN",
    "EN": "EN",
    "RT/CLK": "RT_CLK",
    "RT_CLK": "RT_CLK",
    "COMP": "COMP",
    "SS": "SS",
    "NC": "NC",
    "N/C": "NC",
    # 运放双通道引脚统一
    "OUT1": "OUT1",
    "OUTA": "OUT1",
    "OUT A": "OUT1",
    "OUT2": "OUT2",
    "OUTB": "OUT2",
    "OUT B": "OUT2",
    "IN1N": "IN1N",
    "IN1-": "IN1N",
    "-INA": "IN1N",
    "-IN A": "IN1N",
    "IN1P": "IN1P",
    "IN1+": "IN1P",
    "+INA": "IN1P",
    "+IN A": "IN1P",
    "IN2N": "IN2N",
    "IN2-": "IN2N",
    "-INB": "IN2N",
    "-IN B": "IN2N",
    "IN2P": "IN2P",
    "IN2+": "IN2P",
    "+INB": "IN2P",
    "+IN B": "IN2P",
    "IN+": "INP",
    "INP": "INP",
    "IN-": "INN",
    "INN": "INN",
    # I2C
    "SDA": "SDA",
    "SCL": "SCL",
    "WP": "WP",
}


def get_category_label(category: str | None) -> str:
    if not category:
        return "待识别"
    return CATEGORY_LABEL_MAP.get(category.strip(), category.strip())


def normalize_pin_role(role: str | None, pin_name: str | None = None) -> str:
    """将不同厂商/PDF 提取出的引脚角色统一到标准规范角色名"""
    raw_role = str(role or "").strip().upper()
    raw_name = str(pin_name or "").strip().upper()

    # 优先处理明确物理引脚名（防止 EEPROM 的 SDA/SCL 或 CAN 的 CANH/CANL 被误标为 A/B）
    if raw_name in ("CANH", "CAN_H"):
        return "CANH"
    if raw_name in ("CANL", "CAN_L"):
        return "CANL"
    if raw_name == "SDA":
        return "SDA"
    if raw_name == "SCL":
        return "SCL"
    if raw_name == "WP":
        return "WP"
    if raw_name in ("A0", "A1", "A2"):
        return raw_name
    if raw_name in ("USBDP", "UD+"):
        return "USB_DP"
    if raw_name in ("USBDM", "UD-"):
        return "USB_DM"

    # 若 pin_name 本身带有明确通道号（如 OUT A / -IN A / +IN B），优先保留通道语义
    if raw_name in PIN_ROLE_ALIASES and raw_role in ("OUT", "IN+", "IN-", "INP", "INN", ""):
        return PIN_ROLE_ALIASES[raw_name]

    if raw_role in PIN_ROLE_ALIASES:
        return PIN_ROLE_ALIASES[raw_role]
    if raw_name in PIN_ROLE_ALIASES:
        return PIN_ROLE_ALIASES[raw_name]
    return raw_role or raw_name or "UNKNOWN"


def normalize_component_category(
    mpn: str,
    category_hint: str | None = None,
    description: str | None = None,
    pinouts: Iterable[Any] | None = None,
) -> str:
    """根据型号、描述与引脚集合自动规范化分类，彻底杜绝跨协议/跨拓扑混放"""
    mpn_u = (mpn or "").strip().upper()
    desc_u = (description or "").strip().upper()
    raw_cat = (category_hint or "").strip()
    mapped_cat = _CATEGORY_ALIASES.get(raw_cat.lower(), raw_cat)

    pin_names: set[str] = set()
    pin_roles: set[str] = set()
    for p in pinouts or []:
        if isinstance(p, dict):
            pn = str(p.get("pin_name") or "").strip().upper()
            pr = str(p.get("canonical_role") or "").strip().upper()
        else:
            pn = str(getattr(p, "pin_name", "") or "").strip().upper()
            pr = str(getattr(p, "canonical_role", "") or "").strip().upper()
        if pn:
            pin_names.add(pn)
        if pr:
            pin_roles.add(pr)

    # 1. CAN 收发器
    if (
        "CANH" in pin_names
        or "CANL" in pin_names
        or "CAN" in desc_u and "TRANSCEIVER" in desc_u
        or "CAN收发" in desc_u
        or any(k in mpn_u for k in ("SIT1040", "TJA1040", "TJA1050", "TJA1051", "MCP2551", "SN65HVD23"))
    ):
        return "CAN"

    # 2. I2C EEPROM
    if (
        ({"SDA", "SCL"} <= pin_names and ("WP" in pin_names or "A0" in pin_names))
        or "EEPROM" in desc_u
        or mpn_u.startswith("AT24C")
        or mpn_u.startswith("24C")
    ):
        return "EEPROM-I2C"

    # 3. 锂电池充电管理 IC
    if (
        "4056" in mpn_u
        or "4054" in mpn_u
        or "CHARGER" in desc_u
        or "充电" in desc_u
        or ({"BAT", "PROG"} <= pin_names)
        or "CHRG" in pin_names
    ):
        return "Battery-Charger"

    # 4. 555 定时器
    if (
        "555" in mpn_u
        or "TIMER" in desc_u
        or "定时器" in desc_u
        or ({"TRIG", "THRES"} <= pin_names)
    ):
        return "Timer"

    # 5. Boost 升压 DC-DC
    if (
        "MT3608" in mpn_u
        or "SX1308" in mpn_u
        or "XL6009" in mpn_u
        or ("BOOST" in desc_u and "BUCK" not in desc_u)
        or ("升压" in desc_u and "降压" not in desc_u)
    ):
        return "DC-DC-Boost"

    # 6. RS-485 收发器
    if "485" in mpn_u or "485" in desc_u or ({"RO", "DI", "DE"} <= pin_roles):
        return "Interface"

    if mapped_cat in VALID_CATEGORY_KEYS:
        return mapped_cat
    return mapped_cat or "General-IC"


def normalize_existing_components(db) -> dict[str, int]:
    """
    幂等数据库清洗迁移：
    - 修正历史库中错放的 Component.category（如 TP4056/MT3608/NE555DR/SIT1040T/3/AT24C02N）
    - 统一历史库中所有 ComponentPinout.canonical_role（如 A/B -> BUS_A/BUS_B, RT/CLK -> RT_CLK）
    """
    from backend.database import Component

    updated_categories = 0
    updated_pins = 0
    comps = db.query(Component).all()
    for comp in comps:
        new_cat = normalize_component_category(
            mpn=comp.mpn,
            category_hint=comp.category,
            description=comp.description,
            pinouts=comp.pinouts,
        )
        if new_cat != comp.category:
            comp.category = new_cat
            updated_categories += 1

        for pin in comp.pinouts:
            norm_role = normalize_pin_role(pin.canonical_role, pin.pin_name)
            if norm_role != pin.canonical_role:
                pin.canonical_role = norm_role
                updated_pins += 1

    if updated_categories or updated_pins:
        db.commit()
    return {"updated_categories": updated_categories, "updated_pins": updated_pins}
