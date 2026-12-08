from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor, as_completed
import json
import re
import threading
import time
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

import httpx

from backend.config import DATA_DIR, DATASHEET_DIR, settings

JLCSEARCH_URL = "https://jlcsearch.tscircuit.com/api/search"
LCSC_DETAIL_URL = "https://wmsc.lcsc.com/ftps/wm/product/detail"
USD_TO_CNY = 7.25

_BROWSER_HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36"
    ),
    "Accept": "application/json, text/plain, */*",
    "Referer": "https://www.lcsc.com/",
}

_CACHE_FILE = DATA_DIR / "live_catalog_cache.json"
_CACHE_LOCK = threading.Lock()
_CACHE_TTL_SEC = 7 * 24 * 3600  # 7 天本地磁盘缓存
_MEM_CACHE: dict[str, dict[str, Any]] = {}
_CACHE_LOADED = False

# 主流国产芯片原厂关键字（英文/中文/常见前缀）
DOMESTIC_BRAND_KEYWORDS: tuple[str, ...] = (
    "sgmicro",
    "sg micro",
    "圣邦微",
    "3peak",
    "思瑞浦",
    "silergy",
    "矽力杰",
    "runic",
    "润石",
    "belling",
    "贝岭",
    "gigadevice",
    "兆易",
    "wch",
    "winchiphead",
    "沁恒",
    "xlsemi",
    "芯龙",
    "silicon content",
    "sct",
    "芯洲",
    "toll",
    "tmi",
    "拓尔微",
    "rychip",
    "蕊源",
    "chipown",
    "芯朋",
    "novosense",
    "纳芯微",
    "chipanalog",
    "川土微",
    "nations",
    "国民技术",
    "artery",
    "雅特力",
    "mindmotion",
    "灵动",
    "geehy",
    "极海",
    "hdsc",
    "xhsc",
    "小华",
    "华大",
    "espressif",
    "乐鑫",
    "microne",
    "微盟",
    "umw",
    "友台",
    "hgsemi",
    "华冠",
    "eta",
    "钰泰",
    "prisemi",
    "芯导",
    "slkor",
    "萨科微",
    "jsmsemi",
    "杰盛微",
    "cj",
    "长晶",
    "jscj",
    "yangjie",
    "扬杰",
    "goodwork",
    "htsemi",
    "合泰",
    "holtek",
    "corebai",
    "芯佰微",
    "chipsea",
    "芯海",
    "sinowealth",
    "中颖",
    "puya",
    "普冉",
    "fh",
    "风华",
    "uni-royal",
    "厚声",
    "sunlord",
    "顺络",
    "lowpowersemi",
    "微源",
    "ti-china-none",
    "bps",
    "晶丰明源",
    "xysemi",
    "赛芯微",
    "hmsemi",
    "华美",
    "sit",
    "芯力特",
    "joulwatt",
    "杰华特",
    "southchip",
    "南芯",
    "awinic",
    "艾为",
    "allwinner",
    "全志",
    "rockchip",
    "瑞芯微",
    "stc",
    "stcmicro",
    "宏晶",
    "changjing",
    "silan",
    "士兰微",
    "relmon",
    "瑞盟",
    "ruiment",
    "gxsc",
    "银河芯",
    "corebai",
    "mix-design",
    "rysemi",
    "rz",
    "taixin",
    "hynitron",
    "fmd",
    "辉芒微",
    "sinomcu",
    "中微",
)

DOMESTIC_MPN_PREFIXES: tuple[str, ...] = (
    "SGM",
    "TP8",
    "TPT",
    "TP5",
    "TP2",
    "TP1",
    "SY8",
    "SY7",
    "SY6",
    "RS3",
    "RS8",
    "RS6",
    "BL1117",
    "BL8",
    "BL9",
    "GD32",
    "CH340",
    "CH341",
    "CH32",
    "XL15",
    "XL25",
    "XL40",
    "SCT2",
    "RY8",
    "RY9",
    "ME62",
    "ME61",
    "ETA",
    "JW5",
    "SC8",
    "NSI",
    "NCA",
    "CA-IS",
    "AT32",
    "APM32",
    "MM32",
    "HC32",
    "CW32",
    "N32",
    "ESP32",
    "STC89",
    "STC8",
    "STC12",
    "STC15",
    "STC32",
    "SIT485",
    "SIT3",
    "UMW",
    "HG",
    "CBM",
    "MS51",
    "MS52",
    "GX1115",
    "CS123",
    "AT8236",
    "RZ78",
    "TC1508",
    "SI230",
)

