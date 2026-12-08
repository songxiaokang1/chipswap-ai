# CA-ZDSA（局部电路拓扑感知四阶零差错替代选型算法）实现架构与技术审查报告

> **项目名称**：芯替智审 · ChipSwap AI（第十一届华为ICT大赛中国创新赛 · 赛题1）  
> **审查版本**：`v2.0.0 (CA-ZDSA)`  
> **文档用途**：供外部独立大模型 / 硬件与算法专家进行架构评审、物理公式核验、边界漏洞挖掘（Red-Teaming）与优化建议。  
> **源码快照目录**：`./code_snapshot/`

---

## 一、 设计目标与核心问题定义

传统芯片替代工具或通用大模型存在两大致命缺陷：
1. **忽略原理图上下文耦合**：仅比对单颗器件的参数表与 Pin-to-Pin 引脚名，极易忽略反馈基准电压 $V_{ref}$ 变化导致输出电压飙升/骤降、使能脚极性反转导致不开机、`EN` 直连高压母线击穿引脚、低 ESR 陶瓷电容导致 LDO 自激、小封装热阻过大导致满载热关断等工程事故。
2. **经济性与改板代价失衡**：盲目推荐最低价芯片往往伴随改 PCB 封装或大量外围阻容调整，对已量产板而言改板/钢网/认证成本远高于单颗芯片差价。

**CA-ZDSA 算法目标**：在**保证国产替代与经济降本**的同时，通过**局部电路子图物理方程硬约束检验（CSP）+ 原理图最小改动分级（L0/L1/L2）+ 自动 ECO 补丁合成 + 双模式多目标效用排序**，守住“换料后原理图不出错”的工程底线。

---

## 二、 四阶算法架构与数学模型

```mermaid
flowchart TD
    A["输入：BOM / 增强网表子图 G(U_i)"] --> B["Stage 1：1-Hop 局部电路子图特征提取"]
    B --> C["Stage 2：五维硬性物理方程检验 (Hard CSP)"]
    C -->|"违背不可修复安全底线"| R["🔴 RED 硬阻断（禁止替换）"]
    C -->|"通过安全底线"| D["Stage 3：原理图改动代价分级 (L0/L1/L2) + E96 ECO 补丁合成"]
    D --> E["Stage 4：双模式多目标效用函数排序 (zero_mod / max_saving)"]
    E --> F["输出：最优国产料 + 五维验算明细 + ECO 清单 + PDF 页码溯源"]
```

### Stage 1：1-Hop 局部电路子图建模
对 BOM 中每个待替换芯片 $U_i$，提取其一跳电气邻域参数向量：
$$\Phi(U_i) = \left(V_{bus,max},\ V_{target},\ I_{load},\ T_{amb},\ R_{top},\ R_{bot},\ L,\ C_{out\_type},\ \text{EN\_Net},\ V_{MCU\_IO}\right)$$
- 实现位置：`code_snapshot/compatibility_engine.py` → `parse_bom_bytes()`（向下兼容仅含 `MPN/Quantity` 的极简立创 EDA / KiCad BOM）。

### Stage 2：五维硬性物理方程检验（Hard CSP）
实现位置：`code_snapshot/ca_zdsa_engine.py` → `run_ca_zdsa_verification()` + `code_snapshot/compatibility_engine.py` → `evaluate_pair()`。

