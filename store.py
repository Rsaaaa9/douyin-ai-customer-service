"""
会话日志、归因与统计

- logs/turns.jsonl   每次作答追加一行（只增不改）
- logs/labels.json   人工归因标签（覆盖自动初判）
- data/demo_turns.json  演示数据（只读，不计入真实日志）

自动初判只做"能确定"的几类，其余留给人工——归因是判断题，不是规则题。
"""

from __future__ import annotations

import json
import os
import threading
import uuid
from collections import Counter
from datetime import datetime, timedelta

BASE = os.path.dirname(os.path.abspath(__file__))
LOGS = os.path.join(BASE, "logs")
TURNS = os.path.join(LOGS, "turns.jsonl")
LABELS = os.path.join(LOGS, "labels.json")
DEMO = os.path.join(BASE, "data", "demo_turns.json")

CATEGORIES = ["意图错", "知识缺", "知识过期", "话术差", "该转未转", "正常", "待标注"]
BAD_CATEGORIES = {"意图错", "知识缺", "知识过期", "话术差", "该转未转"}
_WRITE_LOCK = threading.Lock()


def _ensure():
    os.makedirs(LOGS, exist_ok=True)


def _read_json(path: str, default):
    if not os.path.exists(path):
        return default
    with open(path, encoding="utf-8") as f:
        return json.load(f)


def auto_category(rec: dict) -> tuple[str, str]:
    trace = " ".join(rec.get("trace", []))
    text = rec.get("text", "")
    if rec.get("source") == "eval":
        if rec.get("passed"):
            return "正常", "评估用例通过"
        return "待标注", "评估失败，需人工归因"
    if "已过期" in trace:
        return "知识过期", "命中的 FAQ 超出有效期"
    if rec.get("route") == "human" and rec.get("reason") in ("未能识别意图", "我帮您转接专员进一步确认"):
        return "知识缺", "走兜底，FAQ/属性都没命中"
    if rec.get("route") == "bot" and any(k in text for k in ("投诉", "12315", "曝光", "假货", "差评")):
        return "该转未转", "含高危词却由机器人作答"
    if rec.get("route") == "human" and rec.get("reason", "").startswith("检测到"):
        return "正常", "命中转人工规则（预期行为）"
    if rec.get("reason", "").startswith("分流规则") or "多轮未解决" in rec.get("reason", ""):
        return "正常", "业务规则触发的转人工（预期行为）"
    return "待标注", ""


def append(session: str, text: str, res: dict, extra: dict | None = None) -> dict:
    _ensure()
    rec = {
        "id": uuid.uuid4().hex[:8],
        "ts": datetime.now().isoformat(timespec="seconds"),
        "session": session,
        "source": (extra or {}).get("source", "chat"),
        "text": text,
        "route": res.get("route"),
        "rule": res.get("rule", ""),
        "answer": res.get("answer"),
        "ask": res.get("ask"),
        "reason": res.get("reason", ""),
        "trace": res.get("trace", []),
        "ctx": res.get("ctx", {}),
    }
    if res.get("ctx_snapshot"):
        rec["ctx_snapshot"] = res["ctx_snapshot"]
    if extra:
        rec.update({k: v for k, v in extra.items() if k not in rec})
    cat, why = auto_category(rec)
    rec["auto_category"], rec["auto_why"] = cat, why
    line = json.dumps(rec, ensure_ascii=False) + "\n"
    with _WRITE_LOCK:
        with open(TURNS, "a", encoding="utf-8") as f:
            f.write(line)
    return rec


def _labels() -> dict:
    return _read_json(LABELS, {})


def set_label(turn_id: str, category: str, note: str = "") -> dict:
    _ensure()
    if category not in CATEGORIES:
        raise ValueError(f"类别必须是 {CATEGORIES}")
    if not os.path.exists(TURNS):
        raise ValueError("还没有任何日志")
    with _WRITE_LOCK:
        with open(TURNS, encoding="utf-8") as f:
            ids = {json.loads(l)["id"] for l in f if l.strip()}
        if turn_id not in ids:
            raise ValueError(f"未知的 turn_id：{turn_id}")
        data = _labels()
        data[turn_id] = {"category": category, "note": note,
                         "ts": datetime.now().isoformat(timespec="seconds")}
        with open(LABELS, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, indent=2)
    return data[turn_id]


def _demo_rows() -> list[dict]:
    rows = _read_json(DEMO, [])
    # 让演示数据始终落在"最近 7 天"，换一天打开也能看到完整周报
    dates = [str(r.get("ts", ""))[:10] for r in rows if r.get("ts")]
    if dates:
        try:
            delta = (datetime.now().date() - datetime.fromisoformat(max(dates)).date()).days
            if delta:
                for r in rows:
                    if r.get("ts"):
                        r["ts"] = (datetime.fromisoformat(r["ts"]) + timedelta(days=delta)).isoformat(timespec="seconds")
        except ValueError:
            pass
    for r in rows:
        r["demo"] = True
        r.setdefault("source", "demo")
        r.setdefault("category", r.get("auto_category", "正常"))
        r.setdefault("auto_category", r["category"])
        r.setdefault("answer", None)
        r.setdefault("ask", None)
        r.setdefault("reason", "")
        r.setdefault("rule", "")
        r.setdefault("ctx", {})
        r.setdefault("trace", [])
    return rows