# 各品类国产候选检索首选品牌词（绝不为 General-IC 提供盲搜词）
CATEGORY_DOMESTIC_QUERIES: dict[str, list[str]] = {
    "LDO": ["SGM", "BL1117", "ME62", "XC6206", "UMW"],
    "DC-DC-Adj": ["SY8", "SCT2", "JW5", "XL40"],
    "DC-DC-SOT23": ["SY8", "RY8", "ETA", "JW5"],
    "DC-DC-Fixed": ["XL2596", "XL1509", "SY8", "SCT2"],
    "OpAmp": ["SGM", "RS", "TP2", "GS8"],
    "Interface": ["TPT485", "TP8485", "SIT485", "CA-IS", "NSI"],
    "MCU": ["GD32", "AT32", "APM32", "CH32", "MM32"],
    "USB-UART": ["CH340", "CH341", "CH343"],
    "MOSFET": ["CJ", "UMW", "Slkor", "YANGJIE", "AO3400"],
    "BJT": ["CJ", "UMW", "Slkor", "YANGJIE"],
    "ADC": ["MS5182", "CS1237", "SGM58031", "ADS1115"],
    "MotorDriver": ["AT8236", "RZ7899", "TC1508", "HG7881"],
}


def _load_cache() -> None:
    global _CACHE_LOADED, _MEM_CACHE
    if _CACHE_LOADED:
        return
    with _CACHE_LOCK:
        if _CACHE_LOADED:
            return
        if _CACHE_FILE.exists():
            try:
                data = json.loads(_CACHE_FILE.read_text(encoding="utf-8"))
                if isinstance(data, dict):
                    _MEM_CACHE = data
            except Exception:
                _MEM_CACHE = {}
        _CACHE_LOADED = True


def _save_cache() -> None:
    with _CACHE_LOCK:
        try:
            _CACHE_FILE.parent.mkdir(parents=True, exist_ok=True)
            _CACHE_FILE.write_text(json.dumps(_MEM_CACHE, ensure_ascii=False, indent=1), encoding="utf-8")
        except Exception:
            pass


def _cache_get(key: str) -> Any | None:
    _load_cache()
    with _CACHE_LOCK:
        entry = _MEM_CACHE.get(key)
        if not entry:
            return None
        if time.time() - float(entry.get("ts", 0)) > _CACHE_TTL_SEC:
            _MEM_CACHE.pop(key, None)
            return None
        return entry.get("data")


def _cache_set(key: str, data: Any) -> None:
    _load_cache()
    with _CACHE_LOCK:
        _MEM_CACHE[key] = {"ts": time.time(), "data": data}
        # 控制缓存体积上限，避免无限增长
        if len(_MEM_CACHE) > 600:
            oldest = sorted(_MEM_CACHE.items(), key=lambda kv: float(kv[1].get("ts", 0)))[:100]
            for k, _ in oldest:
                _MEM_CACHE.pop(k, None)
    _save_cache()


def is_domestic_brand_or_mpn(brand: str, mpn: str) -> bool:
    b = (brand or "").strip().lower()
    m = (mpn or "").strip().upper()
    if any(kw in b for kw in DOMESTIC_BRAND_KEYWORDS):
        return True
    if any(m.startswith(pref) for pref in DOMESTIC_MPN_PREFIXES):
        return True
    return False


def _normalize_lcsc_code(raw: str | int | None) -> str:
    if raw is None:
        return ""
    s = str(raw).strip().upper()
    if re.match(r"^\d{4,9}$", s):
        return f"C{s}"
    m = re.search(r"\b(C\d{4,9})\b", s)
    return m.group(1) if m else ""


_NON_IC_CATALOG_TOKENS: tuple[str, ...] = (
    "resistor",
    "capacitor",
    "inductor",
    "ferrite bead",
    "bead",
    "connector",
    "dc power connector",
    "pin header",
    "usb connector",
    "buzzer",
    "speaker",
    "crystal",
    "oscillator",
    "resonator",
    "switch",
    "tactile",
    "fuse",
    "led",
    "display",
    "oled",
    "lcd",
    "varistor",
    "thermistor",
    "potentiometer",
    "terminal block",
    "battery holder",
    "电阻",
    "电容",
    "电感",
    "磁珠",
    "接插件",
    "连接器",
    "电源插座",
    "蜂鸣器",
    "晶振",
    "按键",
    "开关",
    "保险丝",
    "显示屏",
)