| 维度 | 物理方程 / 工程判据 | 触发动作与分级 |
| :--- | :--- | :--- |
| **1. 控制极性与引脚耐压** | 核查 `EN_Net` 与 `en_active_high` 一致性；核查 $V_{EN} \le V_{EN,max}^{(cand)}$ | `EN_Net=VIN` 且 $V_{bus} > V_{EN,max}$ → **🔴 RED（击穿阻断）**<br>`EN_Net=GND` 且候选为高电平有效 → **🟡 YELLOW + L2 改线 ECO** |
| **2. 反馈分压闭环与 E96 反解** | $V_{out}' = V_{ref}^{(cand)}\left(1 + \frac{R_{top}}{R_{bot}}\right)$，若 $\left|\frac{V_{out}'-V_{target}}{V_{target}}\right| > 2\%$，保持 $R_{bot}$ 不变反解 $R_{top}^* = R_{bot}\left(\frac{V_{target}}{V_{ref}^{(cand)}} - 1\right)$ 并匹配 EIA E96 (1%) 标准阻值 | 误差 $\le 2\%$ → **🟢 GREEN**<br>误差 $> 2\%$ → **🟡 YELLOW + L1 换电阻 ECO（自动输出标准阻值与校准后误差）** |
| **3. LC 电感纹波与电容 ESR** | DC-DC：$\Delta I_L = \frac{V_{out}(1 - V_{out}/V_{bus})}{L \cdot f_{sw}^{(cand)}}$，$I_{peak} = I_{load} + \frac{\Delta I_L}{2} \le 1.25 I_{out,max}$<br>LDO：校验 `Cout_Type=MLCC` 是否满足 `cout_mlcc_ok` | 峰值电流偏高或纯 MLCC 存在低 ESR 自激风险 → **🟡 YELLOW + L1 外围调整 ECO** |
| **4. 跨芯片数字逻辑噪声容限** | 保守估算 $V_{OH,min} = 0.85 \cdot V_{MCU\_IO}$，校验 $NM_H = V_{OH,min} - V_{IH,min}^{(cand)}$ | $NM_H < 0$ → **🔴 RED（通信失配）**<br>$0 \le NM_H < 0.4\text{V}$ → **🟡 YELLOW**<br>$NM_H \ge 0.4\text{V}$ → **🟢 GREEN** |
| **5. 热力学结温降额（SOA）** | LDO：$P_D = (V_{bus} - V_{out}) I_{load}$；DC-DC：$P_D = V_{out} I_{load} (\frac{1}{\eta} - 1)$（$\eta=0.88$）<br>结温：$T_J = T_{amb} + P_D \cdot R_{\theta JA}^{(cand)}$ | $T_J > T_{J,max}$ → **🔴 RED（过温烧毁阻断）**<br>$0.85 T_{J,max} < T_J \le T_{J,max}$ → **🟡 YELLOW（散热警告）**<br>$T_J \le 0.85 T_{J,max}$ → **🟢 GREEN** |

*(此外，在单颗规格层同步校验封装、`Pin-to-Pin` 引脚角色同构、`Vin_max` / `Vin_min` / `Vout` / `Iout_max` 包络，且所有规格均绑定 RDS 中的 `page_number` 与 `evidence_snippet`，实现 100% 原文页码溯源。)*

### Stage 3：原理图改动代价分级（Modification Cost）与 ECO 合成
- **L0 (`L0_DROP_IN`, $M = 0.00$)**：同封装、同引脚、同极性、同 $V_{ref}$，原理图与 PCB 零改动。
- **L1 (`L1_PASSIVE_TWEAK`, $M = 0.25$)**：同封装同连线，仅需更换 1~2 颗外围阻容值（自动输出 E96 阻值补丁）。
- **L2 (`L2_SCHEMATIC_MOD`, $M = 0.65$)**：需改动原理图连线（如 EN 上下拉）或重新绘制 PCB 封装。

### Stage 4：双模式多目标效用函数排序
设单颗降本率 $E_{cost} = \max\left(0, \frac{P_{orig} - P_{cand}}{P_{orig}}\right)$、国产自主可控分 $D_{dom} = 1.0$、热安全裕度分 $S_{margin} = \text{clip}\left(\frac{T_{J,max} - T_J}{T_{J,max} - T_{amb}}, 0, 1\right)$：

- **量产板 · 零改板安全直替模式 (`zero_mod`)**：
  $$S_{zero} = 100 \times (0.30 E_{cost} + 0.20 D_{dom} + 0.20 S_{margin} - 0.85 M)$$
  且排序硬约束：`status`（GREEN 优先） → `mod_level` 升序 → $S_{zero}$ 降序；对 `L2` 改封装料默认**保留原厂不强行采纳**。
- **新研板 · 极致降本 + 自动 ECO 模式 (`max_saving`)**：
  $$S_{max} = 100 \times (0.55 E_{cost} + 0.20 D_{dom} + 0.15 S_{margin} - 0.18 M)$$
  在排除 `RED` 硬阻断后的可行集内，直接按 $S_{max}$ 降序优选，并附带完整原理图联动 ECO 清单。

---

## 三、 核心代码实现索引