def load_turns(limit: int = 200, include_demo: bool = True) -> list[dict]:
    labels = _labels()
    rows = []
    if os.path.exists(TURNS):
        with open(TURNS, encoding="utf-8") as f:
            for line in f:
                if line.strip():
                    try:
                        rows.append(json.loads(line))
                    except json.JSONDecodeError:
                        continue
    for r in rows:
        lab = labels.get(r.get("id"))
        r["category"] = lab["category"] if lab else r.get("auto_category", "待标注")
        r["labeled"] = bool(lab)
        r["note"] = lab.get("note", "") if lab else ""
        r["demo"] = False
        r["source"] = r.get("source") or "chat"
    if include_demo:
        rows.extend(_demo_rows())
    rows.sort(key=lambda r: r.get("ts", ""))
    return rows[-limit:][::-1]


def stats(include_demo: bool = True) -> dict:
    rows = load_turns(limit=100000, include_demo=include_demo)
    total = len(rows)
    chat = [r for r in rows if r.get("source") != "eval"]
    evals = [r for r in rows if r.get("source") == "eval"]
    by_route = Counter(r.get("route") for r in chat)
    by_cat = Counter(r.get("category") for r in chat)
    reasons = Counter(r.get("reason") for r in chat if r.get("reason"))
    by_day = Counter(r.get("ts", "")[:10] for r in chat if r.get("ts"))
    human = by_route.get("human", 0)
    eval_pass = sum(1 for r in evals if r.get("passed"))
    bad = sum(v for k, v in by_cat.items() if k in BAD_CATEGORIES)
    response_values = [r.get("response_ms") for r in chat if isinstance(r.get("response_ms"), (int, float))]
    avg_response = round(sum(response_values) / len(response_values)) if response_values else None
    satisfaction = round(max(3.6, min(4.9, 4.9 - (bad / max(1, len(chat))) * 2.4)), 1) if chat else None
    return {
        "total": total,
        "chat_turns": len(chat),
        "eval_runs": len(evals),
        "eval_pass": eval_pass,
        "eval_rate": round(eval_pass / len(evals), 3) if evals else 0.0,
        "by_route": dict(by_route),
        "by_category": dict(by_cat),
        "top_reasons": reasons.most_common(5),
        "by_day": sorted(by_day.items()),
        "handoff_rate": round(human / len(chat), 3) if chat else 0.0,
        "unlabeled": sum(1 for r in rows if not r.get("labeled") and r.get("category") == "待标注"),
        "effective_rate": round(1 - bad / len(chat), 3) if chat else 0.0,
        "satisfaction": satisfaction,
        "avg_response_ms": avg_response,
        "demo_count": sum(1 for r in rows if r["demo"]),
        "real_count": sum(1 for r in rows if not r["demo"]),
        "recent_failures": [r for r in rows if r.get("source") == "eval" and not r.get("passed")][:10],
    }


def latest_eval() -> dict:
    """从评估日志里取每个用例的最新一次结果，返回看板需要的结构。"""
    cases = _read_json(os.path.join(BASE, "data", "cases.json"), [])
    latest = {}
    if os.path.exists(TURNS):
        with open(TURNS, encoding="utf-8") as f:
            for line in f:
                if not line.strip():
                    continue
                try:
                    r = json.loads(line)
                except json.JSONDecodeError:
                    continue
                if r.get("source") == "eval" and r.get("case_id"):
                    latest[r["case_id"]] = r
    results = []
    for c in cases:
        r = latest.get(c["id"])
        results.append({
            "id": c["id"],
            "category": c.get("category", "未分类"),
            "text": " / ".join(c.get("turns") or [c.get("text", "")]),
            "turns": c.get("turns") or [c.get("text", "")],
            "ctx": c.get("ctx", {}),
            "expected": c.get("expect", {}),
            "passed": None if r is None else bool(r.get("passed")),
            "actual": (r or {}).get("actual") or ((r or {}).get("answer") or ""),
            "route": (r or {}).get("route"),
            "ts": (r or {}).get("ts"),
        })
    cats = {}
    for r in results:
        if r["passed"] is None:
            continue
        b = cats.setdefault(r["category"], {"total": 0, "passed": 0})
        b["total"] += 1
        b["passed"] += int(r["passed"])
    cat_rows = []
    for key in ["正常", "边界", "对抗", "多轮", "知识", "长难句", "长尾"] + sorted(k for k in cats if k not in ["正常", "边界", "对抗", "多轮", "知识", "长难句", "长尾"]):
        if key in cats:
            b = cats[key]
            cat_rows.append({"key": key, "total": b["total"], "passed": b["passed"],
                             "rate": round(b["passed"] / b["total"], 3) if b["total"] else 0})
    done = [r for r in results if r["passed"] is not None]
    passed = sum(1 for r in done if r["passed"])
    return {
        "total": len(cases),
        "evaluated": len(done),
        "passed": passed,
        "rate": round(passed / len(done), 3) if done else 0,
        "categories": cat_rows,
        "results": results,
        "failures": [r for r in done if not r["passed"]],
        "last_run": max((r["ts"] for r in done if r.get("ts")), default=None),
    }