def is_non_ic_passive_catalog(catalog_name: str, description: str = "", package: str = "", mpn: str = "") -> bool:
    """判断立创官方分类或器件特征是否属于无源/接插/声光/机械非芯片器件"""
    cat_l = (catalog_name or "").lower()
    pkg_u = (package or "").upper()
    mpn_u = (mpn or "").upper()
    if any(tok in cat_l for tok in _NON_IC_CATALOG_TOKENS):
        # 注意不要误伤 LED Driver / Display Driver IC
        if "driver" not in cat_l and "controller" not in cat_l and "ic" not in cat_l:
            return True
    if any(k in pkg_u for k in ("BUZ-", "DC-IN", "OLED", "HDR-", "CONN")):
        return True
    if re.match(r"^(?:BLM\d|FCC0\d|GRM\d|RC0\d|CL\d{2}[A-Z]|DC005)", mpn_u):
        return True
    return False


def infer_standard_category(catalog_name: str, description: str, package: str = "", mpn: str = "") -> str:
    if is_non_ic_passive_catalog(catalog_name, description, package, mpn):
        return "Non-IC-Passive"
    text = f"{catalog_name} {description} {mpn}".lower()
    pkg = (package or "").upper()
    if any(k in text for k in ("analog to digital", "adc", "ads111", "ads101", "hx711", "cs123", "ms5182", "gx1115", "模数转换")):
        return "ADC"
    if any(k in text for k in ("motor driver", "h-bridge", "brushed dc", "stepper", "tb6612", "drv88", "l298", "at8236", "rz78", "tc1508", "电机驱动")):
        return "MotorDriver"
    if any(k in text for k in ("bipolar transistor", "bjt", "transistor", "s8550", "s8050", "ss8050", "ss8550", "mmbt390", "2n2222", "2n390", "三极管")):
        if "mosfet" not in text:
            return "BJT"
    if any(k in text for k in ("mosfet", "n-channel", "p-channel", "ao340", "si230", "场效应")):
        return "MOSFET"
    if any(k in text for k in ("ldo", "low drop out", "linear", "1117", "6206", "6211", "7805", "78m")):
        return "LDO"
    if any(k in text for k in ("dc-dc", "buck", "step-down", "switching regulator", "switching controller", "降压")):
        if "SOT-23" in pkg or "TSOT-23" in pkg:
            return "DC-DC-SOT23"
        if "fixed" in text or "2596" in text or "1509" in text:
            return "DC-DC-Fixed"
        return "DC-DC-Adj"
    if any(k in text for k in ("operational amplifier", "op amp", "opamp", "运放", "lm358", "lm324", "tl07", "opa2", "opa1", "mcp60")):
        return "OpAmp"
    if any(k in text for k in ("rs-485", "rs485", "rs-232", "rs232", "can transceiver", "transceiver", "isolator", "485", "收发器")):
        return "Interface"
    if any(k in text for k in ("usb to uart", "usb-uart", "usb bridge", "cp210", "ft232", "ch340", "ch341", "pl2303")):
        return "USB-UART"
    if any(k in text for k in ("microcontroller", "mcu", "arm cortex", "stm32", "gd32", "stc89", "stc8", "atmega", "esp32", "pic16", "msp430", "单片机")):
        return "MCU"
    return "General-IC"


def _parse_first_float(text: str, unit_kind: str) -> float | None:
    if not text:
        return None
    s = str(text)
    if unit_kind == "voltage":
        m = re.search(r"(\d+(?:\.\d+)?)\s*(mV|V)\b", s, re.IGNORECASE)
        if not m:
            return None
        val = float(m.group(1))
        return round(val / 1000.0, 4) if m.group(2).lower() == "mv" else val
    if unit_kind == "current":
        m = re.search(r"(\d+(?:\.\d+)?)\s*(uA|µA|mA|A)\b", s, re.IGNORECASE)
        if not m:
            return None
        val = float(m.group(1))
        u = m.group(2).lower()
        if u == "ma":
            return round(val / 1000.0, 4)
        if u in ("ua", "µa"):
            return round(val / 1_000_000.0, 6)
        return val
    if unit_kind == "freq_khz":
        m = re.search(r"(\d+(?:\.\d+)?)\s*(MHz|kHz)\b", s, re.IGNORECASE)
        if not m:
            return None
        val = float(m.group(1))
        return round(val * 1000.0, 2) if m.group(2).lower() == "mhz" else val
    return None


