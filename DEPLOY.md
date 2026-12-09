# 公网部署：让别人也能打开青禾智服

## 先说明现状

- 网页版默认使用 **本地规则引擎（LocalEngine）**：分流、FAQ、售后规则、槽位、转人工、场景口吻都是规则/模板，不是大模型。
- `bot.py --engine llm` 是可选的大模型调用（DeepSeek/OpenAI 兼容），但它是命令行参数；网页版需要显式 `--engine llm` 才会启用。
- 没有 `LLM_API_KEY` 时，`--engine llm` 也会自动降级到本地规则引擎，不会报错。

所以：
- 想要「别人能打开、不花钱」：部署本地规则引擎即可；
- 想要「别人打开后是真的模型回答」：需要一把 API Key，并建议开限流。

## 为什么不能直接用 GitHub Pages

青禾不是静态页面：对话、评估、日志、周报都要 Python API。GitHub Pages 只能托管静态文件，不能跑 `web.py`。Twins 的静态展示页可以上 Pages，青禾需要一台能运行 Python 的服务器。

## 方案 A：Render（最省事，免费层）

1. 把仓库推到 GitHub（当前仓库已可）。
2. Render 控制台 → New → Web Service → 连接仓库。
3. Render 会自动读取 `render.yaml`；如果没有，手动填：
   - Runtime: Python
   - Build Command: `python -m py_compile bot.py store.py web.py`
   - Start Command: `python web.py --host 0.0.0.0 --port $PORT`
4. 部署完成后得到 `https://<name>.onrender.com`，别人可以直接打开。
5. 免费层会休眠，首次打开慢几十秒；演示够用。

默认 `ENGINE=local`，不产生模型费用。要启用真实模型：

- 在 Render 的 Environment 里设置 `ENGINE=llm`；
- 添加 `LLM_API_KEY`（DeepSeek 或任意 OpenAI 兼容 Key）；
- 可选 `LLM_BASE_URL`、`LLM_MODEL`；
- 保持 `CHAT_RATE_LIMIT=30`，避免公开链接被刷。

## 方案 B：Railway / Fly.io / VPS

仓库已带 `Procfile` 和 `Dockerfile`：

- Railway：连接仓库，自动识别 `Procfile`；
- Fly.io：`fly launch`，使用 Dockerfile；
- VPS：`docker build -t qinghe . && docker run -p 80:8765 -e ENGINE=local qinghe`。

公网部署时务必：

- 不要把 `LLM_API_KEY` 写进代码或 `.env.example`；
- 设置 `CHAT_RATE_LIMIT`；
- 免费层/容器重启后，`logs/turns.jsonl` 可能丢失；演示可接受，真实项目要挂持久盘或换数据库；
- 公开演示不要用真实订单/用户数据。

## 方案 C：临时给别人看（不推荐长期）

Cloudflare Tunnel / ngrok 可以把本机 8765 临时映射成公网 URL，但电脑关了就失效，只适合临时演示。长期展示建议方案 A/B。

## 现在本机怎么验证

```bash
python web.py --host 127.0.0.1 --port 8765
# 打开 http://127.0.0.1:8765
```

真实模型本机验证：

```bash
set ENGINE=llm
set LLM_API_KEY=sk-...
python web.py --port 8765
```

页面右下角/评估页会显示当前引擎；`ENGINE=llm` 但没 Key 时会提示并降级。
