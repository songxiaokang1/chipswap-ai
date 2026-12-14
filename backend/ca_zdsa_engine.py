"""
CA-ZDSA v2.1: Circuit-Aware Zero-Defect Substitution Algorithm
局部电路拓扑感知的可审计工程预审引擎

v2.1 关键加固：
  1. 候选独立硬约束校验（完全不依赖原件是否录入对应规格）：输入上下限、降压压差拓扑可达性、持续负载电流硬上限
  2. EN 逻辑状态 (R_EN_LOGIC) 与 EN 引脚耐压 (R_EN_SOA) 完全解耦（拦截 Active-Low 接 VIN 死锁及 Active-High 接 GND 死锁）
  3. 反馈分压网络 (R_FB_DIVIDER_WC)：拒绝 <=0/非有限输入，拦截 Vtarget < Vref 无解情况（严禁生成 0Ω 假补丁），
     合成 E96 (1%) 阻值后自动执行最坏工况容差 [Vwc_min, Vwc_max] 与 FB 阻抗上限 (<=200kΩ) 闭环复验
  4. 热力学结温降额 (R_THERMAL_SOA)：独立校验环温上限与结温上限，热告警强制阻止总体变绿
  5. 严格可采纳性判定 (can_auto_adopt_zero_mod / can_auto_adopt_max_saving)
"""
from __future__ import annotations

import math
from typing import Any

RULE_ENGINE_VERSION = "ca_zdsa_v2.2.0"

E96_BASE: list[float] = [
    1.00, 1.02, 1.05, 1.07, 1.10, 1.13, 1.15, 1.18, 1.21, 1.24, 1.27, 1.30,
    1.33, 1.37, 1.40, 1.43, 1.47, 1.50, 1.54, 1.58, 1.62, 1.65, 1.69, 1.74,
    1.78, 1.82, 1.87, 1.91, 1.96, 2.00, 2.05, 2.10, 2.15, 2.21, 2.26, 2.32,
    2.37, 2.43, 2.49, 2.55, 2.61, 2.67, 2.74, 2.80, 2.87, 2.94, 3.01, 3.09,
    3.16, 3.24, 3.32, 3.40, 3.48, 3.57, 3.65, 3.74, 3.83, 3.92, 4.02, 4.12,
    4.22, 4.32, 4.42, 4.53, 4.64, 4.75, 4.87, 4.99, 5.11, 5.23, 5.36, 5.49,
    5.62, 5.76, 5.90, 6.04, 6.19, 6.34, 6.49, 6.65, 6.81, 6.98, 7.15, 7.32,
    7.50, 7.68, 7.87, 8.06, 8.25, 8.45, 8.66, 8.87, 9.09, 9.31, 9.53, 9.76,
]


def nearest_e96_kohm(target_kohm: float) -> float | None:
    """匹配最接近的正值 EIA E96 (1%) 标准阻值（kΩ）；若目标 <= 0 或非有限则明确返回 None，绝不返回 0Ω"""
    if not math.isfinite(target_kohm) or target_kohm <= 0.01:
        return None
    exp = math.floor(math.log10(target_kohm))
    candidates: list[float] = []
    for d in (exp - 1, exp, exp + 1):
        scale = 10.0 ** d
        candidates.extend(round(b * scale, 4) for b in E96_BASE)
    best = min(candidates, key=lambda x: abs(x - target_kohm))
    return best if best > 0 else None


def _is_valid_num(v: Any) -> bool:
    return isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(float(v))