def _extract_structured_params(param_list: list[dict[str, Any]], description: str) -> dict[str, Any]:
    """仅从官方参数表与描述中提取真实存在的数值，绝不编造"""
    params: dict[str, Any] = {}
    raw_kv: dict[str, str] = {}
    for p in param_list or []:
        k = str(p.get("paramNameEn") or p.get("paramName") or "").strip()
        v = str(p.get("paramValueEn") or p.get("paramValue") or "").strip()
        if k and v:
            raw_kv[k] = v

    for k, v in raw_kv.items():
        kl = k.lower()
        if "output voltage" in kl and "vout" not in params:
            # 可能是 "3.3V" 或 "1.2V~37V"
            if "~" not in v and "-" not in v:
                fv = _parse_first_float(v, "voltage")
                if fv is not None:
                    params["vout"] = fv
            else:
                params["vout_range"] = v
        elif any(x in kl for x in ("max input", "input voltage", "operating voltage", "supply voltage")) and "vin_max" not in params:
            # 若是区间 "4.5V~36V"，取最大值
            all_v = re.findall(r"(\d+(?:\.\d+)?)\s*V", v, re.IGNORECASE)
            if all_v:
                vals = [float(x) for x in all_v]
                params["vin_max"] = max(vals)
                if len(vals) >= 2:
                    params["vin_min"] = min(vals)
        elif any(x in kl for x in ("output current", "drain current")) and "iout_max" not in params:
            fi = _parse_first_float(v, "current")
            if fi is not None:
                params["iout_max"] = fi
        elif "dropout" in kl and "dropout_v" not in params:
            fd = _parse_first_float(v, "voltage")
            if fd is not None:
                params["dropout_v"] = fd
        elif "frequency" in kl and "fsw" not in params:
            ff = _parse_first_float(v, "freq_khz")
            if ff is not None:
                params["fsw"] = ff
        elif "temperature" in kl:
            temps = re.findall(r"([+-]?\d+(?:\.\d+)?)\s*℃", v)
            if len(temps) >= 2:
                params["temp_min"] = float(temps[0])
                params["temp_max"] = float(temps[-1])

    # 如果官方参数表为空，从 jlcsearch description 保守补提
    if not params and description:
        temps = re.findall(r"([+-]?\d+(?:\.\d+)?)\s*℃", description)
        if len(temps) >= 2:
            params["temp_min"] = float(temps[0])
            params["temp_max"] = float(temps[-1])
        fi = _parse_first_float(description, "current")
        if fi is not None:
            params["iout_max"] = fi

    return {"parsed": params, "raw": raw_kv}


def jlcsearch_query(query: str, package: str = "", limit: int = 12) -> list[dict[str, Any]]:
    if not settings.LIVE_CATALOG_ENABLED or not (query or "").strip():
        return []
    q = query.strip()
    pkg = (package or "").strip()
    cache_key = f"jlc:{q.lower()}|{pkg.lower()}|{limit}"
    cached = _cache_get(cache_key)
    if cached is not None:
        return cached

    params: dict[str, Any] = {"q": q, "limit": limit}
    if pkg:
        params["package"] = pkg
    try:
        r = httpx.get(JLCSEARCH_URL, params=params, headers=_BROWSER_HEADERS, timeout=settings.LIVE_CATALOG_TIMEOUT_SEC)
        if r.status_code != 200:
            return []
        comps = r.json().get("components", [])
        if not isinstance(comps, list):
            comps = []
        _cache_set(cache_key, comps)
        return comps
    except Exception:
        return []


def fetch_lcsc_detail(lcsc_code: str) -> dict[str, Any] | None:
    code = _normalize_lcsc_code(lcsc_code)
    if not settings.LIVE_CATALOG_ENABLED or not code:
        return None
    cache_key = f"detail:{code}"
    cached = _cache_get(cache_key)
    if cached is not None:
        return cached

    try:
        r = httpx.get(
            LCSC_DETAIL_URL,
            params={"productCode": code},
            headers=_BROWSER_HEADERS,
            timeout=settings.LIVE_CATALOG_TIMEOUT_SEC,
        )
        if r.status_code != 200:
            return None
        payload = r.json()
        res = payload.get("result")
        if not isinstance(res, dict) or not res.get("productModel"):
            return None

        price_usd = None
        price_list = res.get("productPriceList") or []
        if isinstance(price_list, list) and price_list:
            try:
                price_usd = float(price_list[0].get("usdPrice"))
            except (TypeError, ValueError):
                price_usd = None

        brand = str(res.get("brandNameEn") or "").strip()
        mpn = str(res.get("productModel") or "").strip()
        pkg = str(res.get("encapStandard") or "").strip()
        cat_name = f"{res.get('parentCatalogName') or ''} / {res.get('catalogName') or ''}".strip(" /")
        desc = str(res.get("productIntroEn") or res.get("productDescEn") or "").strip()
        param_info = _extract_structured_params(res.get("paramVOList") or [], desc)
        std_cat = infer_standard_category(cat_name, desc, package=pkg, mpn=mpn)

        norm = {
            "lcsc_code": code,
            "mpn": mpn,
            "manufacturer": brand or "Unknown",
            "origin_type": "domestic" if is_domestic_brand_or_mpn(brand, mpn) else "imported",
            "category": std_cat,
            "catalog_name": cat_name,
            "package": pkg,
            "stock": int(res.get("stockNumber") or 0),
            "unit_price_usd": price_usd,
            "unit_price_cny": round(price_usd * USD_TO_CNY, 3) if price_usd is not None else None,
            "pdf_url": str(res.get("pdfUrl") or "").strip(),
            "lcsc_url": f"https://www.lcsc.com/product-detail/{code}.html",
            "description": desc,
            "params": param_info["parsed"],
            "raw_params": param_info["raw"],
        }
        _cache_set(cache_key, norm)
        return norm
    except Exception:
        return None


