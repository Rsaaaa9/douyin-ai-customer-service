# 交接说明：青禾智服 · AI 客服工作台

> 给接手的人（或 Claude Code）看的一页纸。读完这页，再读 `README.md` 和代码。

## 一句话

一个**零依赖、可离线、可直接演示**的抖音电商客服 AI 演示项目：分流 → 意图 → 知识 → 多轮槽位 → 售后规则 → 转人工 → 日志归因 → 评估 → 周报，全部串在一个 iOS 风格的单页工作台里。

## 位置与运行

```
C:\Users\天才少年\Documents\deepseek-harness\default-workspace\douyin\bot
```

```bash
python bot.py --eval                 # 1200 条评估用例（当前 1200/1200）
python bot.py --ask "什么时候发货"     # 单问，打印思考过程
python bot.py --chat                 # 交互
python web.py                        # 网页 http://127.0.0.1:8765
```

Windows 也可双击 `启动网页版.bat` / `跑评估.bat` / `诊断.bat`。

Python：优先用随附解释器
`%USERPROFILE%\.dsh\dsh-runtimes\dsh-primary-runtime\dependencies\python\python.exe`（3.12）。

## 目录

```
bot/
├── bot.py              引擎：分流、意图、知识、槽位、售后、转人工、评估
├── store.py            日志落库、自动初判、人工标注、统计、演示数据合并
├── web.py              标准库 HTTP 服务 + JSON API
├── web/                前端：index.html / app.css / app.js
├── data/
│   ├── policy.json     分流规则（有序）+ 转人工关键词 + 应急布防
│   ├── faq.json        200 条 FAQ（标准问/相似问/多答案/时效）
│   ├── products.json   3 个 SKU 属性
│   ├── orders.json     5 个演示订单
│   ├── after_sales.json 售后流程节点
│   ├── cases.json      1200 条评估用例（含 category）
│   └── demo_turns.json 91 条只读演示日志
├── logs/
│   ├── turns.jsonl     真实对话 + 评估日志（append-only）
│   └── labels.json     人工标注（首次标注生成）
├── .claude/skills/     apple-design / mobile-native
└── *.bat               双击启动 / 跑评估 / 诊断
```

## 当前状态（已验证）

- `bot.py --eval`：**1200/1200 通过**（local 引擎）；`--engine llm` 无 Key 时降级，仍 1200/1200。
- 五个页面均返回 200；`/#logs`、`/#eval`、`/#report`、`/#kb` 可直接深链。
- 对话支持：订单号槽位、签收天数槽位、多意图、订单卡片、售后卡片、转人工上下文卡片、思考过程底页。
- 日志页支持：路由/归因/待标注筛选、搜索、期望 vs 实际、人工标注。
- 评估页支持：分类通过率、失败清单、一键重跑；失败会自动进入日志「待标注」。
- 周报页：接待占比、转人工率、有效会话率、满意度、7 日趋势、五类归因、转人工原因、评估分类通过率、周报四段。
- 演示数据：91 条只读日志；真实日志从空开始，可现场演示一条条累积。
- 转人工后会清空订单派生状态（订单号/状态/金额/签收天数），避免下一轮无关话题继续命中 R1；寒暄与道谢礼貌收尾，不占用人工。
- 包裹异常（WISMO）：已签收才用 4 选项澄清；少件/空包/破损/签收未收到只收证转人工；售后中/投诉直接转。
- 场景风格层：售前/售后/投诉/催发货/闲聊五种语气；聊天页显示场景标签，多轮槽位会沿用上一轮场景。
- 长难句：新增 200 条（C1001–C1200），专门压测 R1–R5 的优先级冲突；当前六类 1200/1200。

## 关键设计（改动前先理解）