def run_ca_zdsa_verification(
    orig_mpn: str,
    orig_pkg: str,
    orig_price: float,
    orig_specs: dict[str, dict[str, Any]],
    cand_mpn: str,
    cand_pkg: str,
    cand_category: str,
    cand_price: float,
    cand_specs: dict[str, dict[str, Any]],
    pin_to_pin: bool,
    partial_pinout: bool,
    subcircuit: dict[str, Any],
    pin_check_summary: dict[str, Any] | None = None,
) -> dict[str, Any]:
    checks: list[dict[str, Any]] = []
    eco_patches: list[dict[str, Any]] = []
    hard_red_reasons: list[str] = []
    unpatched_warnings: list[str] = []
    mod_level = 0  # 0: L0 原位零改动, 1: L1 仅换外围阻容值且可复验, 2: L2 需改原理图连线/封装/人工复核

    def bump_mod(lvl: int) -> None:
        nonlocal mod_level
        if lvl > mod_level:
            mod_level = lvl

    def add_check(rule_id: str, dimension: str, formula: str, result: str, status: str, detail: str) -> None:
        checks.append(
            {
                "rule_id": rule_id,
                "dimension": dimension,
                "formula": formula,
                "result": result,
                "status": status,  # GREEN | YELLOW | RED | REVIEW_REQUIRED
                "detail": detail,
            }
        )

    def s_num(specs: dict[str, dict[str, Any]], key: str) -> float | None:
        item = specs.get(key)
        val = item["value_num"] if item else None
        return float(val) if _is_valid_num(val) else None

    # ---------------- Stage 0: 子图输入合法性门禁 (R_INPUT_VALID) ----------------
    input_errors: list[str] = list(subcircuit.get("input_errors") or [])
    for k in ("design_vin_max", "vout_target", "iload_a", "tamb_c", "rtop_kohm", "rbot_kohm", "inductor_uh", "mcu_io_v"):
        val = subcircuit.get(k)
        if val is not None and not _is_valid_num(val):
            input_errors.append(f"工况字段 {k}={val} 非法（非有限数值）")

    if subcircuit.get("rbot_kohm") is not None and float(subcircuit["rbot_kohm"]) <= 0:
        input_errors.append(f"反馈下分压电阻 Rbot={subcircuit['rbot_kohm']}kΩ 非法（必须 > 0）")
    if subcircuit.get("rtop_kohm") is not None and float(subcircuit["rtop_kohm"]) < 0:
        input_errors.append(f"反馈上分压电阻 Rtop={subcircuit['rtop_kohm']}kΩ 非法（不能为负数）")
    if subcircuit.get("vout_target") is not None and float(subcircuit["vout_target"]) <= 0:
        input_errors.append(f"目标输出电压 Vout_Target={subcircuit['vout_target']}V 非法（必须 > 0）")
    if subcircuit.get("iload_a") is not None and float(subcircuit["iload_a"]) < 0:
        input_errors.append(f"负载电流 Iload={subcircuit['iload_a']}A 非法（不能为负数）")
    if subcircuit.get("design_vin_max") is not None and float(subcircuit["design_vin_max"]) <= 0:
        input_errors.append(f"输入供电电压 Vin={subcircuit['design_vin_max']}V 非法（必须 > 0）")

    if input_errors:
        err_msg = "；".join(input_errors)
        hard_red_reasons.append(f"输入工况参数非法：{err_msg}")
        add_check("R_INPUT_VALID", "工况输入合法性校验", "Finite & Positive Domain Check", "输入非法 (阻断)", "RED", err_msg)

    same_pkg = orig_pkg.strip().upper() == cand_pkg.strip().upper()
    if not same_pkg:
        bump_mod(2)
        unpatched_warnings.append(f"跨封装替代（{orig_pkg} → {cand_pkg}），需人工重绘封装与复核网络")
        eco_patches.append(
            {
                "type": "PCB封装/连线变更 (L2需人工复核)",
                "target": subcircuit.get("designator", "U?"),
                "action": f"原理图符号与 PCB 封装须由 {orig_pkg} 更改为 {cand_pkg}，并重新核对引脚网络连线",
                "verified": False,
            }
        )
    elif not pin_to_pin and not partial_pinout:
        bump_mod(2)
        unpatched_warnings.append(f"同封装（{orig_pkg}）但存在引脚功能冲突或单侧缺漏，禁止原位直贴，需人工复核连线")
        eco_patches.append(
            {
                "type": "同封装引脚连线变更 (L2需人工复核)",
                "target": subcircuit.get("designator", "U?"),
                "action": f"封装保持 {orig_pkg} 不变，但存在引脚定义冲突或单侧缺漏，须按原厂手册核对并调整引脚网络连线",
                "verified": False,
            }
        )

    if partial_pinout:
        bump_mod(2)
        pcs = pin_check_summary or {}
        conflict_pins: list[int] = list(pcs.get("conflict_pins") or [])
        missing_pins: list[int] = list(pcs.get("missing_pins") or [])
        compared_count = int(pcs.get("compared_count", -1))

        if same_pkg and conflict_pins:
            pin_list_str = ", ".join(f"Pin {p}" for p in conflict_pins)
            unpatched_warnings.append(
                f"多引脚器件关键子集引脚存在功能冲突（{pin_list_str}），严禁原位直贴，并须人工复核其余业务引脚与固件配置"
            )
            eco_patches.append(
                {
                    "type": "同封装关键引脚冲突与外设复核 (L2需人工复核)",
                    "target": subcircuit.get("designator", "U?"),
                    "action": f"封装保持 {orig_pkg} 不变，但已核验关键引脚中 {pin_list_str} 存在功能冲突（原板直贴有短路风险）；须先修改引脚连线并人工复核其余业务引脚复用功能与固件配置",
                    "verified": False,
                }
            )
            add_check(
                "R_PINOUT_COVERAGE",
                "全引脚与外设覆盖度",
                "Pinout_Coverage == 100% & Key_Pins_Match",
                f"关键子集引脚冲突 ({pin_list_str})",
                "RED",
                f"多引脚复杂器件仅覆盖关键子集引脚，且其中 {pin_list_str} 功能冲突，存在短路烧板风险，严禁直接替换。",
            )
        elif same_pkg and missing_pins:
            miss_list_str = ", ".join(f"Pin {p}" for p in missing_pins)
            unpatched_warnings.append(
                f"多引脚器件关键子集引脚存在单侧缺漏（{miss_list_str}），须对照手册核对缺失引脚并复核其余业务引脚与固件配置"
            )
            eco_patches.append(
                {
                    "type": "多引脚缺漏核对与外设复核 (L2工程复核)",
                    "target": subcircuit.get("designator", "U?"),
                    "action": f"封装保持 {orig_pkg} 不变，已核验关键引脚存在单侧缺漏（{miss_list_str}）；须对照原厂手册核对缺失引脚及其余业务引脚复用功能与固件配置",
                    "verified": False,
                }
            )
            add_check(
                "R_PINOUT_COVERAGE",
                "全引脚与外设覆盖度",
                "Pinout_Coverage == 100%",
                f"子集引脚单侧缺漏 ({miss_list_str})",
                "REVIEW_REQUIRED",
                f"多引脚复杂器件仅覆盖关键子集引脚，且 {miss_list_str} 存在单侧缺漏，须人工核对完整手册引脚图。",
            )
        elif same_pkg and compared_count == 0:
            unpatched_warnings.append("多引脚器件尚未提取有效关键引脚定义，须人工核对完整引脚图与固件配置")
            eco_patches.append(
                {
                    "type": "多引脚外设与固件复核 (L2工程复核)",
                    "target": subcircuit.get("designator", "U?"),
                    "action": f"封装保持 {orig_pkg} 不变，但尚未提取有效关键引脚比对记录；须人工核对完整引脚定义与固件配置",
                    "verified": False,
                }
            )
            add_check(
                "R_PINOUT_COVERAGE",
                "全引脚与外设覆盖度",
                "Pinout_Coverage == 100%",
                "缺少关键引脚数据 (待复核)",
                "REVIEW_REQUIRED",
                "多引脚复杂器件缺少有效引脚比对数据，需人工核对完整手册引脚图与外设复用。",
            )
        else:
            unpatched_warnings.append("多引脚器件仅核验关键电源/调试子集引脚，需人工复核其余业务引脚与固件配置")
            if same_pkg:
                eco_patches.append(
                    {
                        "type": "多引脚外设与固件复核 (L2工程复核)",
                        "target": subcircuit.get("designator", "U?"),
                        "action": f"封装保持 {orig_pkg} 不变，已核验关键电源/调试引脚均匹配；须人工复核其余业务引脚复用功能与固件配置",
                        "verified": False,
                    }
                )
            add_check(
                "R_PINOUT_COVERAGE",
                "全引脚与外设覆盖度",
                "Pinout_Coverage == 100%",
                "子集引脚核验 (需工程复核)",
                "YELLOW",
                "多引脚复杂器件（MCU/桥接芯片）仅完成电源与核心引脚比对，需人工复核其余外设引脚与固件配置。",
            )

    raw_vin_max = subcircuit.get("design_vin_max")
    raw_vin_min = subcircuit.get("design_vin_min")
    vin_bus = float(raw_vin_max) if _is_valid_num(raw_vin_max) and float(raw_vin_max) > 0 else None
    vin_min_input = float(raw_vin_min) if _is_valid_num(raw_vin_min) and float(raw_vin_min) > 0 else None

    # F03：显式拒绝非正数输入电压（如 0V / -5V），禁止把 0V 静默折叠回退到 Vin_max
    if _is_valid_num(raw_vin_max) and float(raw_vin_max) <= 0:
        msg = f"最高输入电压 Design_Vin_Max={raw_vin_max}V 非法（必须大于 0V）"
        hard_red_reasons.append(msg)
        add_check("R_SOA_VIN_RANGE", "输入电压区间合法性", "Vin_max > 0V", f"{raw_vin_max}V (非法!)", "RED", msg)
    if _is_valid_num(raw_vin_min) and float(raw_vin_min) <= 0:
        msg = f"最低输入电压 Design_Vin_Min={raw_vin_min}V 非法（必须大于 0V，不可为 0V 或负值）"
        hard_red_reasons.append(msg)
        add_check("R_SOA_VIN_RANGE", "输入电压区间合法性", "Vin_min > 0V", f"{raw_vin_min}V (非法!)", "RED", msg)

    # F03：上限耐压用 vin_max，最低启动电压与压差下限优先用 design_vin_min（未填时保守回退 vin_bus）
    vin_low = vin_min_input if vin_min_input is not None else vin_bus
    vout_target = float(subcircuit["vout_target"]) if _is_valid_num(subcircuit.get("vout_target")) and float(subcircuit["vout_target"]) > 0 else None
    iload = float(subcircuit["iload_a"]) if _is_valid_num(subcircuit.get("iload_a")) and float(subcircuit["iload_a"]) >= 0 else None
    tamb = float(subcircuit["tamb_c"]) if _is_valid_num(subcircuit.get("tamb_c")) else 50.0
    rtop = float(subcircuit["rtop_kohm"]) if _is_valid_num(subcircuit.get("rtop_kohm")) and float(subcircuit["rtop_kohm"]) >= 0 else None
    rbot = float(subcircuit["rbot_kohm"]) if _is_valid_num(subcircuit.get("rbot_kohm")) and float(subcircuit["rbot_kohm"]) > 0 else None
    inductor_uh = float(subcircuit["inductor_uh"]) if _is_valid_num(subcircuit.get("inductor_uh")) and float(subcircuit["inductor_uh"]) > 0 else None
    cout_type = (subcircuit.get("cout_type") or "").strip().upper()
    en_net = (subcircuit.get("en_net") or "").strip().upper()
    mcu_io_v = float(subcircuit["mcu_io_v"]) if _is_valid_num(subcircuit.get("mcu_io_v")) and float(subcircuit["mcu_io_v"]) > 0 else None

    if vin_bus is not None and vin_min_input is not None and vin_min_input > vin_bus:
        msg = f"输入电压区间非法：最低输入 Vin_min({vin_min_input}V) > 最高输入 Vin_max({vin_bus}V)"
        hard_red_reasons.append(msg)
        add_check("R_SOA_VIN_RANGE", "输入电压区间合法性", f"Vin_min({vin_min_input}V) ≤ Vin_max({vin_bus}V)", "区间倒置 (非法!)", "RED", msg)

    # ---------------- 候选独立硬约束 1：输入电压窗口与拓扑压差可达性 (R_SOA_VIN & R_TOPO_DROPOUT) ----------------
    cand_vin_min = s_num(cand_specs, "vin_min")
    cand_vin_max = s_num(cand_specs, "vin_max")
    cand_vin_abs = s_num(cand_specs, "vin_abs_max")
    orig_vout_fixed = s_num(orig_specs, "vout")
    cand_vout_fixed = s_num(cand_specs, "vout")
    cand_dropout = s_num(cand_specs, "dropout_v") or 0.25

    if vin_bus is not None:
        if cand_vin_abs is not None and vin_bus >= cand_vin_abs:
            msg = f"母线最高电压 {vin_bus}V 达到或超过候选绝对最大极限耐压 {cand_vin_abs}V，存在高压击穿及器件损坏风险"
            hard_red_reasons.append(msg)
            add_check("R_SOA_VIN", "候选输入耐压独立包络", f"Vin_max({vin_bus}V) < Vin_abs({cand_vin_abs}V)", f"{vin_bus}V ≥ {cand_vin_abs}V (击穿!)", "RED", msg)
        elif cand_vin_max is not None and vin_bus > cand_vin_max:
            msg = f"母线最高电压 {vin_bus}V 超过候选推荐最大工作电压 {cand_vin_max}V"
            hard_red_reasons.append(msg)
            add_check("R_SOA_VIN", "候选输入耐压独立包络", f"Vin_max({vin_bus}V) ≤ Vin_rec_max({cand_vin_max}V)", f"{vin_bus}V > {cand_vin_max}V (超限!)", "RED", msg)

    if vin_low is not None and cand_vin_min is not None and vin_low < cand_vin_min:
        vin_low_label = "最低输入 Vin_min" if vin_min_input is not None else "供电电压 Vin"
        msg = f"{vin_low_label} {vin_low}V 低于候选最低工作启动电压 {cand_vin_min}V，无法正常启动稳压"
        hard_red_reasons.append(msg)
        add_check("R_SOA_VIN_MIN", "候选最低启动电压校验", f"Vin_min({vin_low}V) ≥ Vin_start({cand_vin_min}V)", f"{vin_low}V < {cand_vin_min}V (欠压!)", "RED", msg)

    # F02：固定输出器件必须校验额定固定输出电压与电路目标输出电压的一致性（±5% 容差窗）
    if cand_category in ("LDO", "DC-DC-Fixed") and cand_vout_fixed is not None and vout_target is not None:
        vout_err_pct = abs(cand_vout_fixed - vout_target) / max(vout_target, 0.1) * 100.0
        if vout_err_pct > 5.0:
            orig_hint = (
                f"（注意：原厂额定输出 {orig_vout_fixed}V 亦与目标 {vout_target}V 不符，请核对原件型号或目标工况）"
                if (orig_vout_fixed is not None and abs(orig_vout_fixed - vout_target) / max(vout_target, 0.1) > 0.05)
                else ""
            )
            msg = f"固定输出电压失配：候选固定输出 {cand_vout_fixed}V 与电路目标 {vout_target}V 偏差 {vout_err_pct:.1f}% (>5%)，严禁直接替换{orig_hint}"
            hard_red_reasons.append(msg)
            add_check(
                "R_FIXED_VOUT_MATCH",
                "固定输出与目标电压一致性",
                f"|Vout_cand({cand_vout_fixed}V) - Vout_target({vout_target}V)| ≤ 5%",
                f"偏差 {vout_err_pct:.1f}% (目标失配!)",
                "RED",
                msg,
            )

    eff_vout = vout_target if vout_target is not None else cand_vout_fixed
    if vin_low is not None and eff_vout is not None:
        if cand_category.startswith("DC-DC"):
            # Buck 降压拓扑压差可达性检查（按最低输入电压核算，要求 Vin_min > Vout * 1.08）
            if vin_low <= eff_vout:
                msg = f"降压(Buck)拓扑稳压不可达：最低输入电压 {vin_low}V ≤ 目标输出电压 {eff_vout}V"
                hard_red_reasons.append(msg)
                add_check("R_TOPO_DROPOUT", "降压拓扑稳压可达性", f"Vin_min({vin_low}V) > Vout({eff_vout}V)", "拓扑不可达 (Buck无法升压)", "RED", msg)
            elif vin_low < eff_vout * 1.08:
                unpatched_warnings.append("Buck 输入输出压差过小，接近最大占空比极限")
                add_check("R_TOPO_DROPOUT", "降压拓扑最大占空比裕量", f"Vin_min({vin_low}V) ≥ 1.08×Vout({eff_vout}V)", "占空比接近 100% 极限", "YELLOW", "最低输入下压差裕量不足 8%，重载压降下可能跌出稳压区。")
        elif cand_category == "LDO":
            min_req_vin = round(eff_vout + cand_dropout, 3)
            if vin_low < eff_vout:
                msg = f"LDO 拓扑不可达：最低输入 {vin_low}V 低于输出 {eff_vout}V"
                hard_red_reasons.append(msg)
                add_check("R_TOPO_DROPOUT", "LDO 压差稳压可达性", f"Vin_min({vin_low}V) ≥ Vout+Vdrop({min_req_vin}V)", "输入低于输出 (不可达)", "RED", msg)
            elif vin_low < min_req_vin:
                msg = f"LDO 压差不足：最低输入 {vin_low}V < 输出 {eff_vout}V + 最大压差 {cand_dropout}V ({min_req_vin}V)，必跌出稳压区"
                hard_red_reasons.append(msg)
                add_check("R_TOPO_DROPOUT", "LDO 压差稳压可达性", f"Vin_min({vin_low}V) ≥ Vout+Vdrop({min_req_vin}V)", f"{vin_low}V < {min_req_vin}V (跌出稳压)", "RED", msg)

    # ---------------- 候选独立硬约束 2：持续负载电流能力校验 (R_SOA_ILOAD) ----------------
    cand_imax = s_num(cand_specs, "iout_max")
    if iload is not None and cand_imax is not None:
        if iload > cand_imax:
            msg = f"持续负载电流 {iload}A 超过候选芯片额定最大输出电流 {cand_imax}A，存在过流限流或器件损坏风险"
            hard_red_reasons.append(msg)
            add_check("R_SOA_ILOAD", "持续负载带载能力", f"Iload({iload}A) ≤ Iout_max({cand_imax}A)", f"{iload}A > {cand_imax}A (过载!)", "RED", msg)
        elif iload > cand_imax * 0.85:
            unpatched_warnings.append(f"持续负载 {iload}A 已超额定电流 {cand_imax}A 的 85% 降额线")
            add_check("R_SOA_ILOAD", "持续负载带载裕度", f"Iload({iload}A) ≤ 0.85×Iout_max({cand_imax * 0.85:.2f}A)", f"负载率 {iload / cand_imax * 100:.0f}% (裕量偏紧)", "YELLOW", "工作电流超过 85% 工业降额标准，需复核瞬态峰值负载。")
        else:
            add_check("R_SOA_ILOAD", "持续负载带载裕度", f"Iload({iload}A) ≤ 0.85×Iout_max({cand_imax}A)", f"{iload}A / {cand_imax}A (安全)", "GREEN", "持续输出电流留有充足降额裕量。")

    # ---------------- 维度 1：EN 使能耐压 (R_EN_SOA) 与逻辑状态 (R_EN_LOGIC) 独立解耦 ----------------
    orig_en_hi = s_num(orig_specs, "en_active_high")
    cand_en_hi = s_num(cand_specs, "en_active_high")
    cand_en_vmax = s_num(cand_specs, "en_vmax")

    if en_net == "VIN" and vin_bus is not None and cand_en_vmax is not None:
        if vin_bus > cand_en_vmax:
            msg = f"原原理图 EN 直连母线 {vin_bus}V，超过候选芯片 EN 引脚极限耐压 {cand_en_vmax}V，上电直接击穿 EN 脚"
            hard_red_reasons.append(msg)
            add_check("R_EN_SOA", "使能脚高压直连耐压", f"V_EN({vin_bus}V) ≤ V_EN_max({cand_en_vmax}V)", f"{vin_bus}V > {cand_en_vmax}V (击穿!)", "RED", msg)

    if cand_en_hi is not None:
        if en_net == "GND" and cand_en_hi == 1.0:
            bump_mod(2)
            unpatched_warnings.append("EN 接 GND 但候选为高电平开启，原板直贴死锁不开机")
            add_check("R_EN_LOGIC", "控制引脚有效逻辑", "EN_Net=GND vs Active-High", "逻辑死锁 (永久关断)", "YELLOW", "原原理图使能脚接地开启，而候选芯片为高电平开启，不改连线无法开机。")
            eco_patches.append(
                {
                    "type": "原理图连线修改 (L2需复核)",
                    "target": f"{subcircuit.get('designator', 'U?')}.EN",
                    "action": "断开 EN 引脚对 GND 短接，结合芯片 EN 耐压改为悬空或分压上拉至有效高电平窗口",
                    "verified": False,
                }
            )
        elif en_net == "VIN" and cand_en_hi == 0.0:
            bump_mod(2)
            unpatched_warnings.append("EN 接 VIN 但候选为低电平开启，原板直贴永久关断")
            add_check("R_EN_LOGIC", "控制引脚有效逻辑", "EN_Net=VIN vs Active-Low", "逻辑死锁 (永久关断)", "YELLOW", "原原理图使能脚接 VIN 高电平，而候选芯片为低电平有效(Active-Low)，原板直贴将处于关断态无法输出！")
            eco_patches.append(
                {
                    "type": "原理图连线修改 (L2需复核)",
                    "target": f"{subcircuit.get('designator', 'U?')}.ON/OFF",
                    "action": "断开使能脚对 VIN 的上拉连接，改为连接至 GND 以使低电平有效稳压器正常开启",
                    "verified": False,
                }
            )
        elif orig_en_hi is not None and orig_en_hi != cand_en_hi:
            bump_mod(2)
            unpatched_warnings.append("使能极性与原件相反，需核查控制电平")
            add_check("R_EN_LOGIC", "控制引脚有效逻辑", "Polarity(Orig) == Polarity(Cand)", "极性反转 (需核查)", "YELLOW", "使能有效极性相反，需反相 MCU GPIO 控制逻辑或修改外围上下拉。")
        else:
            add_check("R_EN_LOGIC", "控制引脚逻辑与耐压", "Polarity & V_EN_max Check", "极性与耐压匹配", "GREEN", f"使能逻辑状态正常（EN_Net={en_net or '默认'}）。")

    # ---------------- 维度 2：反馈分压闭环校验与最坏工况容差复验 (R_FB_DIVIDER_WC) ----------------
    orig_vref = s_num(orig_specs, "vref")
    cand_vref = s_num(cand_specs, "vref")
    cand_vref_tol = (s_num(cand_specs, "vref_tol_pct") or 1.5) / 100.0

    if cand_category.startswith("DC-DC-Adj") or cand_category == "DC-DC-SOT23" or cand_vref is not None:
        raw_vref = cand_specs.get("vref", {}).get("value_num") if "vref" in cand_specs else None
        if raw_vref is not None and (not _is_valid_num(raw_vref) or float(raw_vref) <= 0):
            msg = f"候选芯片反馈基准电压 Vref={raw_vref} 非法（必须 > 0）"
            hard_red_reasons.append(msg)
            add_check("R_FB_DIVIDER_WC", "反馈基准合法性", "Vref > 0", "非法 Vref", "RED", msg)
        elif cand_vref is not None and rtop is not None and rbot is not None and not input_errors:
            target_v = vout_target if vout_target is not None else (orig_vref * (1.0 + rtop / rbot) if orig_vref and orig_vref > 0 else None)
            if target_v is not None:
                if target_v < cand_vref - 1e-6:
                    msg = f"无源分压网络物理无解：目标输出电压 {target_v}V 低于候选芯片内部基准电压 Vref={cand_vref}V，严禁生成 0Ω 补丁！"
                    hard_red_reasons.append(msg)
                    add_check("R_FB_DIVIDER_WC", "反馈分压可达性", f"Vtarget({target_v}V) ≥ Vref({cand_vref}V)", f"{target_v}V < {cand_vref}V (无解!)", "RED", msg)
                else:
                    vout_nom = cand_vref * (1.0 + rtop / rbot)
                    err_pct = ((vout_nom - target_v) / target_v) * 100.0
                    # 计算原阻值下的最坏工况 (±1% 电阻 + ±vref_tol)
                    wc_min_orig = cand_vref * (1.0 - cand_vref_tol) * (1.0 + (0.99 * rtop) / (1.01 * rbot))
                    wc_max_orig = cand_vref * (1.0 + cand_vref_tol) * (1.0 + (1.01 * rtop) / (0.99 * rbot))

                    if abs(err_pct) <= 2.0 and abs(wc_min_orig - target_v) / target_v <= 0.045 and abs(wc_max_orig - target_v) / target_v <= 0.045:
                        add_check(
                            "R_FB_DIVIDER_WC",
                            "反馈分压与最坏容差",
                            f"Vo={vout_nom:.3f}V, WC=[{wc_min_orig:.3f}V, {wc_max_orig:.3f}V]",
                            f"标称 {err_pct:+.2f}% (零改动通过)",
                            "GREEN",
                            f"Vref={cand_vref}V 匹配原分压电阻 {rtop}kΩ/{rbot}kΩ，含 ±1% 电阻与基准容差的最坏工况完全达标。",
                        )
                    else:
                        ideal_rtop = rbot * (target_v / cand_vref - 1.0)
                        e96_rtop = nearest_e96_kohm(ideal_rtop)
                        if e96_rtop is None:
                            msg = f"反馈上分压电阻求解失败（理想阻值 {ideal_rtop:.3f}kΩ 无有效标准正值）"
                            hard_red_reasons.append(msg)
                            add_check("R_FB_DIVIDER_WC", "反馈分压电阻求解", "E96 Solver", "无合法阻值解", "RED", msg)
                        else:
                            vout_patched = cand_vref * (1.0 + e96_rtop / rbot)
                            patched_err_pct = ((vout_patched - target_v) / target_v) * 100.0
                            wc_min = cand_vref * (1.0 - cand_vref_tol) * (1.0 + (0.99 * e96_rtop) / (1.01 * rbot))
                            wc_max = cand_vref * (1.0 + cand_vref_tol) * (1.0 + (1.01 * e96_rtop) / (0.99 * rbot))
                            wc_err_max_pct = max(abs(wc_min - target_v), abs(wc_max - target_v)) / target_v * 100.0
                            impedance_ok = e96_rtop <= 200.0
                            eco_ok = abs(patched_err_pct) <= 1.5 and wc_err_max_pct <= 4.5 and impedance_ok

                            bump_mod(1 if eco_ok else 2)
                            if not eco_ok:
                                unpatched_warnings.append(f"E96 1% 电阻补丁在最坏容差下偏差 ±{wc_err_max_pct:.2f}% 或阻值过高，需人工选用 0.1%/0.5% 精密电阻复核")

                            add_check(
                                "R_FB_DIVIDER_WC",
                                "反馈分压与最坏工况复验",
                                f"Rtop*={e96_rtop}kΩ → Vo={vout_patched:.3f}V, WC=[{wc_min:.3f}V, {wc_max:.3f}V]",
                                f"{'复验通过' if eco_ok else '需0.1%精阻复核'} (WC ±{wc_err_max_pct:.2f}%)",
                                "YELLOW",
                                (
                                    f"不改电阻原板将输出 {vout_nom:.3f}V (偏离 {err_pct:+.1f}%)！"
                                    f"合成 E96(1%) 补丁 Rtop={e96_rtop}kΩ / Rbot={rbot}kΩ 后：标称 {vout_patched:.3f}V ({patched_err_pct:+.2f}%)，"
                                    f"计入基准 ±{cand_vref_tol * 100:.1f}% 与双电阻 ±1% 的最坏窗口为 [{wc_min:.3f}V, {wc_max:.3f}V]。"
                                ),
                            )
                            eco_patches.append(
                                {
                                    "type": "反馈电阻闭环补丁 (L1已复验)" if eco_ok else "反馈电阻草案 (需更高精度复核)",
                                    "target": f"{subcircuit.get('designator', 'U?')} 反馈上电阻 Rtop",
                                    "action": (
                                        f"保持 Rbot={rbot}kΩ(1%) 不变，将 Rtop 由 {rtop}kΩ 替换为 E96 标准值 {e96_rtop}kΩ(1%)；"
                                        f"复验标称输出 {vout_patched:.3f}V，最坏容差区间 [{wc_min:.3f}V, {wc_max:.3f}V]"
                                    ),
                                    "verified": eco_ok,
                                }
                            )

    # ---------------- 维度 3：电感纹波与电容 ESR 稳定性验算 (R_BUCK_RIPPLE & R_LDO_ESR) ----------------
    cand_fsw = s_num(cand_specs, "fsw")
    if cand_fsw and cand_fsw > 0 and inductor_uh and vin_bus and eff_vout and vin_bus > eff_vout:
        delta_il = (eff_vout * (1.0 - eff_vout / vin_bus)) / ((inductor_uh * 1e-6) * (cand_fsw * 1e3))
        load_ref = iload if iload and iload > 0 else 1.0
        ripple_ratio = delta_il / load_ref
        i_peak = load_ref + delta_il / 2.0
        imax_ref = cand_imax or 3.0
        if i_peak > imax_ref * 1.25:
            bump_mod(2)
            unpatched_warnings.append(f"电感纹波峰值电流 {i_peak:.2f}A 超限，需更换更大感值/高饱和电流电感后复验")
            add_check(
                "R_BUCK_RIPPLE",
                "电感纹波与抗饱和",
                f"ΔIL=Vo(1-D)/(L·fsw), L={inductor_uh}μH, fsw={cand_fsw:.0f}kHz",
                f"ΔIL={delta_il:.2f}A, Ipeak={i_peak:.2f}A (超限告警)",
                "YELLOW",
                f"峰值电流 {i_peak:.2f}A 超过额定电流 1.25 倍安全边界，原板电感存在磁饱和风险，禁止未换电感自动采纳。",
            )
        else:
            add_check(
                "R_BUCK_RIPPLE",
                "电感纹波与抗饱和",
                f"ΔIL=Vo(1-D)/(L·fsw), L={inductor_uh}μH, fsw={cand_fsw:.0f}kHz",
                f"ΔIL={delta_il:.2f}A (纹波率 {ripple_ratio * 100:.1f}%), Ipeak={i_peak:.2f}A",
                "GREEN",
                f"原板 {inductor_uh}μH 电感在 {cand_fsw:.0f}kHz 下纹波与峰值电流处于安全区间。",
            )

    cand_mlcc_ok = s_num(cand_specs, "cout_mlcc_ok")
    if cand_mlcc_ok is not None and cout_type == "MLCC":
        if cand_mlcc_ok >= 1.0:
            add_check("R_LDO_ESR", "LDO 输出电容 ESR 稳定域", "Cout=MLCC ∈ Stable ESR Window", "低 ESR 稳定 (零自激)", "GREEN", "候选芯片内部补偿支持低 ESR MLCC 陶瓷电容直接滤波。")
        else:
            bump_mod(2)
            unpatched_warnings.append("候选 LDO 不兼容纯低 ESR MLCC，存在环路自激风险")
            add_check("R_LDO_ESR", "LDO 输出电容 ESR 稳定域", "Cout=MLCC vs Required ESR [0.1Ω, 2Ω]", "低 ESR 自激振荡风险", "YELLOW", "该芯片要求输出电容具备 0.1~2Ω 等效串联电阻，纯 MLCC 易诱发振荡。")

    # ---------------- 维度 4：跨芯片数字逻辑噪声容限校验 (R_LOGIC_MARGIN) ----------------
    cand_vih = s_num(cand_specs, "vih_min")
    if cand_vih is not None and mcu_io_v is not None:
        voh_est = round(mcu_io_v * 0.85, 2)
        nm_h = round(voh_est - cand_vih, 2)
        if nm_h < 0:
            msg = f"前级 {mcu_io_v}V MCU 输出高电平({voh_est}V)低于候选芯片 VIH_min({cand_vih}V)，逻辑通信必失败"
            hard_red_reasons.append(msg)
            add_check("R_LOGIC_MARGIN", "跨芯片逻辑噪声容限", f"NM_H = VOH({voh_est}V) - VIH({cand_vih}V)", f"{nm_h:+.2f}V (电平失配!)", "RED", msg)
        elif nm_h < 0.4:
            bump_mod(2)
            unpatched_warnings.append(f"逻辑高电平噪声容限仅 +{nm_h:.2f}V (<0.4V)")
            add_check("R_LOGIC_MARGIN", "跨芯片逻辑噪声容限", f"NM_H = VOH({voh_est}V) - VIH({cand_vih}V)", f"+{nm_h:.2f}V (容限偏窄)", "YELLOW", "高电平抗噪容限低于 0.40V 工业阈值，建议增加电平转换。")
        else:
            add_check("R_LOGIC_MARGIN", "跨芯片逻辑噪声容限", f"NM_H = VOH({voh_est}V) - VIH({cand_vih}V)", f"+{nm_h:.2f}V (≥0.40V 达标)", "GREEN", f"完美兼容 {mcu_io_v}V MCU GPIO 直连。")

    # ---------------- 维度 5：环境温度上限与热力学结温降额校验 (R_THERMAL_SOA) ----------------
    r_theta = s_num(cand_specs, "r_theta_ja")
    t_amb_limit = s_num(cand_specs, "temp_max")
    tj_max = s_num(cand_specs, "tj_max") or t_amb_limit or 125.0
    thermal_margin_score = 0.85
    is_thermal_power_cat = (cand_category == "LDO") or cand_category.startswith("DC-DC")
    thermal_check_executed = False

    if t_amb_limit is not None and tamb > t_amb_limit:
        msg = f"工作环境温度 {tamb}°C 超过候选芯片推荐最高环境温度 {t_amb_limit}°C"
        hard_red_reasons.append(msg)
        add_check("R_THERMAL_AMB", "推荐环境温度边界", f"Tamb({tamb}°C) ≤ Tamb_max({t_amb_limit}°C)", f"{tamb}°C > {t_amb_limit}°C (超环温!)", "RED", msg)

    if vin_bus is not None and iload is not None and iload > 0:
        if r_theta is not None:
            thermal_check_executed = True
            if cand_category == "LDO" and eff_vout is not None and vin_bus > eff_vout:
                pd_watt = (vin_bus - eff_vout) * iload + vin_bus * 0.002
            elif cand_category.startswith("DC-DC") and eff_vout is not None:
                # 保守按 IC 内部导通与开关损耗占输出功率 ~10% 估算芯片自身发热
                pd_watt = eff_vout * iload * 0.10
            else:
                pd_watt = vin_bus * min(iload, 0.015)

            tj_est = round(tamb + pd_watt * r_theta, 1)
            # 采用明确的绝对工程温差降额（极限结温减 18°C，且不超过 0.85 * tj_max）
            derated_limit = round(min(tj_max - 18.0, tj_max * 0.85), 1)
            thermal_margin_score = max(0.0, min(1.0, (tj_max - tj_est) / max(tj_max - tamb, 1.0)))

            if tj_est > tj_max:
                msg = f"工况功耗 {pd_watt:.2f}W × 热阻 {r_theta}°C/W 致预估结温达 {tj_est}°C > 极限结温 {tj_max}°C，存在结温超限及器件损坏风险"
                hard_red_reasons.append(msg)
                add_check("R_THERMAL_SOA", "热力学结温安全边界", f"Tj = {tamb}°C + {pd_watt:.2f}W×{r_theta}°C/W", f"Tj={tj_est}°C > {tj_max}°C (过温阻断!)", "RED", msg)
            elif tj_est > derated_limit:
                unpatched_warnings.append(f"预估结温 {tj_est}°C 超过工程降额线 {derated_limit}°C（上限 {tj_max}°C）")
                add_check(
                    "R_THERMAL_SOA",
                    "热力学结温降额裕度",
                    f"Tj = {tamb}°C + {pd_watt:.2f}W×{r_theta}°C/W",
                    f"Tj={tj_est}°C > 降额线 {derated_limit}°C",
                    "YELLOW",
                    f"结温逼近极限 {tj_max}°C，热裕度不足，禁止无散热复核直接变绿采纳！",
                )
            else:
                add_check(
                    "R_THERMAL_SOA",
                    "热力学结温降额裕度",
                    f"Tj = {tamb}°C + {pd_watt:.2f}W×{r_theta}°C/W",
                    f"Tj={tj_est}°C ≤ {derated_limit}°C (安全)",
                    "GREEN",
                    f"功耗 {pd_watt:.2f}W 下结温远离极限结温 {tj_max}°C，热安全裕度充足。",
                )
        elif is_thermal_power_cat:
            # BE-03：适用功率热校验的品类缺少 r_theta_ja 时，必须记录待复核并阻断自动采纳
            msg = f"候选芯片 {cand_mpn} 缺少热阻参数 r_theta_ja，无法完成热力学结温降额验算，禁止自动采纳"
            unpatched_warnings.append(msg)
            thermal_margin_score = 0.0
            add_check(
                "R_THERMAL_SOA",
                "热力学结温降额裕度",
                f"Tj = {tamb}°C + Pd × RθJA (缺失 RθJA)",
                "缺少热阻数据 (待复核)",
                "REVIEW_REQUIRED",
                msg,
            )

    # ---------------- Stage 3 & Stage 4：子项严重度汇总、可采纳门禁与净降本效用评分 ----------------
    check_statuses = {c["status"] for c in checks}
    has_sub_yellow = "YELLOW" in check_statuses
    has_sub_review = "REVIEW_REQUIRED" in check_statuses
    has_sub_red = "RED" in check_statuses or bool(hard_red_reasons)

    mod_labels = {
        0: ("L0_DROP_IN", "L0 · 零改板原位直替", 0.0),
        1: ("L1_VERIFIED_ECO", "L1 · 仅换阻容且最坏工况复验通过", 0.22),
        2: ("L2_MANUAL_ENG", "L2 · 需改连线/封装/工程台架复核", 0.68),
    }
    mod_code, mod_desc, mod_penalty = mod_labels[mod_level]

    # 判断所有非绿告警是否均已被 verified=True 的 L1 ECO 补丁完全闭环解决
    has_verified_eco = any(p.get("verified") is True for p in eco_patches)
    all_eco_verified = bool(eco_patches) and all(p.get("verified") is True for p in eco_patches)
    can_adopt_zero_mod = (
        not has_sub_red
        and not has_sub_review
        and not has_sub_yellow
        and mod_level == 0
        and not partial_pinout
        and not unpatched_warnings
        and cand_price <= orig_price
    )
    can_adopt_max_saving = (
        not has_sub_red
        and not has_sub_review
        and not partial_pinout
        and not unpatched_warnings
        and cand_price < orig_price
        and (mod_level == 0 or (mod_level == 1 and has_verified_eco and all_eco_verified))
    )

    saving_ratio = (orig_price - cand_price) / orig_price if orig_price > 0 else 0.0
    clipped_saving = max(-0.5, min(1.0, saving_ratio))

    score_zero_mod = round(100.0 * (0.45 * clipped_saving + 0.35 * thermal_margin_score - 0.90 * mod_penalty), 2)
    score_max_saving = round(100.0 * (0.70 * clipped_saving + 0.20 * thermal_margin_score - 0.15 * mod_penalty), 2)

    return {
        "rule_version": RULE_ENGINE_VERSION,
        "mod_level": mod_level,
        "mod_code": mod_code,
        "mod_desc": mod_desc,
        "subcircuit_checks": checks,
        "eco_patches": eco_patches,
        "hard_red_reasons": hard_red_reasons,
        "unpatched_warnings": unpatched_warnings,
        "has_sub_yellow": has_sub_yellow,
        "can_adopt_zero_mod": can_adopt_zero_mod,
        "can_adopt_max_saving": can_adopt_max_saving,
        "scores": {
            "zero_mod": max(0.0, score_zero_mod),
            "max_saving": max(0.0, score_max_saving),
        },
    }