def _pick_best_jlc_hit(hits: list[dict[str, Any]], mpn: str, package: str = "") -> dict[str, Any] | None:
    if not hits:
        return None
    target_m = (mpn or "").strip().upper()
    target_p = (package or "").strip().upper()

    def _score(h: dict[str, Any]) -> tuple[int, int, int]:
        hm = str(h.get("mfr") or "").strip().upper()
        hp = str(h.get("package") or "").strip().upper()
        exact_m = 3 if hm == target_m else (2 if hm.startswith(target_m) or target_m.startswith(hm) else 0)
        pkg_m = 2 if (target_p and hp == target_p) else (1 if (target_p and (target_p in hp or hp in target_p)) else 0)
        stock = int(h.get("stock") or 0)
        return (exact_m, pkg_m, stock)

    return max(hits, key=_score)


def lookup_live_component(mpn: str, lcsc_code: str = "", package: str = "") -> dict[str, Any] | None:
    """按 LCSC 编号或 MPN 实时查原厂真实元器件信息（带本地缓存与离线安全降级）"""
    if not settings.LIVE_CATALOG_ENABLED:
        return None

    code = _normalize_lcsc_code(lcsc_code) or _normalize_lcsc_code(mpn)
    if code:
        detail = fetch_lcsc_detail(code)
        if detail:
            return detail

    q = (mpn or "").strip()
    if not q or any(ch in q for ch in ("%", "*", "?")):
        return None
    if "_" in q and not re.match(r"^[A-Z0-9]+_[A-Z0-9]+$", q, re.IGNORECASE):
        # 拒绝类似 SQL 通配符探测串（如 AMS1117_3.3）触发在线模糊匹配
        return None

    hits = jlcsearch_query(q, package=package, limit=8)
    if not hits and package:
        hits = jlcsearch_query(q, package="", limit=8)
    if not hits:
        # 去掉末尾卷带后缀如 /NOPB, -TR, -REEL 再试一次
        base_mpn = re.sub(r"(?:/NOPB|/TR|-TR|-REEL|T&R|RL7)$", "", q, flags=re.IGNORECASE).strip()
        if base_mpn and base_mpn != q:
            hits = jlcsearch_query(base_mpn, package="", limit=8)

    best = _pick_best_jlc_hit(hits, q, package=package)
    if not best:
        return None

    hit_code = _normalize_lcsc_code(best.get("lcsc"))
    detail = fetch_lcsc_detail(hit_code) if hit_code else None
    if detail:
        return detail

    # detail 接口偶尔不可用时，用 jlcsearch 基础字段优雅兜底
    desc = str(best.get("description") or "")
    pkg = str(best.get("package") or package or "")
    hit_mpn = str(best.get("mfr") or q)
    price_usd = best.get("price")
    try:
        price_f = float(price_usd) if price_usd is not None else None
    except (TypeError, ValueError):
        price_f = None
    return {
        "lcsc_code": hit_code,
        "mpn": hit_mpn,
        "manufacturer": "LCSC Catalog",
        "origin_type": "domestic" if is_domestic_brand_or_mpn("", hit_mpn) else "imported",
        "category": infer_standard_category("", desc, package=pkg, mpn=hit_mpn),
        "catalog_name": "",
        "package": pkg,
        "stock": int(best.get("stock") or 0),
        "unit_price_usd": price_f,
        "unit_price_cny": round(price_f * USD_TO_CNY, 3) if price_f is not None else None,
        "pdf_url": "",
        "lcsc_url": f"https://www.lcsc.com/product-detail/{hit_code}.html" if hit_code else "",
        "description": desc,
        "params": _extract_structured_params([], desc)["parsed"],
        "raw_params": {},
    }


