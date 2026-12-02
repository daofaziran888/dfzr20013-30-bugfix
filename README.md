# 婚庆策划执行平台

策划师、新人、供应商三方协作完成婚礼方案的提案设计、预算审核、流程编排和现场执行调度，确保每个环节按时落地。

界面使用 Vue 3 + Vite + TypeScript，服务使用 FastAPI（Python）。
两边各自独立启动，前端 dev server 已关掉自动打开页面，启动后按终端打印的地址手工打开。

## 目录结构

```text
.
├── frontend/                 Vue 3 + Vite + TypeScript 前端
│   ├── src/views/WorkbenchView.vue|tsx  全部模块共享工作台
│   ├── src/data/modules.ts              18个业务模块配置
│   ├── src/api/              统一请求封装
│   └── vite.config.ts        dev server 配置（open: false）
├── backend/                  FastAPI（Python） 后端
│   ├── app/routers/resource.py  通用查询/导出/登记/动作接口
│   ├── app/services/<key>.py    每个模块独立领域逻辑
│   ├── app/services/base.py     共享服务骨架
│   └── app/store.py          内存数据仓库与示例数据
├── .gitignore
└── docker-compose.yml
```

## 启动

### 后端

```bash
cd backend
python3 -m venv .venv && .venv/bin/pip install -r requirements.txt
./run.sh
```

健康检查：`curl http://127.0.0.1:8000/api/health`

### 前端

```bash
cd frontend
npm ci
npm run dev
```

前端默认监听 `http://127.0.0.1:5173/`，dev server 不会自动打开浏览器，
需要自己访问。`/api` 由 vite 代理到后端 `http://127.0.0.1:8000`。

## 业务模块

| 模块 | 目录 | 业务对象 | 主要字段 |
| --- | --- | --- | --- |
| 婚礼方案 | `proposal` | 方案书 | 婚礼主题、场地类型、宾客规模 |
| 场地面审 | `venue` | 场地记录 | 场地名称、可用档期、容纳人数 |
| 供应商报价 | `vendor_quote` | 报价单 | 供应商名称、服务品类、单价明细 |
| 流程彩排 | `runway` | 彩排记录 | 彩排日期、参与人员、环节时长 |
| 费用管控 | `cost_control` | 支出记录 | 费用项目、预算额度、实际支出 |
| 宾客名册 | `guest_list` | 宾客信息 | 宾客姓名、关系分类、席位安排 |
| 仪式流程 | `ceremony_flow` | 流程环节 | 环节名称、预定时间、负责人选 |
| 餐饮桌次 | `catering` | 宴席方案 | 菜单套餐、桌数安排、忌口清单 |
| 布置工程 | `decoration` | 布置方案 | 设计效果、材料清单、搭建日期 |
| 礼服试穿 | `dress_fitting` | 试穿记录 | 礼服款式、尺码修改、试穿日期 |
| 妆发造型 | `makeup` | 造型方案 | 化妆师、发型设计、试妆日期 |
| 摄影录像 | `photo_video` | 拍摄计划 | 摄影师、拍摄清单、取景地点 |
| 演出节目 | `entertainment` | 节目单 | 节目类型、表演时长、演员名单 |
| 婚车调度 | `transport` | 车辆安排 | 车辆型号、司机安排、接送路线 |
| 应急预案 | `emergency` | 应急方案 | 风险场景、备选方案、联系人 |
| 排期统筹 | `rehearsal_schedule` | 时间节点 | 任务名称、开始时间、截止时间 |
| 合同管理 | `contract` | 服务合同 | 签约方、服务内容、合同金额 |
| 善后收尾 | `post_wedding` | 收尾记录 | 归还事项、结算金额、完成日期 |

## 约定

- 全部模块共享`frontend/src/views/WorkbenchView.vue|tsx`和一套资源路由。
- 各模块的校验和状态流转位于对应的服务文件中。
- 列表接口统一返回 `{ items, total, page, size }`，动作接口统一返回 `{ ok, message }`。
- 状态流转只允许在 `app/services` 里改，路由层不做业务判断。

## 零元免单结算工作流（费用管控 ↔ 善后收尾）

费用管控的必填校验严格区分“未填支出”和“明确录入的零”：数字 `0`、`0.0`、字符串 `"0"`
都是有效实际支出（修复了基类 `values.get(field) or ""` 把数字 0 当空值、误报
“缺少实际支出”的缺陷）；只有 `null`、空串、纯空白才算缺失。

围绕“供应商更正茶歇为免单、旧 500 元付款回执未返回”的场景，新增了一条跨模块工作流
（业务逻辑全部在 `app/services/`，路由在 `app/routers/workflow.py`，前端入口是
费用管控 / 善后收尾工作台里的 `SettlementWorkflow.vue` 面板）：

- `POST /api/cost_control`：登记支出；零元条目保存 `供应商 / 免单依据 / 免单回执`。
  同一 `供应商 + 费用项目` 或同一 `免单回执编号` 的重复提交按幂等合并，只追加回执事件，
  不新增已结清行；`核销支出` 对缺少免单依据的零元条目拒绝核销，零元核销结果
  `触发付款=false`，同一供应商+项目只保留一笔最终核销结果。
- `POST /api/cost_control/free-receipt`：免单回执登记/重发专用入口（扁平或 `{values}` 包装均可）。
- `POST /api/payment`（兼容 `/api/payment_requests`）：登记旧付款请求，出生即
  `等待复核`，并自动创建一条财务独立待核事项（`verification` 台账）。
- `POST /api/payment/{id}/receipts`：发送回执，`回执结果` 取 `成功/已到账`
  （状态 `已到账`，实际支付=付款金额，待核差额=原额-免单核销额）或
  `未扣款`（状态 `未扣款`，实际支付=0，差额=0）；同编号回执重发幂等。
- `POST /api/post_wedding` 登记零元结清凭据（`结算金额=0`、`凭据类型=零元结清凭据`，
  用 `关联费用id/编号`、`关联付款id/编号` 关联实际交付与旧付款），再调用
  `POST /api/post_wedding/{id}/actions` `{"action":"完成结算"}`：
  当次关闭范围仅含茶歇交付验收、免单零元核销、零元凭据本身；旧付款仍为 `等待复核`，
  其待核事项不被关闭，响应 `entry.结算范围` / `entry.保留待核范围` 写明边界。
  也可用 `POST /api/post_wedding/zero-settlement` 一次编排。
- `POST /api/verification/{id}/confirm`（或通用动作 `/api/verification/{id}/actions`
  的 `确认差额`）：财务在回执到达后确认唯一差额结论，重复确认不产生新行。
- `GET /api/settlement/trace?供应商=&费用项目=`（或 `payment_id=`）：汇总最终核销、
  实际支付、待核差额、付款处理位置、零元凭据与财务结论。

验收顺序：先登记带免单回执的数字 0 茶歇 → 登记旧 500 元付款并留在等待复核 →
登记零元结清凭据并点击完成结算（核对关闭范围不含旧付款、待核事项仍在）→
分别在两套数据上送 `成功` 与 `未扣款` 回执 → 财务确认差额并通过轨迹接口核对。