1. **分流是有序规则，从上到下命中即止**：R1 售后中 → R2 48h 重复进线 → R3 夜间 → R4 高客单 → R5 兜底。改顺序会改变行为，必须重跑评估。
2. **政策类答案不让生成**：FAQ 固定答案 + `valid_to` 时效；过期自动改口"活动已结束"。
3. **售后是规则引擎**：定制商品直接拒；签收 ≤7 天可退；>7 天转人工；缺签收天数时追问（槽位 `days`）。
4. **订单号槽位**：物流/退款进度类问题缺订单号时先追问；用户说"算了/不用了"则结束追问，给自助指引；连续两次查不到也给自助指引，避免死循环。槽位等待期间，用户说"人工/投诉/12315"会立即终止追问并转人工，不会继续索要订单号。
5. **订单上下文**：对话里直接输入订单号时订单数据优先；场景面板已显式给状态/金额/天数时只补空缺，不覆盖手填值。转人工后清空订单派生状态，后续无关话题不再被 R1 劫持。
6. **包裹异常（WISMO）先澄清再分支**：「我的东西呢」先看订单状态；待发货答时效、运输中答物流、已签收才用 4 个选项澄清（没收到 / 签收没拿到 / 少件空包 / 破损错发）。少件、空包、破损、签收未收到只收证并转人工，不承诺补发/赔付；售后中、投诉/12315 直接转人工，不澄清。
7. **兜底**：含投诉/12315/曝光/差评/假货/赔偿/起诉/举报/工商/律师 → 转人工；"主播 + 说/送/承诺/答应/保证/赠"按口播承诺转；用户说"转人工/真人"直接转；"说了半天/没解决"按多轮未解决转。单纯提到"主播推荐"不自动触发。
8. **转人工带上下文**：原因、咨询内容、订单、商品、签收天数、包裹问题类型、48h 标签一起呈现。
9. **归因两道**：程序只自动判"知识过期 / 兜底未识别 / 该转未转 / 正常"，其余"待标注"，人工标注覆盖自动判断。
10. **评估也落库**：失败用例自动进"待标注"，带 expected 与 actual。
11. **场景风格层**：`detect_scene()` + `apply_scene_style()` 只包装回答，不改路由/政策/转人工；售前热情给选项、售后克制不承诺、投诉先共情、催发货给确定的流程时间、闲聊留记忆点。多轮最后只是订单号/天数/「算了」时沿用上一轮场景。
12. **长难句优先级**：200 条用例把多个诉求塞进一句，断言 `rule`；冲突顺序固定为 R1 → R2 → R3 → R4 → R5，夜间 R3 优先于高客单 R4。
13. **日志区分原话与信息**：`handoff` 会清空派生上下文，但会留下 `ctx_snapshot` 给日志展示；日志详情只把用户真正输入的句子放进「用户说了什么」，订单号/签收天数/订单状态放进「已知信息（系统带入）」。
14. **客服口吻与转化**：FAQ 回答走 `FAQ_TONE` 按分类加礼貌开头；场景层先共情再给下一步。禁止「我不做额外承诺」「客服无权直接改价」「需人工审批」这类推诿话术。售前/催发货/售后节点按 SKU 推荐搭配，只引用知识库已有活动，投诉场景不推销。

## 数据格式

- `policy.json`：`routing[] = {id, desc, when:{order_status_in|repeated_48h|night|amount_gt|product_type_in}, action, why}` + `handoff_keywords[]` + `keyword_groups[]` + `strategies[]`（WISMO 澄清策略，知识库展示）
- `faq.json`：`{id, category, standard, similar[], answer, answers[]?, valid_to?, key?}`（当前 200 条）
- `after_sales.json`：`flows[] = {id, name, trigger, tags[], nodes[{type, title, detail, yes?, no?, result?}]}`（含 AS4 包裹异常）
- `products.json`：`{sku, name, type, price, attrs{}, highlights[], accent[], initial}`
- `orders.json`：`{order_no, sku, item, amount, status, signed_days, logistics[], eta, refund}`
- `cases.json`：`{id, category, text|turns[], ctx{}, expect:{route, contains?, contains_all?, ask?, rule?, scene?}}`（当前 1200 条）

## 前端 API

| 方法 | 路径 | 作用 |
|---|---|---|
| GET | `/api/knowledge` | FAQ / 商品 / 分流 / 订单 / 售后流程 |
| GET | `/api/report` | 周报统计 |
| GET | `/api/logs?limit=250` | 日志（含演示数据） |
| GET | `/api/eval` | 最近一次评估结果 |
| POST | `/api/chat` | `{session_id, text, ctx}` |
| POST | `/api/session/ctx` | 更新场景 |
| POST | `/api/session/reset` | 新会话 |
| POST | `/api/label` | `{id, category, note}` |
| POST | `/api/eval` | 重跑评估并落库 |

## 已知限制（别在汇报里夸大）

- 意图是字面二元组匹配，同义改写会漏；`--engine llm` 是可选增强，需要自备 Key。
- 订单/物流/售后都是演示数据，没有真实渠道接入。
- 满意度是按归因比例估算的演示口径。
- 1200 条用例是自写的，不是线上 badcase。
- 网页版默认本地引擎，不依赖网络。

## 下一步（按优先级）

| 编号 | 任务 | 验收 |
|---|---|---|
| N1 | 意图从字面匹配升级为 embedding / LLM 分类，保留本地降级 | 同义改写用例通过率提升，评估不下降 |
| N2 | 售后方案继续扩流程（换货、少发、仅退款） | 每条流程含时效、幂等、失败路径 |
| N3 | 把线上 badcase 分层抽样进来，补成评估用例 | 用例库持续增长，分类通过率可追踪 |
| N4 | 接入真实渠道（抖店/飞鸽）做灰度 | 转人工率、有效会话率可观测 |

## 不要做的事

- **不要引入第三方依赖**（禁止 flask/fastapi/streamlit/pydantic 等），只用标准库。
- **不要把日志改成覆盖写**：`turns.jsonl` 必须 append-only。
- **不要删除或跳过评估用例**来"让测试变绿"。
- **不要重写整个前端**：小步改，改完跑 `--eval` 并看五个页面。
- 不要依赖 bash 语法（Windows 环境）。