def _short_package_token(package: str) -> str:
    pkg = (package or "").strip().upper()
    if not pkg:
        return ""
    # 如 "SOT-223-3_L6.5-W3.4-P2.30-LS7.0-BR" -> "SOT-223", "SOIC-8_3.9x4.9mm" -> "SOIC-8"
    pkg = re.split(r"[\s,_]+", pkg)[0]
    m = re.match(r"^(SOT-223|SOT-23-\d|SOT-23|SOIC-\d+|SOP-\d+|SSOP-\d+|TSSOP-\d+|MSOP-\d+|LQFP-\d+|QFN-\d+|TO-263|TO-252)", pkg)
    return m.group(1) if m else pkg


def _propose_domestic_mpns_with_maas(orig_info: dict[str, Any]) -> tuple[list[str], bool]:
    """
    使用华为云 MaaS 文本模型仅做“国产替代型号提名”（绝不采纳模型编造的参数，所有提名必须经立创实时库查证真实存在与价格）。
    内置 7 天磁盘缓存，同一型号全生命周期仅调用 1 次 MaaS API。
    返回值: (提名的 MPN 列表, 本次是否实际消耗了一次 MaaS API 调用)
    """
    if not settings.maas_enabled or not orig_info:
        return [], False

    orig_mpn = str(orig_info.get("mpn") or "").strip()
    cat = str(orig_info.get("category") or "")
    pkg = _short_package_token(str(orig_info.get("package") or ""))
    cache_key = f"maas_prop:{orig_mpn.upper()}|{cat}|{pkg}"
    cached = _cache_get(cache_key)
    if cached is not None:
        return list(cached), False

    prompt = (
        f"请为进口电子元器件 {orig_mpn}（厂商: {orig_info.get('manufacturer', '')}，品类: {cat}，"
        f"官方分类: {orig_info.get('catalog_name', '')}，封装: {pkg}）"
        "推荐 3 到 5 个中国大陆量产、立创商城常见在售的同功能国产替代型号（MPN）。\n"
        "严格要求：1) 必须是同一细分功能品类（严禁跨品类）；2) 只返回合法 JSON 数组，如 [\"MPN1\", \"MPN2\"]，不要任何解释文字。"
    )
    try:
        r = httpx.post(
            f"{settings.MAAS_BASE_URL}/chat/completions",
            headers={
                "Authorization": f"Bearer {settings.MAAS_API_KEY}",
                "Content-Type": "application/json",
            },
            json={
                "model": settings.MAAS_MODEL,
                "messages": [{"role": "user", "content": prompt}],
                "temperature": 0.1,
                "max_tokens": 160,
            },
            timeout=15.0,
        )
        if r.status_code != 200:
            return [], True
        text = r.json()["choices"][0]["message"]["content"].strip()
        m = re.search(r"\[[\s\S]*?\]", text)
        arr = json.loads(m.group(0) if m else text)
        mpns = [str(x).strip() for x in arr if isinstance(x, str) and 3 <= len(x.strip()) <= 40]
        mpns = [x for x in dict.fromkeys(mpns) if x.upper() != orig_mpn.upper()][:5]
        _cache_set(cache_key, mpns)
        return mpns, True
    except Exception:
        return [], True


def _categories_compatible(orig_info: dict[str, Any], cand_info: dict[str, Any]) -> bool:
    """严格同品类硬门禁：杜绝磁珠→AFE、三极管→LDO、电机驱动→RS232 等跨品类乱配"""
    oc = str(orig_info.get("category") or "General-IC")
    cc = str(cand_info.get("category") or "General-IC")
    if cc == "Non-IC-Passive":
        return False
    if oc != "General-IC":
        if cc == oc:
            return True
        # DC-DC 子类之间允许兼容
        if oc.startswith("DC-DC") and cc.startswith("DC-DC"):
            return True
        return False
    # General-IC 要求立创官方二级分类完全一致
    o_cat = str(orig_info.get("catalog_name") or "").strip().lower()
    c_cat = str(cand_info.get("catalog_name") or "").strip().lower()
    if o_cat and c_cat:
        o_sub = o_cat.split("/")[-1].strip()
        c_sub = c_cat.split("/")[-1].strip()
        return bool(o_sub and o_sub == c_sub)
    return False


