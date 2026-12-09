"""
青禾智服 · 本地网页服务（零依赖，只用 Python 标准库）

启动：
  python web.py                 # http://127.0.0.1:8765
  python web.py --port 9000

页面：单页应用，包含对话 / 会话日志 / 效果评估 / 数据周报 / 知识库。
"""

from __future__ import annotations

import argparse
import json
import mimetypes
import os
import sys
import threading
import time
from collections import defaultdict, deque
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse

import store
from bot import (AFTER_SALES, FAQ, ORDERS, POLICY, PRODUCTS, Session,
                 evaluate, make_engine, polite_faq)

BASE = os.path.dirname(os.path.abspath(__file__))
WEB = os.path.join(BASE, "web")

FAQ_VIEW = []
for _f in FAQ:
    _item = dict(_f)
    _item["answer"] = polite_faq(_f.get("answer", ""), _f.get("category"))
    if _f.get("answers"):
        _item["answers"] = [polite_faq(a, _f.get("category")) for a in _f["answers"]]
    FAQ_VIEW.append(_item)

if sys.platform == "win32":
    try:
        sys.stdout.reconfigure(encoding="utf-8")
        sys.stderr.reconfigure(encoding="utf-8")
    except Exception:
        pass

MIME = {
    ".html": "text/html; charset=utf-8",
    ".css": "text/css; charset=utf-8",
    ".js": "application/javascript; charset=utf-8",
    ".json": "application/json; charset=utf-8",
    ".svg": "image/svg+xml",
    ".png": "image/png",
    ".ico": "image/x-icon",
    ".woff2": "font/woff2",
}

ALLOWED_CTX = {
    "sku", "product_type", "order_status", "days_since_sign",
    "repeated_48h", "hour", "amount", "order_no",
}


