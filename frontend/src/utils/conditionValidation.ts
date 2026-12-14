// 前端与后端同源的工况错误字段映射与实时重校验工具（修复 P1-03）

export type ConditionFieldKind =
  | "voltage"
  | "current"
  | "resistance_kohm"
  | "inductance_uh"
  | "temp"
  | "enum";

const FIELD_META: Record<string, { kind: ConditionFieldKind; label: string }> = {
  design_vin_max: { kind: "voltage", label: "Design_Vin_Max" },
  design_vin_min: { kind: "voltage", label: "Design_Vin_Min" },
  vout_target: { kind: "voltage", label: "Vout_Target" },
  iload_a: { kind: "current", label: "Iload_A" },
  rtop_kohm: { kind: "resistance_kohm", label: "Rtop_kohm" },
  rbot_kohm: { kind: "resistance_kohm", label: "Rbot_kohm" },
  inductor_uh: { kind: "inductance_uh", label: "Inductor_uH" },
  tamb_c: { kind: "temp", label: "Tamb_C" },
  mcu_io_v: { kind: "voltage", label: "MCU_IO_V" },
  vin_mode: { kind: "enum", label: "vin_mode" },
  cout_type: { kind: "enum", label: "Cout_Type" },
  en_net: { kind: "enum", label: "EN_Net" },
};

const ERROR_TOKEN_TO_FIELD: Array<{ tokens: string[]; fieldKey: string }> = [
  { tokens: ["Quantity", "数量"], fieldKey: "__qty__" },
  { tokens: ["波动输入模式", "Design_Vin_Min", "最低输入电压", "design_vin_min"], fieldKey: "design_vin_min" },
  { tokens: ["Design_Vin_Max", "最高输入电压", "design_vin_max"], fieldKey: "design_vin_max" },
  { tokens: ["Vout_Target", "目标输出电压", "vout_target"], fieldKey: "vout_target" },
  { tokens: ["Iload_A", "负载电流", "iload_a"], fieldKey: "iload_a" },
  { tokens: ["Rtop_kohm", "反馈上分压电阻", "rtop_kohm"], fieldKey: "rtop_kohm" },
  { tokens: ["Rbot_kohm", "反馈下分压电阻", "rbot_kohm"], fieldKey: "rbot_kohm" },
  { tokens: ["Inductor_uH", "功率电感", "inductor_uh"], fieldKey: "inductor_uh" },
  { tokens: ["Tamb_C", "环境温度", "tamb_c"], fieldKey: "tamb_c" },
  { tokens: ["MCU_IO_V", "逻辑电平", "mcu_io_v"], fieldKey: "mcu_io_v" },
  { tokens: ["vin_mode", "输入电压模式"], fieldKey: "vin_mode" },
  { tokens: ["Cout_Type", "输出电容类型", "cout_type"], fieldKey: "cout_type" },
  { tokens: ["EN_Net", "使能连接网络", "en_net"], fieldKey: "en_net" },
];

export function inferErrorFieldKey(errorMsg: string): string {
  const msg = String(errorMsg || "");
  for (const rule of ERROR_TOKEN_TO_FIELD) {
    if (rule.tokens.some((tok) => msg.includes(tok))) {
      return rule.fieldKey;
    }
  }
  return "__unknown__";
}

export function hasQuantityError(errors: string[] | undefined): boolean {
  return (errors ?? []).some((e) => inferErrorFieldKey(e) === "__qty__");
}