def search_live_domestic_candidates(
    orig_info: dict[str, Any],
    max_candidates: int = 4,
    allow_maas_recall: bool = True,
) -> tuple[list[dict[str, Any]], bool]:
    """
    根据原厂器件品类、封装与核心电参数，在线检索真实在售国产候选替代芯片。
    内置同品类硬门禁 + 异常价格防线（5倍上限）+ 可选华为云 MaaS 型号提名（仅对复杂/规则未命中器件按需触发）。
    返回: (国产候选列表, 本次是否实际消耗了 MaaS API 额度)
    """
    if not settings.LIVE_CATALOG_ENABLED or not orig_info:
        return [], False

    cat = str(orig_info.get("category") or "General-IC")
    if cat == "Non-IC-Passive":
        return [], False

    orig_mpn = str(orig_info.get("mpn") or "").upper()
    orig_pkg = _short_package_token(str(orig_info.get("package") or ""))
    orig_params = orig_info.get("params") or {}
    orig_price = orig_info.get("unit_price_cny")
    vout = orig_params.get("vout")

    cache_key = f"dom_cands_v2:{orig_mpn}|{cat}|{orig_pkg}|{vout}|{max_candidates}"
    cached = _cache_get(cache_key)
    if cached is not None:
        return cached, False

    orig_desc = f"{orig_info.get('catalog_name') or ''} {orig_info.get('description') or ''} {orig_mpn}".lower()
    cat_kw_map = {
        "LDO": "LDO",
        "DC-DC-Adj": "Buck DC-DC",
        "DC-DC-SOT23": "Buck DC-DC",
        "DC-DC-Fixed": "Buck DC-DC",
        "OpAmp": "OpAmp",
        "Interface": "CAN" if "can" in orig_desc and "485" not in orig_desc else ("RS-232" if "232" in orig_desc else "RS-485"),
        "MCU": "MCU",
        "USB-UART": "USB UART",
        "MOSFET": "P-Channel MOSFET" if "p-channel" in orig_desc else "N-Channel MOSFET",
        "BJT": "PNP" if ("pnp" in orig_desc or "8550" in orig_mpn or "3906" in orig_mpn) else "NPN",
        "ADC": "ADC",
        "MotorDriver": "Motor Driver",
    }
    cat_kw = cat_kw_map.get(cat, "")
    brand_hints = CATEGORY_DOMESTIC_QUERIES.get(cat, [])
    if cat == "Interface" and cat_kw == "RS-485":
        brand_hints = ["TP8485", "TPT485", "SIT485", "SGM485"]
    elif cat == "Interface" and cat_kw == "CAN":
        brand_hints = ["SIT1051", "CA-IF1051", "TPT1051", "NSI"]

    queries: list[str] = []
    vout_str = f"{vout:g}V" if isinstance(vout, (int, float)) else ""

    # 1. 对于复杂长尾品类（ADC / MotorDriver / General-IC）或直接按需启用华为云 MaaS 提名
    used_maas_call = False
    maas_mpns: list[str] = []
    if allow_maas_recall and settings.maas_enabled and cat in ("ADC", "MotorDriver", "General-IC", "MCU", "OpAmp"):
        maas_mpns, used_maas_call = _propose_domestic_mpns_with_maas(orig_info)
        for m in maas_mpns:
            queries.append(m)

    # 2. 对已知细分品类叠加立创关键词检索（严禁 General-IC 泛品牌盲搜）
    for bh in brand_hints[:3]:
        if cat in ("ADC", "MotorDriver"):
            queries.append(bh)
        else:
            parts = [p for p in (vout_str, orig_pkg, cat_kw, bh) if p]
            if parts:
                queries.append(" ".join(parts))

    if cat != "General-IC" and cat not in ("ADC", "MotorDriver"):
        fallback_q = " ".join(p for p in (vout_str, orig_pkg, cat_kw) if p)
        if fallback_q:
            queries.append(fallback_q)

    queries = list(dict.fromkeys(q for q in queries if q.strip()))[:6]
    if not queries:
        return [], used_maas_call

    raw_pool: dict[str, dict[str, Any]] = {}
    with ThreadPoolExecutor(max_workers=4) as pool:
        futs = [pool.submit(jlcsearch_query, q, "", 6) for q in queries]
        for fut in as_completed(futs):
            try:
                hits = fut.result()
            except Exception:
                hits = []
            for h in hits:
                code = _normalize_lcsc_code(h.get("lcsc"))
                hm = str(h.get("mfr") or "").strip()
                if not code or not hm or hm.upper() == orig_mpn:
                    continue
                if code not in raw_pool:
                    raw_pool[code] = h

    maas_upper = {m.upper() for m in maas_mpns}

    def _pre_rank(h: dict[str, Any]) -> tuple[int, int, int, int]:
        hm = str(h.get("mfr") or "").upper()
        hp = _short_package_token(str(h.get("package") or ""))
        maas_hit = 1 if any(hm.startswith(mm) or mm in hm for mm in maas_upper) else 0
        dom_hint = 1 if is_domestic_brand_or_mpn("", hm) else 0
        pkg_hit = 1 if (orig_pkg and hp == orig_pkg) else 0
        stock = int(h.get("stock") or 0)
        return (maas_hit, dom_hint, pkg_hit, stock)

    shortlist = sorted(raw_pool.values(), key=_pre_rank, reverse=True)[:7]
    details: list[dict[str, Any]] = []
    with ThreadPoolExecutor(max_workers=4) as pool:
        futs = [pool.submit(fetch_lcsc_detail, _normalize_lcsc_code(h.get("lcsc"))) for h in shortlist]
        for fut in as_completed(futs):
            try:
                d = fut.result()
                if d:
                    details.append(d)
            except Exception:
                continue

    domestic_results: list[dict[str, Any]] = []
    seen_mpns: set[str] = set()
    for detail in details:
        if detail["origin_type"] != "domestic":
            continue
        if not _categories_compatible(orig_info, detail):
            continue
        mpn_key = detail["mpn"].upper()
        if mpn_key == orig_mpn or mpn_key in seen_mpns:
            continue
        # 异常价格防线：剔除候选单价超过原厂 5 倍以上的错类/天价料
        cand_price = detail.get("unit_price_cny")
        if isinstance(orig_price, (int, float)) and orig_price > 0 and isinstance(cand_price, (int, float)) and cand_price > 0:
            if cand_price > orig_price * 5.0 and cand_price - orig_price > 3.0:
                continue
        # 固定输出电压器件（如 LDO / 固定降压）：过滤输出电压明显不匹配的候选
        cand_vout = (detail.get("params") or {}).get("vout")
        if cat in ("LDO", "DC-DC-Fixed") and isinstance(vout, (int, float)) and isinstance(cand_vout, (int, float)):
            if abs(cand_vout - vout) / max(vout, 0.1) > 0.08:
                continue
        # 接口类防止 RS-485 与 CAN 串类
        if cat == "Interface":
            cdesc = f"{detail.get('catalog_name') or ''} {detail.get('description') or ''} {detail.get('mpn') or ''}".lower()
            if cat_kw == "RS-485" and "can" in cdesc and "485" not in cdesc:
                continue
            if cat_kw == "CAN" and "485" in cdesc and "can" not in cdesc:
                continue
        # 三极管 / MOSFET 极性一致性
        if cat == "BJT":
            cdesc = f"{detail.get('catalog_name') or ''} {detail.get('description') or ''} {detail.get('mpn') or ''}".lower()
            if cat_kw == "PNP" and "npn" in cdesc and "pnp" not in cdesc:
                continue
            if cat_kw == "NPN" and "pnp" in cdesc and "npn" not in cdesc:
                continue
        seen_mpns.add(mpn_key)
        domestic_results.append(detail)

    # 按 MaaS 提名命中/同封装优先、有库存、价格低排序
    domestic_results.sort(
        key=lambda d: (
            0 if (orig_pkg and _short_package_token(d.get("package", "")) == orig_pkg) else 1,
            0 if int(d.get("stock") or 0) > 0 else 1,
            float(d["unit_price_cny"]) if d.get("unit_price_cny") is not None else 9999.0,
        )
    )
    domestic_results = domestic_results[:max_candidates]
    _cache_set(cache_key, domestic_results)
    return domestic_results, used_maas_call