def apply_ctx(session: Session, ctx: dict | None) -> None:
    if not isinstance(ctx, dict):
        return
    for key in ALLOWED_CTX:
        if key not in ctx:
            continue
        value = ctx[key]
        if key == "order_no":
            value = (value or "").strip().upper()
            if value:
                session.ctx[key] = value
            else:
                session.ctx.pop(key, None)
        elif key == "days_since_sign":
            if value in (None, "", "null"):
                session.ctx[key] = None
            else:
                try:
                    session.ctx[key] = int(value)
                except (TypeError, ValueError):
                    session.ctx[key] = None
        elif key == "repeated_48h":
            session.ctx[key] = bool(value)
        elif key == "hour":
            try:
                session.ctx[key] = int(value)
            except (TypeError, ValueError):
                pass
        elif key == "amount":
            try:
                session.ctx[key] = float(value)
            except (TypeError, ValueError):
                session.ctx[key] = 0
        elif key == "product_type":
            session.ctx[key] = "custom" if value == "custom" else "normal"
        else:
            session.ctx[key] = value


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    sessions: dict[str, Session] = {}
    lock = threading.RLock()
    io_lock = threading.RLock()
    eval_lock = threading.RLock()
    engine = make_engine("local")
    rate_lock = threading.RLock()
    rate_hits: dict[str, deque] = defaultdict(deque)
    chat_rate_limit = int(os.environ.get("CHAT_RATE_LIMIT", "0") or 0)

    def log_message(self, *args):
        pass

    # ------------------------------------------------------------------ send

    def _send(self, code: int, body: bytes, ctype: str):
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.end_headers()
        try:
            self.wfile.write(body)
        except (BrokenPipeError, ConnectionResetError):
            pass

    def _json(self, obj, code: int = 200):
        self._send(code, json.dumps(obj, ensure_ascii=False).encode("utf-8"),
                   "application/json; charset=utf-8")

    def _static(self, rel: str):
        rel = rel.lstrip("/")
        if not rel:
            rel = "index.html"
        path = os.path.normpath(os.path.join(WEB, rel))
        if not path.startswith(WEB + os.sep) and path != os.path.join(WEB, "index.html"):
            self._send(403, b"forbidden", "text/plain; charset=utf-8")
            return
        if not os.path.isfile(path):
            self._send(404, b"not found", "text/plain; charset=utf-8")
            return
        ext = os.path.splitext(path)[1].lower()
        ctype = MIME.get(ext) or mimetypes.guess_type(path)[0] or "application/octet-stream"
        with open(path, "rb") as f:
            body = f.read()
        self._send(200, body, ctype)

    # ------------------------------------------------------------------- GET

    def do_GET(self):
        parsed = urlparse(self.path)
        path = parsed.path

        if path in ("/", "/index.html"):
            self._static("index.html")
        elif path.startswith("/static/"):
            self._static(path[len("/static/"):])
        elif path == "/favicon.ico":
            self._send(204, b"", "image/x-icon")
        elif path == "/api/knowledge":
            self._json({
                "faq": FAQ_VIEW,
                "products": PRODUCTS,
                "policy": POLICY,
                "orders": ORDERS,
                "after_sales": AFTER_SALES,
                "categories": store.CATEGORIES,
            })
        elif path == "/api/logs":
            q = parse_qs(parsed.query)
            try:
                limit = int(q.get("limit", ["250"])[0])
            except (TypeError, ValueError):
                limit = 250
            limit = max(1, min(limit, 2500))
            rows = store.load_turns(limit=limit, include_demo=True)
            if q.get("route"):
                rows = [r for r in rows if r.get("route") == q["route"][0]]
            if q.get("category"):
                rows = [r for r in rows if r.get("category") == q["category"][0]]
            if q.get("unlabeled"):
                rows = [r for r in rows if not r.get("labeled") and r.get("category") == "待标注"]
            if q.get("q"):
                needle = q["q"][0].lower()
                rows = [r for r in rows if needle in " ".join(
                    str(r.get(k, "")) for k in ("text", "answer", "reason", "category", "rule")).lower()]
            s = store.stats()
            self._json({
                "rows": rows,
                "total": s["total"],
                "handoff_rate": s["handoff_rate"],
                "unlabeled": s["unlabeled"],
                "demo_count": s["demo_count"],
            })
        elif path == "/api/report":
            data = store.stats()
            data["engine"] = getattr(self.engine, "name", "local")
            self._json(data)
        elif path == "/api/eval":
            data = store.latest_eval()
            data.setdefault("engine", "local")
            self._json(data)
        elif path == "/api/health":
            self._json({"ok": True, "sessions": len(self.sessions)})
        else:
            self._send(404, b"not found", "text/plain; charset=utf-8")

    # ------------------------------------------------------------------ POST

    def do_POST(self):
        parsed = urlparse(self.path)
        length = int(self.headers.get("Content-Length", 0) or 0)
        raw = self.rfile.read(length) if length else b"{}"
        try:
            payload = json.loads(raw or b"{}")
        except json.JSONDecodeError:
            self._json({"error": "请求体不是合法 JSON"}, 400)
            return

        if parsed.path == "/api/chat":
            if self.chat_rate_limit > 0:
                ip = self.client_address[0]
                now = time.monotonic()
                with self.rate_lock:
                    hits = self.rate_hits[ip]
                    while hits and now - hits[0] > 60:
                        hits.popleft()
                    if len(hits) >= self.chat_rate_limit:
                        self._json({"error": "请求太频繁，请稍后再试"}, 429)
                        return
                    hits.append(now)
            text = (payload.get("text") or "").strip()
            if not text:
                self._json({"error": "text 不能为空"}, 400)
                return
            if len(text) > 1000:
                self._json({"error": "问题太长，请控制在 1000 字以内"}, 400)
                return
            sid = payload.get("session_id") or "default"
            with self.lock:
                session = self.sessions.get(sid)
                if session is None:
                    session = Session(self.engine)
                    self.sessions[sid] = session
                apply_ctx(session, payload.get("ctx"))
                res = session.ask(text)
            with self.io_lock:
                store.append(sid, text, res, {"turns": [text]})
            self._json(res)
        elif parsed.path == "/api/session/ctx":
            sid = payload.get("session_id") or "default"
            with self.lock:
                session = self.sessions.get(sid)
                if session is None:
                    session = Session(self.engine)
                    self.sessions[sid] = session
                apply_ctx(session, payload.get("ctx"))
                # 场景切换 = 新话题，清掉上一轮的包裹澄清状态
                session.ctx.pop("issue_type", None)
                session.ctx.pop("issue_type_attempts", None)
                session.ctx.pop("order_help", None)
                session.pending = None
                ctx = dict(session.ctx)
            self._json({"ok": True, "ctx": ctx})
        elif parsed.path == "/api/session/reset":
            sid = payload.get("session_id") or "default"
            with self.lock:
                session = self.sessions.get(sid)
                if session is None:
                    session = Session(self.engine)
                    self.sessions[sid] = session
                session.reset()
            self._json({"ok": True})
        elif parsed.path == "/api/label":
            try:
                rec = store.set_label(payload["id"], payload["category"], payload.get("note", ""))
                self._json({"ok": True, "label": rec})
            except Exception as exc:
                self._json({"ok": False, "error": str(exc)}, 400)
        elif parsed.path == "/api/eval":
            with self.eval_lock:
                # 公网 LLM 模式不拿 1200 条去消耗 API；评估始终跑本地引擎
                summary = evaluate(make_engine("local"), persist=True)
            data = store.latest_eval()
            data["engine"] = "local"
            data["duration_ms"] = summary.get("duration_ms")
            self._json(data)
        else:
            self._send(404, b"not found", "text/plain; charset=utf-8")


class Server(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = True


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--port", type=int, default=int(os.environ.get("PORT", "8765")))
    ap.add_argument("--host", default=os.environ.get("HOST", "127.0.0.1"))
    ap.add_argument("--engine", choices=["local", "llm"], default=os.environ.get("ENGINE", "local"))
    args = ap.parse_args()
    if args.engine == "llm" and not os.environ.get("LLM_API_KEY"):
        print("提示：ENGINE=llm 但未设置 LLM_API_KEY，已降级到本地规则引擎。")
        Handler.engine = make_engine("local")
    else:
        Handler.engine = make_engine(args.engine)
    server = Server((args.host, args.port), Handler)
    print(f"青禾智服 · 服务已启动（engine={args.engine}）")
    print(f"  打开：http://{args.host}:{args.port}")
    print(f"  接口：/api/knowledge · /api/chat · /api/logs · /api/eval · /api/report")
    print(f"  关闭本窗口 = 停止服务")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\n已停止")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