function parseUnitFloat(
  raw: string | number | null | undefined,
  kind: ConditionFieldKind,
  label: string,
  errors: string[]
): number | null {
  if (raw === null || raw === undefined) return null;
  const s = String(raw).trim();
  if (s === "" || s === "-") return null;

  if (/^[+-]?(?:inf|infinity|nan)$/i.test(s)) {
    errors.push(`字段 ${label}='${s}' 非法（禁止无穷大或 NaN）`);
    return null;
  }

  const m = s.match(/^([+-]?\d+(?:\.\d+)?(?:[eE][+-]?\d+)?)\s*([a-zA-ZµμΩ°/]*)$/);
  if (!m) {
    errors.push(`字段 ${label}='${s}' 格式无法解析`);
    return null;
  }

  const val = Number(m[1]);
  if (!Number.isFinite(val)) {
    errors.push(`字段 ${label}='${s}' 数值非法`);
    return null;
  }

  const ul = m[2]
    .trim()
    .replace(/μ/g, "u")
    .replace(/µ/g, "u")
    .replace(/Ω/g, "ohm")
    .replace(/°/g, "")
    .toLowerCase();

  if (kind === "voltage") {
    if (ul === "" || ul === "v") return val;
    if (ul === "mv") return val / 1000.0;
    errors.push(`字段 ${label}='${s}' 单位不支持（电压仅支持 V / mV）`);
    return null;
  }
  if (kind === "current") {
    if (ul === "" || ul === "a") return val;
    if (ul === "ma") return val / 1000.0;
    if (ul === "ua") return val / 1_000_000.0;
    errors.push(`字段 ${label}='${s}' 单位不支持（电流仅支持 A / mA / µA）`);
    return null;
  }
  if (kind === "resistance_kohm") {
    if (ul === "" || ul === "k" || ul === "kohm") return val;
    if (ul === "ohm" || ul === "r") return val / 1000.0;
    if (ul === "m" || ul === "mohm") return val * 1000.0;
    errors.push(`字段 ${label}='${s}' 单位不支持（电阻仅支持 kΩ / Ω / MΩ）`);
    return null;
  }
  if (kind === "inductance_uh") {
    if (ul === "" || ul === "uh") return val;
    if (ul === "mh") return val * 1000.0;
    if (ul === "nh") return val / 1000.0;
    errors.push(`字段 ${label}='${s}' 单位不支持（电感仅支持 µH / mH / nH）`);
    return null;
  }
  if (kind === "temp") {
    if (ul === "" || ul === "c") return val;
    errors.push(`字段 ${label}='${s}' 单位不支持（温度仅支持 °C）`);
    return null;
  }
  return val;
}

const VALID_VIN_MODE = new Set(["fixed", "range", "固定", "固定电压", "波动", "范围", "宽压"]);
const VALID_COUT_TYPE = new Set(["MLCC", "ELEC", "TANT", "陶瓷", "MLCC陶瓷", "电解", "铝电解", "钽电容"]);
const VALID_EN_NET = new Set(["VIN", "MCU", "GND", "FLOAT", "悬空", "高电平", "接VIN", "接GND"]);

function normalizeVinMode(raw: string | number | null | undefined): { value: string; error?: string } {
  if (raw === null || raw === undefined || String(raw).trim() === "") {
    return { value: "fixed" };
  }
  const s = String(raw).trim();
  const sl = s.toLowerCase();
  if (sl === "fixed" || s === "固定" || s === "固定电压") return { value: "fixed" };
  if (sl === "range" || s === "波动" || s === "范围" || s === "宽压") return { value: "range" };
  if (!VALID_VIN_MODE.has(s) && !VALID_VIN_MODE.has(sl)) {
    return { value: sl, error: `输入电压模式 vin_mode='${s}' 不支持（仅支持 fixed / range）` };
  }
  return { value: sl };
}

/**
 * 编辑某个工况字段后，清除该字段（及联动电压区间字段）的历史旧错误，
 * 并基于当前 subcircuit 重新校验相关字段，保留其他未修改字段的错误。
 */
