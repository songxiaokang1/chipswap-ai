# 芯替智审 · ChipSwap AI

> 第十一届华为ICT大赛中国创新赛（赛题1：基于华为云产品打造 AI 创新应用）参赛作品  
> **BOM / 电路原理图审查 + 国产芯片替代选型与 Datasheet 原文溯源智能平台**

## 核心技术亮点
1. **多模态 PDF 芯片手册自动化解析与页码溯源流水线**：先通过版面/关键词扫描定位 `Absolute Maximum Ratings`、`Recommended Operating Conditions`、`Pin Configuration` 等核心页码（节省 80%+ Token），再结合华为云 MaaS 多模态能力抽取结构化电气参数与引脚定义入库 RDS，每条参数强制绑定**原文页码与高亮坐标**，彻底消除大模型在硬件参数上的幻觉问题。
2. **确定性红绿灯兼容性审查引擎**：基于 RDS 结构化芯片库，对封装、Pin-to-Pin 引脚、极限耐压、电流、温度与速率执行确定性包络核查，输出 🟢绿灯（直接 Pin-to-Pin 替代）/ 🟡黄灯（需外围或封装微调）/ 🔴红灯（致命耐压或引脚冲突阻断），并结合华为云 MaaS 生成工程改板建议。
3. **华为云 RDS + Redis + CodeArts Skills 全链路落地**：
   - **RDS (MySQL / PostgreSQL)**：4 张核心表存储芯片主数据、带页码溯源的电气参数、引脚定义与历史 BOM 审查记录。
   - **Redis**：缓存高频料号参数与替代对比结果，降低 MaaS Token 消耗与查询延迟。
   - **CodeArts 代码智能体 + `auto-deploy` Skills**：实现从代码生成、问题修复到华为云 ECS 一键部署与健康检查闭环。

## 快速本地运行（零外部依赖，30 秒启动）
```bash
python -m venv .venv
# Windows:
.venv\Scripts\activate
pip install -r requirements.txt
uvicorn backend.main:app --host 0.0.0.0 --port 8000
```
打开浏览器访问：`http://127.0.0.1:8000`（API 文档：`http://127.0.0.1:8000/docs`）。

## 华为云生产/演示部署（RDS + Redis + MaaS）
复制 `.env.example` 为 `.env`（或通过 `auto-deploy` 的 `--env-file` 安全注入），填入：
- `DATABASE_URL`：华为云 RDS MySQL/PostgreSQL 连接串
- `REDIS_URL`：华为云 DCS Redis 连接串
- `MAAS_BASE_URL` / `MAAS_API_KEY`：华为云 ModelArts Studio (MaaS) 凭据

在华为云码道 CodeArts 代码智能体中执行：
```text
使用 auto-deploy skill，把当前 Web 应用部署到华为云 ECS。
应用名 chipswap-ai，区域 cn-north-4，端口 8000，通过 --env-file 注入云服务配置，部署后执行 /health 健康检查。
```

## 运行量化评测（复现文档指标）
```bash
python eval/benchmark.py
```
