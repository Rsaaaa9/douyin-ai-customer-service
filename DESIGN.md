# 青禾智服 · 设计系统

> 目标：让一个网页客服工作台在桌面像 iPad 应用，在手机像原生 App。
> 方法：Apple HIG 的网页翻译，而不是"贴一个 iOS 皮肤"。

## 来源

本项目使用了 GitHub 上的两个 Claude Code skill，安装在本目录 `.claude/skills/`：

- [`emilkowalski/skills`](https://github.com/emilkowalski/skills) · `apple-design`
  - 响应、直接操作、可打断动画、弹簧、速度交接、材质与层级、光学排版、减弱动态。
- 同一仓库 · `mobile-native`
  - `100dvh`、安全区、16px 输入框、`touch-action`、`overscroll-behavior`、gummed hover、真实设备测试。

> 设计不是"加一层渐变"。凡是能落到规则上的，都写成规则。

---

## 1. 基础

### 字体

- 系统字体栈：`-apple-system, BlinkMacSystemFont, "SF Pro Display", "SF Pro Text", "PingFang SC", "Microsoft YaHei"`。
- 不加载外部字体：系统字体自带光学尺寸、字距表与中英文回退。
- 字号越大，字距越紧：
  - 大标题（30px）：`letter-spacing: -0.03em`，`line-height: 1.1`。
  - 卡片标题（14–17px）：`-0.01em`。
  - 正文（14–15px）：`0`。
  - 小字（10–11px）：轻微正字距，便于阅读。
- 正文行高 1.5–1.62；聊天气泡 1.62。

### 间距

- 8pt 体系：4 / 8 / 12 / 16 / 20 / 24 / 32。
- 页面：桌面 28px 左右，移动端 14–16px。
- 卡片内：14–18px。
- 组件之间：8–12px。

### 圆角

| Token | 值 | 用途 |
|---|---|---|
| `--radius-xs` | 8px | 小标签、选项 |
| `--radius-sm` | 12px | 按钮、输入框 |
| `--radius-md` | 16px | 列表卡片、统计块 |
| `--radius-lg` | 22px | 内容卡片、面板 |
| `--radius-xl` | 28px | 聊天主面板、App 外壳 |

### 颜色

- 使用 iOS 系统色：
  - 蓝 `#0A84FF`（主操作）、绿 `#34C759`（正常/在线）、橙 `#FF9F0A`（转人工/注意）、红 `#FF3B30`（风险/失败）、紫 `#AF52DE`（意图/特殊）、青 `#30B0C7`（品牌渐变）。
- 语义色都有浅色底：`--blue-soft` / `--green-soft` / `--orange-soft` / `--red-soft`。
- 文字层级：
  - `--label` 主文字
  - `--label-2` 次级（60%）
  - `--label-3` 三级（36%）
- 分隔线：`--separator` 发丝线，不用重边框。

### 材质与层级

- 侧栏、顶栏、聊天头部、底部 tab 使用半透明 + `backdrop-filter: blur(22–30px) saturate(180%)`。
- 浅色模式：`rgba(255,255,255,.68)`；深色模式：`rgba(22,22,24,.72)`。
- 内容卡片是实色 `--surface` + 发丝线 + 极轻阴影，不用重投影。
- 不在半透明材质上再叠半透明材质；文字放在实色或足够对比的层上。
- 弹层用底部 sheet + 遮罩；遮罩 `rgba(0,0,0,.3)` + 2px 模糊。

### 阴影

- 卡片：`0 1px 1px rgba(0,0,0,.03), 0 10px 30px rgba(0,0,0,.045)`。
- 浮层/弹窗：`0 12px 40px rgba(0,0,0,.16)`。
- 深色模式降低亮度、提高不透明度。

---

## 2. 动效

- 按压反馈在 `:active` 上，`transform: scale(.97)`，100–140ms `ease-out`；不等 `click`。
- 消息进入：`translateY(8px) + scale(.985) → 0`，360ms `cubic-bezier(.22,1,.36,1)`。
- 底部 sheet：`translateY(102%) → 0`，380ms `cubic-bezier(.32,.72,0,1)`；关闭沿同一路径回去。
- Sheet 支持抓手/标题区下拉关闭（Pointer Events，1:1 跟手，超过阈值或速度足够时关闭）；打开时焦点移入、Tab 焦点被限制在 sheet 内，关闭后恢复到触发按钮。
- 思考过程：垂直时间线 + 圆形节点 + 连接线；不做过度的逐条弹跳。
- 图表：面积图路径 + 渐变填充；不做无限循环动画。
- **可打断**：所有过渡使用 CSS transition / 单次 animation，不锁输入；弹层关闭期间仍可再次打开。
- `prefers-reduced-motion: reduce`：所有动画降到 0.001ms，保留透明度/颜色变化。
- `prefers-reduced-transparency: reduce`：去掉 blur，改为实色背景。
- `?still=1`：用于截图/打印，一次性关闭动画。

---

## 3. 组件规则

### 聊天

- 用户气泡：蓝渐变、白字、右对齐、右下角 7px 小圆角。
- 机器人气泡：浅灰、左对齐、左下角 7px 小圆角；追问用淡蓝底以区分。
- 气泡最大宽度：桌面 `min(76%, 560px)`，移动端 86%。
- 每条机器人回复下：`思考过程` 胶囊 + 时间；转人工时额外显示"已转人工"。
- 富卡片：
  - 订单卡：订单号（等宽字体）+ 状态胶囊 + 商品 + 最新物流时间线 + 次要按钮。
  - 售后卡：图标 + 标题 + 说明 + 主按钮 + "机器人只发起，不直接退款"。
  - 转人工卡：橙色渐变底 + 专员头像 + 预计等待 + 上下文列表。
- 输入区：圆角 24、聚焦时 3px 低透明度蓝环、16px 字号（iOS 不缩放）、`enterkeyhint=send`。

### 列表

- 日志：头像/来源 → 时间 + 路由 + 归因 + 来源标签 → 问题 → 答案/原因 → chevron。
- 评估：状态圆点（通过绿/失败红/未跑灰）→ 用例号 + 类别 + 期望路由 → 输入 → 期望 vs 实际。
- 列表卡片圆角 16，按压 `scale(.992)`。

### 统计

- 指标卡：图标 + 标签 + 30px 数字 + 状态提示；右上角一层极淡的色块。
- 趋势图：SVG 面积图，7 个点，点上方标数值，虚线网格；不依赖图表库。
- 归因条：96px 标签 + 条 + 数值；badcase 图不显示"正常/待标注"。
- 环形通过率：conic-gradient，外侧绿/橙，内侧白底。

### 知识库

- FAQ 卡：ID + 分类 + 时效/多答案标签 → 标准问 → 相似问 chips → 答案。
- 过期 FAQ：原答案删除线 + "引擎当前回复"红色说明，直接展示"时效"机制。
- 商品卡：渐变缩略块 + 名称/卖点 + 价格 + 双列属性 + 亮点标签。
- 售后流程：垂直节点图，条件节点橙色、动作节点绿色，是/否分支 chips。
- 分流规则：优先级编号 + 条件 chips + 动作胶囊 + 原因；应急布防关键词组用"+"表示同时命中。

---

## 4. 移动端

来自 `mobile-native` 的硬规则：

- `meta viewport` 带 `viewport-fit=cover` 与 `interactive-widget=resizes-content`。
- App 外壳用 `100dvh`，不用 `100vh`。
- 底部 tab 与输入区加 `env(safe-area-inset-bottom)`。
- 输入框字号至少 16px，防止 iOS 聚焦缩放；搜索框在触屏指针下同样 16px。
- FAQ 搜索只重绘结果网格，不重建输入框，避免中文输入法组合被打断。
- `-webkit-tap-highlight-color: transparent`，所有可点元素自己给 `:active`。
- `overscroll-behavior: none` 在根，滚动容器用 `contain`。
- hover 只在 `@media (hover: hover) and (pointer: fine)` 内生效。
- `button, a, [role=button]` 加 `touch-action: manipulation` 与 `user-select: none`。
- 390px 宽度下：侧栏隐藏、底部 5 tab、聊天全屏、sheet 全宽、卡片单列。
- 真实设备优先；桌面 DevTools 的设备模拟不能完全代表真机。

---

## 5. 可访问性

- 所有按钮有可读的 `aria-label` 或可见文字。
- 弹层有 `role="dialog"` + `aria-modal` + `aria-labelledby`；ESC 关闭；点遮罩关闭。
- 焦点环：2px 系统蓝 + 2px offset；不全局 `outline:none`。
- 对比度：正文用 `--label`，次级用 `--label-2`；时间戳、图表轴、期望/实际等数据文字用更深的 `--label-data`，不把关键信息放在 10px 以下的浅灰里。
- 动效减弱、透明度减弱、对比度增强三种系统偏好都有降级。
- 图表 SVG 带 `role="img"` 与 `aria-label`，点有 `<title>`。

---

## 6. 不做什么

- 不加载外部字体、图标库、图表库、动画库。
- 不用"毛玻璃 + 大阴影 + 彩色渐变"堆满屏。
- 不用全屏背景动画、无限循环的呼吸光。
- 不用 12px 以下的正文承载关键信息。
- 不让 hover 成为移动端的唯一反馈。
- 不在用户输入路径上加防抖/延时动画；反馈必须即时。
- 不为了"炫技"隐藏信息：分流规则、思考过程、期望 vs 实际都要能被看到。

---

## 7. 检查清单

- [ ] 所有可点区域 ≥ 44×44（移动端）。
- [ ] 390px 宽度无横向滚动；5 个 tab 完整可见。
- [ ] 深色模式下没有纯白卡片、没有不可读的灰字。
- [ ] 输入框 16px；键盘弹出时输入区不被遮挡。
- [ ] 每条回复的"思考过程"能打开并看到至少分流 + 意图/知识。
- [ ] 评估失败能在日志页用"待标注"筛出，并看到期望 vs 实际。
- [ ] 周报的每个数字都能在日志里找到解释。
- [ ] 动画在 `prefers-reduced-motion` 下不造成眩晕。