def download_lcsc_datasheet_bytes(pdf_url: str, mpn: str) -> tuple[bytes, str]:
    """安全下载立创官方 CDN Datasheet PDF 到内存（校验域名白名单、体积与 PDF 魔数头，零孤儿文件）"""
    url = (pdf_url or "").strip()
    if not url:
        raise ValueError("缺少官方 Datasheet PDF 下载链接")
    parsed = urlparse(url)
    host = (parsed.hostname or "").lower()
    if parsed.scheme not in ("http", "https") or not (host.endswith(".lcsc.com") or host == "lcsc.com"):
        raise ValueError(f"出于安全限制，仅允许从官方立创 CDN 下载手册，拒绝域名: {host}")

    r = httpx.get(url, headers=_BROWSER_HEADERS, timeout=20.0, follow_redirects=True)
    if r.status_code != 200:
        raise ValueError(f"下载手册失败 (HTTP {r.status_code})")
    content = r.content
    if len(content) > settings.MAX_PDF_BYTES:
        raise ValueError("下载的 PDF 超过系统体积限制")
    if not content.startswith(b"%PDF-"):
        raise ValueError("下载内容非合法 PDF 文件")

    safe_name = "".join(ch if ch.isalnum() or ch in ("-", "_") else "_" for ch in mpn.strip()) or "live_chip"
    return content, f"{safe_name}.pdf"


def download_lcsc_datasheet_pdf(pdf_url: str, mpn: str) -> Path:
    """下载立创官方 CDN Datasheet PDF 并落盘"""
    content, filename = download_lcsc_datasheet_bytes(pdf_url, mpn)
    out_path = DATASHEET_DIR / filename
    out_path.write_bytes(content)
    return out_path