| 文件路径（快照目录） | 核心函数 / 类 | 职责说明 |
| :--- | :--- | :--- |
| `code_snapshot/ca_zdsa_engine.py` | `nearest_e96_kohm()` | EIA E96 (1%) 标准阻值匹配器 |
| `code_snapshot/ca_zdsa_engine.py` | `run_ca_zdsa_verification()` | 五维物理耦合方程校验、ECO 补丁合成、双模式效用打分 |
| `code_snapshot/compatibility_engine.py` | `parse_bom_bytes()` | CSV/XLSX 标准 BOM 及局部子图增强列解析 |
| `code_snapshot/compatibility_engine.py` | `evaluate_pair()` | 单颗包络校验 + 调用 CA-ZDSA + 缓存读写 + 建议生成 |
| `code_snapshot/compatibility_engine.py` | `_rank_candidates()`, `audit_bom()` | 双模式候选排序、L2 保护机制、整板降本与 ECO 汇总 |
| `code_snapshot/seed_data.py` | `SEED_COMPONENTS`, `DEMO_BOM_CSV` | 17 颗耦合参数芯片库与带局部子图参数的工业控制板演示 BOM |
| `code_snapshot/benchmark.py` | `BENCHMARK_CASES`, `run_benchmark()` | 12 项五维防错用例与双模式决策自动化基准测试 |

---

## 四、 已知局限与重点待审查风险（供审查模型深度 Red-Teaming）

为帮助外部模型高效发现真正有价值的改进点，以下主动列出当前 v2.0 版本的已知工程简化与潜在漏洞：
1. **功耗模型简化**：DC-DC 功耗当前采用固定效率常数 $\eta = 0.88$ 估算，未考虑轻载 PFM/PWM 效率曲线差异、导通电阻 $R_{DS(on)}$ 与开关损耗随 $f_{sw}$ 的变化；运放/接口/MCU 等通用 IC 的功耗估算仅用了粗略截断 `vin_bus * min(iload, 0.015)`。
2. **输入仍依赖增强 BOM 而非原生网表解析**：当前 1-Hop 子图通过 BOM 扩展列（`Rtop_kohm`, `EN_Net` 等）输入，尚未直接编写 KiCad `.net` / 立创 EDA JSON 原理图文件的图拓扑自动提取器。
3. **动态环路稳定性未建模**：对 DC-DC 仅校验了电感纹波与峰值电流，尚未校验前馈电容 $C_{ff}$、环路穿越频率 $f_c$、相位裕度（Type II/III 补偿网络）以及输出电容容值引起的 LC 双极点偏移。
4. **分压电阻反解的边界约束**：反解 $R_{top}^*$ 时固定了 $R_{bot}$ 不变，未校验 $R_{top}^*$ 是否超过芯片 FB 引脚输入偏置电流允许的最大阻抗上限（如 $R_{top} > 200\text{k}\Omega$ 易引入温漂与噪声）。
5. **多目标效用函数权重**：$S_{zero}$ 与 $S_{max}$ 中的权重系数（`0.30/0.55/0.85` 等）为经验设定，未做帕累托前沿（Pareto Frontier）支配检验或权重敏感性分析；且在 `zero_mod` 模式下若某颗料只有 L1 候选时，当前逻辑允许采纳 L1 并计入降本，是否应更严格（仅允许 L0）值得商榷。
6. **逻辑电平校验缺低电平与 5V 耐受维度**：当前仅校验了高电平噪声容限 $NM_H = V_{OH,min} - V_{IH,min}$，未校验低电平容限 $NM_L = V_{IL,max} - V_{OL,max}$ 及 3.3V MCU 接收 5V 器件 `RO` 输出时的 `5V-Tolerant` 倒灌保护。

---

## 五、 推荐直接发给其他审查模型的 Prompt

> 请作为资深硬件系统架构师 + 算法评审专家，阅读本文件夹中的 `01_CA-ZDSA算法实现架构与技术审查报告.md`、`02_测试矩阵与评测复现说明.md` 以及 `code_snapshot/` 中的全部 Python 源码与测试文件，从以下 5 个维度进行严格审查与挑刺：
> 1. **电路物理严谨性**：指出五维方程中可能漏掉的真实烧板/失效边界条件（如反馈阻抗上限、环路稳定、5V 耐受、热阻降额等）及公式修正建议；
> 2. **算法决策逻辑**：审查 `ca_zdsa_engine.py` 和 `compatibility_engine.py` 的状态升级、排序权重和 `zero_mod` 保护逻辑是否存在逻辑漏洞或边缘 Case 反例；
> 3. **代码工程质量**：找出潜在 Bug、数值除零/空值异常、缓存键碰撞风险或可维护性问题；
> 4. **评测集充分性**：针对 `benchmark.py` 补充 5~8 个更刁钻的对抗测试用例（Adversarial Cases）；
> 5. **优先级排序**：按“投入产出比（竞赛答辩加分 vs 2 周内可落地）”给出 Top 3 必改项。