export function revalidateConditionErrors(
  existingErrors: string[] | undefined,
  subcircuit: Record<string, string | number | null>,
  changedKey: string
): string[] {
  const vinGroup = new Set(["design_vin_max", "design_vin_min", "vin_mode"]);
  const keysToRevalidate = vinGroup.has(changedKey)
    ? ["design_vin_max", "design_vin_min", "vin_mode"]
    : [changedKey];
  const revalidateSet = new Set(keysToRevalidate);

  // 保留不属于本次重校验字段组的其他错误（例如数量错误、其他字段的单位错误）
  const preserved = (existingErrors ?? []).filter((err) => {
    const owner = inferErrorFieldKey(err);
    return !revalidateSet.has(owner);
  });

  const freshErrors: string[] = [];

  if (vinGroup.has(changedKey)) {
    const vinMax = parseUnitFloat(subcircuit.design_vin_max, "voltage", "Design_Vin_Max", freshErrors);
    const vinMin = parseUnitFloat(subcircuit.design_vin_min, "voltage", "Design_Vin_Min", freshErrors);
    if (vinMax !== null && vinMax <= 0) {
      freshErrors.push(`最高输入电压 Design_Vin_Max(${vinMax}V) 必须大于 0V`);
    }
    if (vinMin !== null && vinMin <= 0) {
      freshErrors.push(`最低输入电压 Design_Vin_Min(${vinMin}V) 必须大于 0V`);
    }
    if (vinMax !== null && vinMin !== null && vinMin > vinMax) {
      freshErrors.push(`最低输入电压 Design_Vin_Min(${vinMin}V) 不能大于最高输入电压 Design_Vin_Max(${vinMax}V)`);
    }
    const vm = normalizeVinMode(subcircuit.vin_mode);
    if (vm.error) {
      freshErrors.push(vm.error);
    } else if (vm.value === "range" && vinMin === null) {
      // 仅在原错误中已有 range 下限报错或当前明确切到 range 且用户尝试提交时由缺失必填/条件校验拦截
      const hadRangeErr = (existingErrors ?? []).some((e) => e.includes("波动输入模式"));
      if (hadRangeErr) {
        freshErrors.push("波动输入模式 (vin_mode=range) 必须填写最低输入电压 Design_Vin_Min，禁止以最高电压替代低压边界");
      }
    }
  } else {
    const meta = FIELD_META[changedKey];
    if (meta) {
      const rawVal = subcircuit[changedKey];
      if (meta.kind === "enum") {
        const s = rawVal === null || rawVal === undefined ? "" : String(rawVal).trim();
        if (s !== "") {
          const su = s.toUpperCase();
          if (changedKey === "cout_type" && !VALID_COUT_TYPE.has(su) && !VALID_COUT_TYPE.has(s)) {
            freshErrors.push(`输出电容类型 Cout_Type='${s}' 不支持`);
          } else if (changedKey === "en_net" && !VALID_EN_NET.has(su) && !VALID_EN_NET.has(s)) {
            freshErrors.push(`使能连接网络 EN_Net='${s}' 不支持`);
          }
        }
      } else {
        const num = parseUnitFloat(rawVal, meta.kind, meta.label, freshErrors);
        if (num !== null) {
          if (changedKey === "vout_target" && num <= 0) {
            freshErrors.push(`目标输出电压 Vout_Target(${num}V) 必须大于 0V`);
          } else if (changedKey === "iload_a" && num < 0) {
            freshErrors.push(`负载电流 Iload_A(${num}A) 不能为负数`);
          } else if (changedKey === "rtop_kohm" && num < 0) {
            freshErrors.push(`反馈上分压电阻 Rtop_kohm(${num}kΩ) 不能为负数`);
          } else if (changedKey === "rbot_kohm" && num <= 0) {
            freshErrors.push(`反馈下分压电阻 Rbot_kohm(${num}kΩ) 必须大于 0`);
          } else if (changedKey === "inductor_uh" && num <= 0) {
            freshErrors.push(`功率电感 Inductor_uH(${num}µH) 必须大于 0`);
          } else if (changedKey === "mcu_io_v" && num <= 0) {
            freshErrors.push(`逻辑电平 MCU_IO_V(${num}V) 必须大于 0V`);
          }
        }
      }
    }
  }

  return [...preserved, ...freshErrors];
}
