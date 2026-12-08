# 芯替智审 · ChipSwap AI

> 第十一届华为ICT大赛中国创新赛（赛题1：基于华为云产品打造 AI 创新应用）参赛作品  
> **三步式人机协同国产芯片替代预审平台（CA-ZDSA 确定性物理防错 + Datasheet 原文高亮溯源 + 华为云 MaaS / RDS / Redis）**

## 核心架构与设计哲学
**AI 只负责粗筛与参数预填（提效并标注置信度），工程师做工况与封装偏好确认（人机闸门），CA-ZDSA 公式引擎执行 100% 确定性静态物理硬拦截，并诚实输出动态/仿真待实测清单（知边界、不越权）。**

1. **三步式人机协同工作流（v3.0）**
   - **Step 1 双入口预填**：支持「单颗精准选型」（按品类动态加载必填工况 Schema：`GET /api/workflow/condition-schema`）与「图档 / BOM 智能粗筛」（自动过滤 R/C/L/J/D 等无源器件、标注字段置信度与缺失必填项、支持多页 PDF 页码选择与离线优雅降级：`POST /api/workflow/prescreen`）。
   - **Step 2 工况与自由封装偏好确认**：支持 `严格同封装` / `紧凑贴片` / `易焊接` / `自由多选` / `不限` 五种封装策略、`偏好加权` 与 `硬过滤` 双模式，以及 `L0 零改板` / `L1 改阻容` / `L2 改封装` 三级改板容忍度。封装偏好与底层物理缓存严格隔离，**绝不覆盖或洗白任何 `RED` 硬阻断**。
   - **Step 3 确定性预审与证据交付**（`POST /api/workflow/audit-confirmed`）：输出 CA-ZDSA 五维物理耦合验算、Pin-to-Pin 引脚核查、E96(1%) 最坏容差复验 ECO 补丁、Datasheet 页码高亮溯源图、动态特性与仿真待实测清单，以及双 Sheet Excel 报告（`GET /api/bom/export/{audit_id}`）。
2. **四道元器件入库防错闸门 + PDF 原文语义关联反查**
   - 核验参数物理单调性、引脚完整性、PDF 原文句段与参数语义上下文关联，杜绝大模型参数幻觉。
3. **生产级安全加固**
   - HttpOnly HMAC 签名会话 Cookie、BOLA/IDOR 报告对象级授权、SQL 通配符转义、严格整数数量解析、滑动窗口速率限制（429）、Excel 防公式注入、`APP_ENV=prod` 启动强密钥与 CORS 白名单门禁。

---

## 快速本地运行（零外部云依赖，30 秒跑通）

仓库已内置预构建前端产物 `frontend/dist/` 与 20 款已核验预置芯片库，本地无需 Node 或云凭据即可直接启动：

```powershell
# 1. 创建并激活 Python 虚拟环境
python -m venv .venv
.\.venv\Scripts\activate        # Linux/macOS: source .venv/bin/activate

# 2. 安装后端依赖
pip install -r requirements.txt

# 3. 启动本地服务（默认 SQLite + 内存缓存 + 离线确定性引擎）
python -m uvicorn backend.main:app --host 127.0.0.1 --port 8000
```

打开浏览器访问：
- **三栏磨砂玻璃工作台**：`http://127.0.0.1:8000/`
- **OpenAPI / Swagger 文档**：`http://127.0.0.1:8000/docs`
- **健康检查**：`http://127.0.0.1:8000/health`

### 前端二次开发与构建（可选，修改 React 界面时使用）
```powershell
cd frontend
npm install
npm run dev      # 本地热更新开发（端口 5173，自动代理 /api 与 /health 到 8000）
npm run build    # TypeScript 检查 + Vite 生产打包输出至 frontend/dist/
```

---

## 运行全量自动化测试（3 套套件 100% PASS）

```powershell
python eval/benchmark.py          # 13 项物理防错基准 + 10 项 Red-Team P0/P1 反例对抗
python eval/security_test.py      # 9 项安全专项回归（BOLA、鉴权、XSS、限流、防公式注入）
python eval/test_workflow_v3.py   # 8 项三步式工作流与静态审查加固回归
```

---

## 华为云生产部署（ECS + RDS + Redis + MaaS）

1. 复制 `.env.example` 为 `.env`（切勿提交到 Git），配置：
   - `APP_ENV=prod`、`COOKIE_SECURE=true`
   - 强随机 `SESSION_SECRET` 与 `ENGINEER_API_KEY`
   - `CORS_ORIGINS=https://你的公网域名`
   - `DATABASE_URL`（华为云 RDS MySQL/PostgreSQL）
   - `REDIS_URL`（华为云 DCS Redis）
   - `MAAS_BASE_URL` / `MAAS_API_KEY`（华为云 ModelArts Studio MaaS）
2. 建议前置 Nginx 开启 HTTPS 反向代理至 `127.0.0.1:8000`，部署后访问 `/health` 确认 `database_mode`、`cache` 与 `maas_enabled` 状态正常。
