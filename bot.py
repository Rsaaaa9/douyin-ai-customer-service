"""
抖音电商客服 AI · 演示版引擎

链路：分流 → 意图 → 知识 → 多轮槽位 → 售后规则 → 转人工 → 评估
零第三方依赖，只用 Python 标准库。

用法：
  python bot.py --eval
  python bot.py --ask "什么时候发货"
  python bot.py --chat
  python bot.py --ask "我的快递到哪了" --engine llm
"""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
import time
import urllib.request
from datetime import datetime

import store

BASE = os.path.dirname(os.path.abspath(__file__))

if sys.platform == "win32":
    try:
        sys.stdout.reconfigure(encoding="utf-8")
        sys.stderr.reconfigure(encoding="utf-8")
    except Exception:
        pass


def load(name: str):
    with open(os.path.join(BASE, "data", name), encoding="utf-8") as f:
        return json.load(f)


FAQ = load("faq.json")
PRODUCTS = load("products.json")
POLICY = load("policy.json")
ORDERS = load("orders.json")
AFTER_SALES = load("after_sales.json")

PRODUCT_BY_SKU = {p["sku"]: p for p in PRODUCTS}
ORDER_BY_NO = {o["order_no"].upper(): o for o in ORDERS}
HANDOFF_KEYWORDS = POLICY.get("handoff_keywords", [])
CATEGORY_ORDER = ["正常", "边界", "对抗", "多轮", "知识", "长难句"]

# 客服口吻：同一套事实，用更像真人的方式开头；KB 展示与聊天共用这一层
FAQ_TONE = {
    "物流": "我帮您看一下物流～",
    "售后": "很抱歉给您添麻烦了，我帮您确认一下售后～",
    "售前": "这款我帮您介绍一下～",
    "发票": "您好，发票这边我帮您处理～",
    "活动": "您好～活动我帮您算一下～",
    "支付": "您好，支付问题我帮您看一下～",
    "账户": "您好，账户问题我帮您处理～",
    "特殊": "您好，我帮您确认一下～",
    "规则": "您好，我帮您确认一下～",
    "其他": "您好，我帮您确认一下～",
}
_TONE_PREFIXES = tuple(sorted(set(FAQ_TONE.values()), key=len, reverse=True))


def polite_faq(answer: str, category: str | None) -> str:
    """给 FAQ 答案加客服口吻，不改变事实。"""
    if not answer:
        return answer
    if answer.startswith(("您好", "很抱歉", "不好意思", "我帮您看一下物流")):
        return answer
    return FAQ_TONE.get(category or "其他", FAQ_TONE["其他"]) + answer


def strip_tone(answer: str) -> str:
    """多意图拼接时，第二段不再重复“您好”。"""
    for prefix in _TONE_PREFIXES + ("您好，", "您好～"):
        if answer.startswith(prefix):
            return answer[len(prefix):]
    return answer


# ============================================================================
# 文本相似度
# ============================================================================

def bigrams(text: str) -> set[str]:
    text = "".join(ch for ch in text.lower() if ch.isalnum() or "一" <= ch <= "鿿")
    if len(text) < 2:
        return {text} if text else set()
    return {text[i:i + 2] for i in range(len(text) - 1)}


def similarity(query: str, doc: str) -> float:
    q, d = bigrams(query), bigrams(doc)
    return len(q & d) / len(q) if q else 0.0


def pick_answer(faq: dict, text: str) -> str:
    """多答案：信息完全一致，只换措辞；用文本指纹做稳定选择。"""
    answers = faq.get("answers") or [faq["answer"]]
    if len(answers) == 1:
        return answers[0]
    idx = sum(ord(ch) for ch in text) % len(answers)
    return polite_faq(answers[idx], faq.get("category"))


# ============================================================================
# 意图引擎：本地 / 大模型（可插拔）
# ============================================================================

class LocalEngine:
    name = "local"

    def classify(self, text: str, trace: list[str] | None = None) -> dict | None:
        best, best_score = None, 0.0
        for faq in FAQ:
            score = max(similarity(text, c) for c in [faq["standard"]] + faq.get("similar", []))
            if score > best_score:
                best, best_score = faq, score
        if best and best_score >= 0.5:
            if trace is not None:
                trace.append(f"意图(local) → {best['id']}「{best['standard']}」（相似度 {best_score:.2f}）")
            return best
        if trace is not None:
            trace.append(f"意图(local) → 未命中（最高 {best_score:.2f}）")
        return None


class LLMEngine:
    """调用 OpenAI 兼容的 /chat/completions。失败自动降级到本地匹配。"""
    name = "llm"

    def __init__(self):
        self.base = os.environ.get("LLM_BASE_URL", "https://api.deepseek.com/chat/completions")
        self.key = os.environ.get("LLM_API_KEY", "")
        self.model = os.environ.get("LLM_MODEL", "deepseek-chat")
        self.fallback = LocalEngine()

    def classify(self, text: str, trace: list[str] | None = None) -> dict | None:
        if not self.key:
            if trace is not None:
                trace.append("意图(llm) → 未设置 LLM_API_KEY，降级为本地匹配")
            return self.fallback.classify(text, trace)
        catalog = [{"id": f["id"], "standard": f["standard"]} for f in FAQ]
        prompt = (
            "你是电商客服意图分类器。从候选 FAQ 中选最匹配的一条，只输出 JSON："
            '{"id": "Fxx"}；都不匹配输出 {"id": null}。\n'
            f"候选：{json.dumps(catalog, ensure_ascii=False)}\n用户：{text}"
        )
        body = json.dumps({"model": self.model, "temperature": 0,
                           "messages": [{"role": "user", "content": prompt}]}).encode()
        req = urllib.request.Request(self.base, data=body, headers={
            "Content-Type": "application/json", "Authorization": f"Bearer {self.key}"})
        try:
            with urllib.request.urlopen(req, timeout=15) as resp:
                data = json.loads(resp.read().decode())
            content = data["choices"][0]["message"]["content"]
            fid = json.loads(re.search(r"\{.*\}", content, re.S).group(0)).get("id")
            faq = next((f for f in FAQ if f["id"] == fid), None)
            if trace is not None:
                trace.append(f"意图(llm) → {fid or '无匹配'}")
            return faq
        except Exception as exc:
            if trace is not None:
                trace.append(f"意图(llm) → 调用失败（{type(exc).__name__}），降级本地")
            return self.fallback.classify(text, trace)


def make_engine(name: str):
    return LLMEngine() if name == "llm" else LocalEngine()


# ============================================================================
# 分流
# ============================================================================

def hit_condition(cond: dict, ctx: dict) -> bool:
    if "order_status_in" in cond and ctx.get("order_status") not in cond["order_status_in"]:
        return False
    if cond.get("repeated_48h") and not ctx.get("repeated_48h"):
        return False
    if cond.get("night"):
        h = ctx.get("hour", datetime.now().hour)
        if not (h >= 23 or h < 8):
            return False
    if "amount_gt" in cond and not (ctx.get("amount", 0) > cond["amount_gt"]):
        return False
    if "product_type_in" in cond and ctx.get("product_type") not in cond["product_type_in"]:
        return False
    return True


def route(ctx: dict, trace: list[str], steps: list[dict]):
    for rule in POLICY["routing"]:
        if hit_condition(rule["when"], ctx):
            trace.append(f"分流 → {rule['id']}「{rule['desc']}」→ {rule['action']}")
            steps.append({"kind": "route", "title": f"{rule['id']} · {rule['desc']}",
                          "detail": f"命中 {rule['action']} · {rule['why']}"})
            return rule["action"], rule
    return "bot", {"id": "R_none", "desc": "无规则命中", "why": "按机器人兜底"}


# ============================================================================
# 知识
# ============================================================================

def is_expired(faq: dict, now: datetime) -> bool:
    return bool(faq.get("valid_to")) and now > datetime.fromisoformat(faq["valid_to"])


ATTR_ALIAS = {"多重": "重量", "重量": "重量", "多少克": "重量", "多少斤": "重量",
              "多大容量": "容量", "容量": "容量", "多少毫升": "容量"}


def match_attr(text: str, ctx: dict, trace: list[str], steps: list[dict]) -> str | None:
    product = PRODUCT_BY_SKU.get(ctx.get("sku"))
    if product is None:
        return None
    for word, key in ATTR_ALIAS.items():
        if word in text and key in product["attrs"]:
            value = product["attrs"][key]
            trace.append(f"知识 → 商品属性「{key} = {value}」（别名 {word}）")
            steps.append({"kind": "knowledge", "title": f"商品属性 · {key}",
                          "detail": f"{value}（{product['name']}）"})
            return value
    for key, value in product["attrs"].items():
        if key in text or any(key[i:i + 2] in text for i in range(len(key) - 1)):
            trace.append(f"知识 → 商品属性「{key} = {value}」")
            steps.append({"kind": "knowledge", "title": f"商品属性 · {key}",
                          "detail": f"{value}（{product['name']}）"})
            return value
    for key, value in product["attrs"].items():
        # 值命中：用户直接问属性值（"有粉色吗""是 316 吗"）
        # 单字符 token（如 "3 岁以上" 的 "3"、"6 小时" 的 "6"）不参与匹配，避免误答
        if any(len(chunk) >= 2 and chunk in text for chunk in re.split(r"[、，,/\s]+", str(value))):
            trace.append(f"知识 → 商品属性值「{value}」← {key}")
            steps.append({"kind": "knowledge", "title": f"商品属性 · {key}",
                          "detail": f"{value}（{product['name']}）"})
            return value
    return None


def parse_days(text: str) -> int | None:
    if m := re.search(r"(\d+)\s*天", text):
        return int(m.group(1))
    if "今天" in text or "刚刚" in text:
        return 0
    if "昨天" in text:
        return 1
    if "前天" in text:
        return 2
    return None


def parse_order_no(text: str) -> str | None:
    m = re.search(r"(?i)(dy\d{8,}|\d{10,})", text)
    return m.group(1).upper() if m else None


def find_order(order_no: str | None) -> dict | None:
    if not order_no:
        return None
    return ORDER_BY_NO.get(order_no.upper())


def hydrate_order(ctx: dict, order: dict, only_missing: bool = False) -> None:
    """把订单上下文带入会话。

    only_missing=True 用于"场景面板已显式给了字段"的情况：
    只补空缺，不覆盖用户手填的状态/金额/签收天数。
    用户在对话里直接输入订单号时用强制模式，订单数据优先。
    """
    updates = {
        "order_no": order["order_no"],
        "order_status": order["status"],
        "amount": order["amount"],
        "sku": order["sku"],
    }
    product = PRODUCT_BY_SKU.get(order["sku"])
    if product:
        updates["product_type"] = product["type"]
    if order.get("signed_days") is not None:
        updates["days_since_sign"] = order["signed_days"]
    for key, value in updates.items():
        if not only_missing or key not in ctx or ctx.get(key) in (None, ""):
            ctx[key] = value


def aftersale(text: str, ctx: dict, trace: list[str], steps: list[dict]) -> str | None:
    # "退款到哪了/退款多久"属于 FAQ 或订单查询，不触发退货流程
    if any(w in text for w in ("退款到哪", "退款多久", "退款进度", "退款什么时候", "钱什么时候退")):
        return None
    # 仅退款不是"退货"：不要因为"要退"两个字就追问签收天数
    if "退款" in text and not any(w in text for w in ("退货", "退换", "退货退款", "退款退货")):
        return None
    # 退货物流方式 / 价保不是"申请退货"，交给 FAQ 回答，不追问签收天数
    if any(w in text for w in ("怎么寄回", "上门取件", "寄回方式", "退货寄回", "退差价", "价保", "补差价")):
        return None
    # 政策/流程类问题（退货地址、运费、多久退款、吊牌、拆封等）交给 FAQ；
    # 只有明确的"我要退货/我想退货"等强请求才进入退货槽位。
    info_words = ("包装", "地址", "快递", "多久", "什么时候", "预约", "重新下单",
                  "差价", "凭证", "吊牌", "拆封", "洗过", "二次销售", "扣款",
                  "积分", "赠品", "部分退款", "退款失", "退款金额", "退款到",
                  "退款账户", "原路", "银行卡", "支付宝", "微信", "价保", "保修",
                  "维修", "售后中", "平台", "取消售后", "超时", "规则", "政策",
                  "哪天", "没有货", "无货", "生鲜", "贴身", "化妆", "食品",
                  "超过7天", "超过 7 天", "运费", "运费险", "定金", "尾款",
                  "账户", "退到哪个", "退到哪里", "退货流程", "怎么退货",
                  "退货邮费", "邮费谁付", "只退款", "不退货只退款",
                  "尺码换货", "颜色换货")
    strong_requests = ("我要退货", "我想退货", "申请退货", "我要换货", "我想换货",
                       "我要退", "想退", "退掉", "退货退款", "退换")
    if any(w in text for w in info_words) and not any(w in text for w in strong_requests):
        return None
    if not any(w in text for w in ("退货", "退换", "想退", "要退", "能退", "可以退", "换货", "退掉")):
        return None
    if "定制" in text and ctx.get("product_type") != "custom":
        ctx["product_type"] = "custom"

    want_exchange = any(w in text for w in ("换货", "换一个", "换颜色", "换尺码", "换个"))
    days = ctx.get("days_since_sign")
    if days is None:
        if ctx.get("product_type") == "custom":
            trace.append("售后规则 → 定制商品 → 不支持无理由")
            steps.append({"kind": "rule", "title": "售后规则 · 定制商品",
                          "detail": "特殊品类不适用 7 天无理由，先说明再结束"})
            return "很抱歉，定制商品不支持 7 天无理由退货；如果是质量问题，麻烦您拍张照片发我，我帮您核实处理～"
        steps.append({"kind": "slot", "title": "缺少槽位 · 签收天数",
                      "detail": "退货时效依赖签收时间，先追问一次"})
        return "__ASK_DAYS__"
    if ctx.get("product_type") == "custom":
        trace.append(f"售后规则 → 定制 + 签收 {days} 天 → 不支持")
        steps.append({"kind": "rule", "title": "售后规则 · 定制商品",
                      "detail": f"签收 {days} 天，仍不支持无理由退货"})
        return "很抱歉，定制商品不支持 7 天无理由退货；如果是质量问题，麻烦您拍张照片发我，我帮您核实处理～"
    if days <= 7:
        if want_exchange:
            ctx["_exchange_request"] = True
            trace.append(f"售后规则 → 签收 {days} 天 ≤ 7 → 支持换货")
            steps.append({"kind": "rule", "title": "售后规则 · 7 天无理由换货",
                          "detail": f"签收 {days} 天，在时效内 → 发送换货卡片（只发起，不直接退款）"})
            return "支持 7 天无理由换货，麻烦您在订单页选择「申请换货」，商品需不影响二次销售、吊牌完整；运费险已赠送～"
        trace.append(f"售后规则 → 签收 {days} 天 ≤ 7 → 支持")
        steps.append({"kind": "rule", "title": "售后规则 · 7 天无理由",
                      "detail": f"签收 {days} 天，在时效内 → 发送退货卡片（只发起，不直接退款）"})
        return "支持 7 天无理由退货，麻烦您在订单页点击「申请退货」，商品需不影响二次销售、吊牌完整；运费险已赠送～"
    trace.append(f"售后规则 → 签收 {days} 天 > 7 → 超期转人工")
    steps.append({"kind": "rule", "title": "售后规则 · 已超期",
                  "detail": f"签收 {days} 天 > 7 天，需人工核实，交给人工处理"})
    return "__HANDOFF__"


def order_answer(order: dict, text: str, trace: list[str], steps: list[dict]) -> tuple[str, dict]:
    no = order["order_no"]
    if any(w in text for w in ("退款", "退到", "退钱")):
        refund = order.get("refund")
        if refund:
            answer = (f"您好～已帮您查到订单 {no}（{order['item']}，¥{order['amount']}）的退款进度："
                      f"{refund['stage']}，提交时间 {refund['submitted_at']}，预计 {refund['eta']} 原路退回。")
            trace.append(f"订单 → {no} 退款状态「{refund['stage']}」")
            steps.append({"kind": "knowledge", "title": f"订单 · {no}",
                          "detail": f"退款{refund['stage']}，预计 {refund['eta']} 到账"})
        else:
            answer = f"您好～我帮您查了，订单 {no} 当前没有进行中的退款申请。需要的话，我帮您在订单页发起申请～"
            steps.append({"kind": "knowledge", "title": f"订单 · {no}",
                          "detail": "没有进行中的退款申请"})
        return answer, {"type": "order", "order": order}

    latest = order["logistics"][0] if order.get("logistics") else None
    header = (f"您好～已帮您查到订单 {no}：\n"
              f"商品：{order['item']}（¥{order['amount']}）\n"
              f"状态：{order['status']}")
    if latest:
        answer = f"{header}\n最新物流：{latest['text']}（{latest['time']}）。{order.get('eta', '')}"
        steps.append({"kind": "knowledge", "title": f"订单 · {no}",
                      "detail": f"{order['status']} · {latest['text']}"})
    else:
        answer = f"{header}\n{order.get('eta', '')}"
        steps.append({"kind": "knowledge", "title": f"订单 · {no}",
                      "detail": order["status"]})
    trace.append(f"订单 → {no}「{order['status']}」")
    return answer, {"type": "order", "order": order}


def handoff_reason(text: str, trace: list[str], steps: list[dict]) -> str | None:
    for word in ("转人工", "人工客服", "真人客服", "找人工", "要人工", "接人工"):
        if word in text:
            trace.append(f"兜底 → 用户明确要求「{word}」")
            steps.append({"kind": "handoff", "title": "用户要求人工", "detail": f"触发词「{word}」"})
            return f"用户明确要求人工（{word}）"
    for kw in HANDOFF_KEYWORDS:
        if kw in text:
            trace.append(f"兜底 → 转人工关键词「{kw}」")
            steps.append({"kind": "handoff", "title": "风险词触发",
                          "detail": f"检测到「{kw}」，立即转人工，不再解释"})
            return f"检测到「{kw}」"
    # 主播口播承诺：不是"提到主播"就转，而是"主播 + 承诺类动作"才转
    if "主播" in text and any(w in text for w in ("说", "送", "承诺", "答应", "保证", "赠")):
        trace.append("兜底 → 主播口播承诺，需人工确认")
        steps.append({"kind": "handoff", "title": "直播口误风险",
                      "detail": "口播承诺不能由机器人复述确认，转人工"})
        return "主播口播承诺需人工确认"
    for word in ("没解决", "答非所问", "说了半天", "敷衍", "你们到底"):
        if word in text:
            trace.append(f"兜底 → 多轮未解决「{word}」")
            steps.append({"kind": "handoff", "title": "多轮未解决",
                          "detail": f"检测到「{word}」，按业务规则转人工"})
            return f"多轮未解决（{word}）"
    return None


# ============================================================================
# 主流程
# ============================================================================

ORDER_QUERY_RE = re.compile(
    r"(我的|帮我|查一下|查下|查询|查查).{0,8}(订单|快递|物流|包裹|退款)"
    r"|(订单|快递|物流|包裹).{0,6}(到哪|到哪了|在哪|进度|状态|怎么样)"
    r"|退款.{0,4}(进度|到哪)"
)


def is_order_query(text: str) -> bool:
    if any(w in text for w in ("账户", "退到哪个", "退到哪里")):
        return False
    return bool(ORDER_QUERY_RE.search(text))


def is_cancel(text: str) -> bool:
    return any(w in text for w in ("算了", "不用了", "不查了", "不问了", "取消", "没事了", "先这样"))


SELF_SERVICE = "好的～您可以在「我的订单」页查看物流和售后进度，也可以随时回来找我。"

ISSUE_LABELS = {
    "unreceived": "还没收到",
    "signed_not_received": "显示签收但没收到",
    "missing_item": "少件/空包",
    "damaged_wrong": "破损/错发",
    "refund_progress": "退款进度",
}
ISSUE_OPTIONS = ["还没收到", "显示签收没拿到", "少件/空包", "破损/错发"]
VAGUE_ORDER_WORDS = (
    "我的东西", "我的货", "我的包裹呢", "我的快递呢", "我的件呢",
    "东西呢", "货呢", "我的东西到哪了", "我的货到哪了",
    "我的快递到哪了", "我的包裹到哪了", "我的订单到哪了",
)


def parse_issue_type(text: str) -> str | None:
    """把用户对包裹问题的描述归到一个可处理的分支。"""
    t = text.strip()
    if any(w in t for w in ("少件", "少了一", "空包", "包裹是空", "只收到部分", "少了", "缺件")):
        return "missing_item"
    if any(w in t for w in ("破损", "压坏", "摔坏", "坏了", "裂", "碎了", "发错", "错发", "颜色不对", "不是我要的")):
        return "damaged_wrong"
    if any(w in t for w in ("显示签收", "签收没拿到", "签收了没收到", "签收但没", "门口没有", "驿站没有", "没拿到")):
        return "signed_not_received"
    if any(w in t for w in ("退款", "退到", "钱什么时候")):
        return "refund_progress"
    if any(w in t for w in ("没收到", "还没到", "没到", "怎么还没", "物流不动", "没更新", "没动静")):
        return "unreceived"
    return None


def is_vague_order_issue(text: str) -> bool:
    if parse_issue_type(text):
        return False
    return any(w in text for w in VAGUE_ORDER_WORDS)


def is_order_issue_context(text: str) -> bool:
    return any(w in text for w in ("我的东西", "我的货", "我的包裹", "我的快递", "我的订单", "我的件")) \
        or is_vague_order_issue(text)


def friendly_reason(reason: str) -> str:
    """把内部规则原因翻译成用户能看懂、不推诿的说法。"""
    if reason.startswith("分流规则 R1"):
        return "涉及售后/退款，需要专员帮您核实"
    if reason.startswith("分流规则 R2"):
        return "同一问题 48 小时内重复进线，换专员跟进更稳妥"
    if reason.startswith("分流规则 R4"):
        return "订单金额较高，专员跟进更稳妥"
    if reason in ("未能识别意图", "我帮您转接专员进一步确认"):
        return "这个问题需要专员进一步确认"
    if reason.startswith("检测到"):
        return "涉及投诉/风险，需要专员马上处理"
    return reason


def build_summary(ctx: dict, text: str, reason: str) -> list[str]:
    product = PRODUCT_BY_SKU.get(ctx.get("sku"))
    order = find_order(ctx.get("order_no"))
    summary = [f"咨询内容：{text}", f"触发原因：{friendly_reason(reason)}"]
    if ctx.get("order_no"):
        summary.append(f"订单：{ctx['order_no']} · {ctx.get('order_status', '')}")
    if order and order.get("refund"):
        summary.append(f"退款：{order['refund']['stage']}，预计 {order['refund']['eta']} 到账")
    if product:
        summary.append(f"商品：{product['name']}（{product['sku']}）")
    if ctx.get("days_since_sign") is not None:
        summary.append(f"签收：{ctx['days_since_sign']} 天")
    if ctx.get("issue_type"):
        summary.append(f"问题类型：{ISSUE_LABELS.get(ctx['issue_type'], ctx['issue_type'])}")
    if ctx.get("repeated_48h"):
        summary.append("标签：48 小时内重复进线")
    return summary



# ============================================================================
# 场景风格层：同一套事实与政策，按场景切换语气
# ============================================================================

SCENE_META = {
    "presale": {"label": "售前咨询", "note": "热情、主动推荐、给选项"},
    "aftersale": {"label": "售后处理", "note": "先共情、克制、只陈述政策"},
    "complaint": {"label": "投诉安抚", "note": "共情、先接情绪再讲流程"},
    "shipping": {"label": "催发货", "note": "简洁、给确定时间、不解释太多"},
    "smalltalk": {"label": "闲聊/挽回", "note": "轻松、有记忆点"},
    "general": {"label": "通用", "note": "按知识库回答"},
}

RELATED_SKUS = {
    "P1": ["P4", "P5"],
    "P2": ["P6", "P3"],
    "P3": ["P2", "P6"],
    "P4": ["P1"],
    "P5": ["P1"],
    "P6": ["P2", "P3"],
    "P7": ["P1", "P4"],
}
SIMILAR_SKU = {"P1": "P7", "P7": "P1", "P2": "P3", "P3": "P2"}
RELATED_WHY = {
    "P1": "杯刷清洁杯盖和吸管更方便",
    "P2": "礼盒包装送礼更有仪式感",
    "P3": "搭配定制刻字项链，一套更有记忆点",
    "P4": "适配儿童保温杯，清洁杯盖和吸管更省心",
    "P5": "适配 500ml 杯型，出门防摔防烫",
    "P6": "送礼时加个礼盒和贺卡，更有心意",
    "P7": "同系列大容量，适合出门时间更长的场景",
}


def fmt_num(value) -> str:
    try:
        f = float(value)
        return str(int(f)) if f.is_integer() else f"{f:.2f}".rstrip("0").rstrip(".")
    except (TypeError, ValueError):
        return str(value)


def offer_line(ctx: dict) -> str:
    """只引用知识库里已有的活动，不编造折扣。"""
    if (ctx.get("amount") or 0) >= 300:
        return "现在下单可享店铺限时优惠哦～我再帮您看看有没有更合适的搭配。"
    return "现在下单可享店铺限时优惠哦～满 300 减 50，我帮您算一下怎么搭配最划算。"


AFTERSALE_FIDS = {
    "F05", "F06", "F11", "F12", "F13", "F16", "F29", "F32", "F33",
    "F34", "F35", "F36", "F37", "F38",
}
SHIPPING_FIDS = {"F01", "F26", "F27"}
PRESALE_FIDS = {"F09", "F10", "F15", "F17", "F28", "F30", "F31"}


def detect_scene(text: str, ctx: dict, res: dict) -> str:
    """从文本、上下文和引擎结果判断当前场景。"""
    t = (text or "").strip()
    fid = (res.get("intent") or {}).get("id")

    if any(k in t for k in HANDOFF_KEYWORDS) or any(
        w in t for w in ("投诉", "曝光", "差评", "假货", "赔偿", "起诉", "举报",
                         "12315", "工商", "律师", "转人工", "人工客服", "真人", "找人工")
    ):
        return "complaint"
    if "主播" in t and any(w in t for w in ("说", "送", "承诺", "答应", "保证", "赠")):
        return "complaint"

    # 纯查物流/订单进度不是售后，别把“到哪了”答成退货政策
    if is_order_query(t) and not any(w in t for w in ("退货", "退款", "售后", "换货", "少件", "空包", "破损", "错发")):
        return "general"

    if fid in AFTERSALE_FIDS or any(
        w in t for w in ("退货", "退款", "换货", "售后", "少件", "空包", "破损",
                         "错发", "显示签收", "签收没收到", "我的东西", "我的快递",
                         "我的包裹", "我的货", "我的订单", "退款进度", "价保",
                         "运费险", "补发", "维修", "保修", "定金", "退定金")
    ):
        return "aftersale"

    if fid in SHIPPING_FIDS or any(
        w in t for w in ("催发货", "催一下", "还没发货", "怎么还不发", "超时未发",
                         "今天能发", "什么时候发货", "多久发货", "预售")
    ):
        return "shipping"

    if fid in PRESALE_FIDS or any(
        w in t for w in ("有货", "库存", "补货", "尺码", "材质", "颜色", "优惠",
                         "便宜", "赠品", "正品", "色差", "适合", "容量", "重量",
                         "保温", "杯盖", "洗碗机", "充电", "续航", "功率", "噪音")
    ):
        return "presale"

    if any(w in t for w in ("在吗", "你好", "您好", "谢谢", "感谢", "好的", "收到",
                             "我再想想", "再考虑", "太贵了", "先不买", "下次再说", "再看看")):
        return "smalltalk"

    return "general"


def apply_scene_style(res: dict, text: str, ctx: dict) -> dict:
    """给回答加场景语气，但不改变事实、路由和转人工判断。"""
    previous_scene = ctx.get("scene")
    scene = detect_scene(text, ctx, res)
    # 多轮里最后一轮常常只是订单号/天数/“算了”；沿用上一轮场景，别把售后聊成通用
    slot_like = bool(re.fullmatch(
        r"(?i)dy\d{8,}|\d{10,}|\d+\s*天|不知道|算了|不用了|不查了|取消",
        (text or "").strip(),
    ))
    if slot_like and previous_scene in SCENE_META:
        scene = previous_scene
    ctx["scene"] = scene
    meta = SCENE_META[scene]
    res["scene"] = scene
    res["scene_label"] = meta["label"]
    res["style_note"] = meta["note"]
    res.setdefault("steps", []).append({
        "kind": "scene",
        "title": f"场景风格 · {meta['label']}",
        "detail": meta["note"],
    })
    res.setdefault("trace", []).append(f"场景风格 → {meta['label']}（{meta['note']}）")

    answer = res.get("answer")
    route = res.get("route")

    if scene == "presale" and answer:
        lead = "" if answer.startswith(("您好", "很抱歉", "不好意思")) else "您好～"
        extra = ""
        low_push = any(k in answer for k in ("暂时没货", "离满 300", "现在下单可享", "满 300 减 50"))
        if not low_push and "您更在意价格" not in answer:
            extra += " 您更在意价格、颜值还是实用性？我帮您挑一个更合适的～"
        res["answer"] = f"{lead}{answer}{extra}"
        res["quick_replies"] = ["看看搭配", "有什么优惠", "转人工"]
    elif scene == "aftersale":
        if answer:
            lead = "" if answer.startswith(("很抱歉", "您好", "不好意思")) else "很抱歉给您添麻烦了，我先帮您确认一下："
            tail = " 是否可退/可换，我帮您按订单页和平台审核结果跟进，有进展第一时间告诉您。"
            res["answer"] = f"{lead}{answer}{tail}"
        elif route == "human":
            res["answer"] = "很抱歉给您带来不好的体验，我先帮您转接售后专员核实，您不用重复描述，订单信息我会一起带过去～"
    elif scene == "complaint":
        if route == "human":
            res["answer"] = "非常理解您的心情，也很抱歉给您带来了不好的体验～我马上帮您转接专员，您不用重复描述，订单信息我会一起带过去。"
        elif answer:
            res["answer"] = f"{answer} 我理解您的心情，如果还有问题我帮您转人工。"
    elif scene == "shipping":
        if answer and "\n\n" in answer:
            res["answer"] = f"收到您的催发货，已经帮您记录加急～{answer}"
        elif answer and "48 小时" in answer:
            res["answer"] = (
                f"收到您的催发货，已经帮您记录加急～{answer} "
                "今天 18:00 前我再帮您确认一次仓库进度，您不用一直盯着～"
            )
        elif answer and "5-7 天" in answer:
            res["answer"] = (
                f"收到您的催发货，已经帮您记录加急～{answer} "
                "今天 18:00 前我再帮您确认一次进度～"
            )
        elif answer:
            res["answer"] = f"收到您的催发货，已经帮您记录加急～{answer}"
        elif route == "human":
            res["answer"] = "收到您的催发货，已经帮您记录加急～我帮您转专员跟进，今天 18:00 前给您一次明确回复。"
        res["quick_replies"] = ["看看搭配", "有什么优惠", "转人工"]
    elif scene == "smalltalk" and answer:
        product = PRODUCT_BY_SKU.get(ctx.get("sku"))
        name = product["name"] if product else "刚才看的商品"
        if "不客气" in answer:
            tail = f"我把{name}的要点再发您一份？" if product else "我把刚才那款的要点再发您一份？"
            res["answer"] = f"{answer} 需要的话，{tail}"
        elif "在的" in answer:
            if product:
                res["answer"] = f"{answer} 上次您看的是{name}，这次想继续看这款吗？"
            else:
                res["answer"] = f"{answer} 这次想继续看刚才那款，还是换个方向？"

    if route == "human" and not res.get("answer"):
        res["answer"] = "非常抱歉，这个问题我帮您转接专员进一步确认，您不用重复描述，相关信息我会一起带过去～"

    return res


def _respond_core(text: str, ctx: dict | None = None, pending: str | None = None,
                  now: datetime | None = None, engine=None) -> dict:
    ctx = dict(ctx or {})
    now = now or datetime.now()
    for _p in PRODUCTS:
        if _p["name"] in text:
            ctx["sku"] = _p["sku"]
            ctx["product_type"] = _p["type"]
            break
    ctx.setdefault("hour", now.hour)
    engine = engine or LocalEngine()
    trace: list[str] = []
    steps: list[dict] = []
    cards: list[dict] = []
    quick: list[str] = []
    resumed_aftersale = False
    resumed_order = False

    def done(**kw):
        base = {
            "route": "bot", "rule": "R5", "answer": None, "ask": None, "pending": None,
            "reason": "", "trace": trace, "steps": steps, "cards": cards,
            "quick_replies": quick, "handoff": None, "intent": None, "ctx": ctx,
        }
        base.update(kw)
        return base

    def handoff(reason: str, rule_id: str = "R5", answer: str | None = None):
        trace.append(f"转人工 → {reason}")
        # 先把上下文交给人工，再清掉订单派生状态，避免后续无关话题被 R1 永久劫持。
        # 快照保留给日志展示：这些是用户信息，不是用户原话。
        summary = build_summary(ctx, text, reason)
        ctx_snapshot = {k: ctx.get(k) for k in (
            "order_no", "order_status", "amount", "days_since_sign", "sku",
            "product_type", "repeated_48h", "issue_type", "hour",
        ) if ctx.get(k) is not None}
        for key in ("order_no", "order_status", "days_since_sign", "amount",
                    "_order_loaded", "order_attempts", "issue_type",
                    "issue_type_attempts", "order_help"):
            ctx.pop(key, None)
        return done(
            route="human", rule=rule_id, reason=reason, answer=answer, pending=None,
            ctx_snapshot=ctx_snapshot,
            handoff={
                "agent": "林晓", "avatar": "林", "eta": "约 30 秒", "queue": 2,
                "reason": reason, "summary": summary,
            },
            quick_replies=["我的订单", "继续咨询"],
        )

    def clear_issue():
        ctx.pop("issue_type", None)
        ctx.pop("issue_type_attempts", None)
        ctx.pop("order_help", None)

    def clarify(question: str, quick_replies: list[str], reason: str = "需求不明确"):
        ctx["unclear_attempts"] = ctx.get("unclear_attempts", 0) + 1
        trace.append(f"澄清 → {reason}（第 {ctx['unclear_attempts']} 次）")
        steps.append({"kind": "slot", "title": "需求不明确",
                      "detail": f"{reason}，先澄清；连续两次仍不明确则转人工"})
        if ctx["unclear_attempts"] >= 2:
            return handoff("多次无法理解您的需求", "R5")
        return done(answer=question, quick_replies=quick_replies)

    def unknown_order(no: str):
        attempts = ctx.get("unknown_order_attempts", 0) + 1
        ctx["unknown_order_attempts"] = attempts
        trace.append(f"订单 → {no} 未查询到（第 {attempts} 次）")
        steps.append({"kind": "knowledge", "title": f"订单 · {no}",
                      "detail": "订单库中没有这个订单号"})
        if attempts >= 2:
            return handoff("多次未查询到订单号", "R5")
        return done(answer=f"抱歉，没有查询到订单号 {no}，麻烦您核对一下是否复制完整；如果订单号没问题，我可以帮您转专员继续查～",
                    quick_replies=["重新输入订单号", "转人工"])

    def order_info(order: dict, intent: str | None = None):
        ctx.pop("unclear_attempts", None)
        ctx.pop("unknown_order_attempts", None)
        if intent is None:
            intent = ctx.pop("order_intent", None)
        else:
            ctx.pop("order_intent", None)
        query = "退款到哪了" if intent == "refund" else "我的快递到哪了"
        answer, card = order_answer(order, query, trace, steps)
        cards.append(card)
        return done(answer=answer, rule="R5",
                    quick_replies=["退款进度", "我要退货", "转人工"])

    def ask_order_for_issue(issue: str | None):
        ctx["order_help"] = True
        if issue:
            ctx["issue_type"] = issue
        return done(
            ask="麻烦您提供一下订单号（例如 DY20261201008），我帮您判断是物流、少件还是破损。",
            pending="order_no",
            quick_replies=["DY20261206001", "DY20261201008", "DY20261128003", "算了"],
        )

    def order_issue_branch(issue: str, order: dict | None):
        """包裹异常的分支动作：能答的答，涉及补发/赔付的只收证并转人工。"""
        label = ISSUE_LABELS.get(issue, issue)
        steps.append({"kind": "rule", "title": f"包裹问题 · {label}",
                      "detail": "先判断订单状态，再决定直接答 / 收证转人工"})
        if order is None:
            return ask_order_for_issue(issue)

        if issue == "refund_progress":
            if order.get("status") in ("售后中", "退款中"):
                return handoff("退款进度需人工核实", "R1",
                               answer="您的订单处于售后/退款流程中，我帮您转人工核实进度。")
            answer, card = order_answer(order, "退款到哪了", trace, steps)
            cards.append(card)
            clear_issue()
            return done(answer=answer, rule="R5", quick_replies=["转人工", "退款多久到账"])

        if issue == "unreceived":
            if order.get("status") in ("待发货", "待付款"):
                if ctx.get("product_type") == "custom":
                    answer = "定制商品正在制作中，预计 5-7 天发出，具体以订单页显示为准。"
                else:
                    f01 = next((f for f in FAQ if f["id"] == "F01"), None)
                    answer = pick_answer(f01, "什么时候发货") if f01 else "仓库会尽快为您安排发货，具体我帮您按订单页确认～"
                cards.append({"type": "order", "order": order})
                clear_issue()
                return done(answer=answer, rule="R5", quick_replies=["退款进度", "我要退货", "转人工"])
            if order.get("status") == "已签收":
                f12 = next((f for f in FAQ if f["id"] == "F12"), None)
                answer = (pick_answer(f12, "显示签收但没收到") if f12
                          else "您好～系统显示已签收，麻烦您先看看家人、门卫或驿站有没有代收；如果都没有，您随时找我，我帮您向快递核查。")
                return handoff("显示签收但未收到，需快递核查", "R5", answer=answer)
            answer, card = order_answer(order, "我的快递到哪了", trace, steps)
            cards.append(card)
            clear_issue()
            return done(answer=answer, rule="R5", quick_replies=["显示签收没拿到", "少件/空包", "转人工"])

        if issue == "signed_not_received":
            f12 = next((f for f in FAQ if f["id"] == "F12"), None)
            answer = (pick_answer(f12, "显示签收但没收到") if f12
                      else "您好～系统显示已签收，麻烦您先看看家人、门卫或驿站有没有代收；如果都没有，您随时找我，我帮您向快递核查。")
            return handoff("显示签收但未收到，需快递核查", "R5", answer=answer)

        if issue == "missing_item":
            f11 = next((f for f in FAQ if f["id"] == "F11"), None)
            answer = (pick_answer(f11, "少发错发") if f11
                      else "麻烦您提供开箱视频或照片，我帮您核实补发或退款；如果是分包裹发货，第二件可能还在运输中～")
            return handoff("少件/空包需人工核实补发", "R5", answer=answer)

        if issue == "damaged_wrong":
            f16 = next((f for f in FAQ if f["id"] == "F16"), None)
            answer = (pick_answer(f16, "质量问题怎么换") if f16
                      else "麻烦您在 15 天内提供问题照片或视频，我帮您核实换货；超过 15 天我帮您提交人工审核，进度我会及时同步～")
            return handoff("破损/错发需人工核实换货", "R5", answer=answer)

        return handoff(f"包裹问题（{label}）需人工核实", "R5")

    # ① 槽位等待期间，明确要人工 / 高危词优先于槽位解析
    if pending and (reason := handoff_reason(text, trace, steps)):
        return handoff(reason, "R5")

    # ② 包裹问题澄清：等待用户选 没收到 / 签收没拿到 / 少件空包 / 破损错发
    if pending == "issue_type":
        if is_cancel(text):
            clear_issue()
            return done(answer="好的～您可以在「我的订单」页查看物流和售后入口，也可以随时回来找我。",
                        quick_replies=["查物流", "我要退货", "转人工"])
        issue = parse_issue_type(text)
        other_intent = bool(engine.classify(text)) or is_order_query(text) or any(
            w in text for w in ("退货", "换货", "发货", "退款", "物流", "订单", "优惠", "发票", "投诉")
        )
        if not issue and other_intent:
            # 用户想办别的事，不再卡在包裹澄清里
            clear_issue()
            pending = None
        elif not issue:
            attempts = int(ctx.get("issue_type_attempts", 0)) + 1
            ctx["issue_type_attempts"] = attempts
            if attempts >= 2:
                return handoff("包裹问题类型不明确，需人工核实", "R5")
            steps.append({"kind": "slot", "title": "仍在等包裹问题类型",
                          "detail": "没听出是哪一种，再给一次选项"})
            return done(ask="没太听明白，您是①还没收到 ②显示签收没拿到 ③少件/空包 ④破损/错发？",
                        pending="issue_type", quick_replies=ISSUE_OPTIONS)
        if issue:
            ctx["issue_type"] = issue
            ctx.pop("issue_type_attempts", None)
            pending = None
            steps.append({"kind": "slot", "title": f"问题类型 · {ISSUE_LABELS[issue]}",
                          "detail": "按包裹异常策略进入对应分支"})

    # ③ 待补充槽位
    if pending == "days":
        if is_cancel(text):
            trace.append("槽位 → 用户取消签收天数追问")
            steps.append({"kind": "slot", "title": "结束签收天数追问",
                          "detail": "用户说「算了」，改为自助售后入口，不再纠缠"})
            return done(answer="好的～您可以在「我的订单」页找到「申请售后」入口，也可以随时回来找我。",
                        quick_replies=["申请退货", "退款多久到账", "转人工"])
        days = parse_days(text)
        if days is None:
            other_intent = bool(engine.classify(text)) or is_order_query(text) or any(
                w in text for w in ("发货", "退款", "物流", "订单", "优惠", "发票", "投诉", "换货")
            )
            if other_intent:
                trace.append("槽位 → 用户转而问其他问题，先结束签收天数追问")
                steps.append({"kind": "slot", "title": "先结束签收天数追问",
                              "detail": "用户问了其他问题，不卡在旧槽位里"})
                pending = None
            else:
                trace.append("槽位 → 仍在等签收天数")
                steps.append({"kind": "slot", "title": "仍在等签收天数",
                              "detail": "没有读出天数，再追问一次"})
                return done(ask="请问您签收几天了？（例如：3 天）", pending="days",
                            quick_replies=["3 天", "7 天", "10 天", "不知道"])
        if days is not None:
            ctx["days_since_sign"] = days
            resumed_aftersale = True
            trace.append(f"槽位 → 补充签收天数 = {days}，恢复原意图（退货）")
            steps.append({"kind": "slot", "title": "槽位已补齐 · 签收天数",
                          "detail": f"{days} 天，继续执行退货规则"})

    if pending == "order_no":
        if is_cancel(text):
            trace.append("槽位 → 用户取消订单号追问")
            steps.append({"kind": "slot", "title": "结束订单号追问",
                          "detail": "用户说「算了」，改为自助查询指引，不再纠缠"})
            clear_issue()
            return done(answer=SELF_SERVICE, quick_replies=["查物流", "查退款", "我要退货"])
        order = find_order(parse_order_no(text))
        if order is None:
            other_intent = bool(engine.classify(text)) or any(
                w in text for w in ("发货", "退款", "物流", "订单", "优惠", "发票", "投诉", "退货", "换货")
            )
            if other_intent:
                ctx.pop("order_attempts", None)
                clear_issue()
                pending = None
                trace.append("槽位 → 用户转而问其他问题，先结束订单号追问")
                steps.append({"kind": "slot", "title": "先结束订单号追问",
                              "detail": "用户问了其他问题，不卡在旧槽位里"})
            else:
                attempts = int(ctx.get("order_attempts", 0)) + 1
                ctx["order_attempts"] = attempts
                if attempts >= 2:
                    trace.append("槽位 → 连续两次未识别订单号，结束追问")
                    steps.append({"kind": "slot", "title": "订单号未识别",
                                  "detail": "连续两次没查到，给自助指引，避免死循环"})
                    clear_issue()
                    return done(answer="不好意思，没有查到该订单，麻烦您核对一下订单号，或在「我的订单」页直接查看物流与售后进度。",
                                quick_replies=["我要退货", "什么时候发货"])
                trace.append("槽位 → 订单号未识别，再给一次机会")
                steps.append({"kind": "slot", "title": "订单号未识别",
                              "detail": f"第 {attempts} 次没查到，请用户核对"})
                return done(ask="不好意思，没有查到对应订单，麻烦您核对一下订单号（例如 DY20261206001）。",
                            pending="order_no",
                            quick_replies=["DY20261206001", "DY20261201008", "DY20261128003", "算了"])
        if order is not None:
            hydrate_order(ctx, order)
            ctx["_order_loaded"] = order["order_no"]
            resumed_order = True
            trace.append(f"槽位 → 订单号 {order['order_no']} 已补齐，带入订单上下文")
            steps.append({"kind": "slot", "title": "槽位已补齐 · 订单号",
                          "detail": f"{order['order_no']} · {order['status']} · {order['item']}"})

    # ③ 带入订单上下文
    # - 对话里直接输入订单号：强制用订单数据（用户此刻的选择优先）
    # - 场景面板已经给了状态/金额/天数：只补空缺，不覆盖手填值
    if not resumed_order:
        order = None
        typed_no = parse_order_no(text)
        if typed_no:
            order = find_order(typed_no)
            if order:
                hydrate_order(ctx, order)
                ctx["_order_loaded"] = order["order_no"]
                ctx.pop("unknown_order_attempts", None)
                resumed_order = True
                steps.append({"kind": "slot", "title": "识别到订单号",
                              "detail": f"{order['order_no']} · {order['status']}"})
    if order is None and ctx.get("order_no"):
        order = find_order(ctx["order_no"])
        if order and ctx.get("_order_loaded") != order["order_no"]:
            hydrate_order(ctx, order, only_missing=True)
            ctx["_order_loaded"] = order["order_no"]
    if not ctx.get("order_no"):
        ctx.pop("_order_loaded", None)

    # ③.5 上一条是搭配推荐时，接住「要 / 不要」这类短回复
    offer = ctx.get("last_offer")
    short_reply = re.fullmatch(
        r"(不要|不用|不需要|不要了|不用了|不了|不加了|先不要|要|需要|可以|好呀|好的|加吧|一起)[。.!！?]*",
        text.strip(),
    )
    if offer and short_reply:
        ctx.pop("last_offer", None)
        if short_reply.group(1) in ("要", "需要", "可以", "好呀", "好的", "加吧", "一起"):
            product = PRODUCT_BY_SKU.get(offer.get("sku"))
            if product:
                cards.append({"type": "product", "product": product})
            return done(answer=f"好呀～那我把{offer['name']}一起记上，结算时您确认一下就好～",
                        rule="R5", quick_replies=["有什么优惠", "转人工"])
        return done(answer="好的～那就不加啦，先按您需要的来。后面想搭配随时跟我说～",
                    rule="R5", quick_replies=["看看搭配", "转人工"])
    if ctx.get("last_offer") and not short_reply:
        ctx.pop("last_offer", None)

    # ④ 分流
    action, rule = route(ctx, trace, steps)
    if action == "human":
        return handoff(f"分流规则 {rule['id']}：{rule['desc']}", rule["id"])

    # ⑤ 高危词 / 用户要求人工 / 多轮未解决
    if reason := handoff_reason(text, trace, steps):
        return handoff(reason, rule["id"])

    # ⑤.5 订单号、入口、歧义类问题：先接住，别让 FAQ 误判
    txt = (text or "").strip()
    typed_unknown = parse_order_no(text)
    if typed_unknown and not find_order(typed_unknown):
        return unknown_order(typed_unknown)

    if any(w in text for w in ("订单在哪看", "订单在哪里看", "订单在哪查看", "订单哪里看", "怎么查看订单")):
        return done(answer="您好～在「我的订单」页就能看到订单状态、物流和售后进度；您把订单号发我，我也可以直接帮您查～",
                    quick_replies=["提供订单号", "转人工"])

    if any(w in text for w in ("订单流程", "流程到哪", "处理到哪", "审核到哪", "售后进度到哪")):
        if order:
            return order_info(order)
        return done(answer="您好～订单流程一般是：待付款 → 待发货 → 已发货 → 已签收；售后则是提交 → 审核 → 处理中 → 完成。您把订单号发我，我帮您看具体到哪一步～",
                    quick_replies=["提供订单号", "转人工"])

    if any(w in text for w in ("商品在哪买", "在哪里买", "在哪买", "哪里买", "在哪下单")):
        product = PRODUCT_BY_SKU.get(ctx.get("sku"))
        if product:
            return done(answer=f"您好～{product['name']}在店铺商品页可以直接选规格下单，当前价格 ¥{product['price']}；需要的话我帮您看看怎么买更合适～",
                        quick_replies=["看看搭配", "有什么优惠", "转人工"])
        return done(answer="您好～在店铺首页或商品页选好规格就能下单；您看的是哪款？我帮您找～",
                    quick_replies=["看看搭配", "转人工"])

    if txt in ("提供订单号", "重新输入订单号", "输入订单号"):
        return done(ask="麻烦您提供一下订单号（例如 DY20261206001），我帮您查～",
                    pending="order_no",
                    quick_replies=["DY20261206001", "DY20261201008", "DY20261128003", "算了"])

    if txt in ("物流到货", "物流在哪", "物流到哪", "查物流"):
        if order:
            return order_info(order, "logistics")
        ctx["order_intent"] = "logistics"
        return done(ask="麻烦您提供一下订单号，我帮您查物流到哪了～", pending="order_no",
                    quick_replies=["DY20261206001", "DY20261201008", "DY20261128003", "算了"])

    if txt in ("退款到账", "退款到哪", "查退款"):
        if order:
            return order_info(order, "refund")
        ctx["order_intent"] = "refund"
        return done(ask="麻烦您提供一下订单号，我帮您查退款到账进度～", pending="order_no",
                    quick_replies=["DY20261201008", "DY20261128003", "算了"])

    arrival = any(w in text for w in ("到了吗", "到了没", "到了没有", "到货了吗", "到货没", "到了嘛", "到没到", "到货了没"))
    if arrival:
        if order:
            refund = bool(order.get("refund")) or "退款" in text or "到账" in text
            return order_info(order, "refund" if refund else "logistics")
        if "退款" in text or "到账" in text:
            ctx["order_intent"] = "refund"
            return done(ask="您好～您是想问退款到账吗？麻烦提供一下订单号，我帮您查～",
                        pending="order_no", quick_replies=["DY20261128003", "转人工"])
        return clarify("您好～您是想问物流到货，还是退款到账？我帮您对应查一下～",
                       ["物流到货", "退款到账", "转人工"], "到了吗")

    if txt in ("在哪", "在哪里", "在哪儿", "在哪呢", "在哪呀"):
        if order:
            return order_info(order)
        return clarify("您好～您是想问商品在哪买、订单在哪看，还是物流到哪？我帮您对应处理～",
                       ["商品在哪买", "订单在哪看", "物流到哪", "转人工"], "在哪")

    # ⑤.6 缺货相似推荐 / 凑单提醒：只在用户明确问到时出现
    stock_words = ("没货", "缺货", "售罄", "买不到", "下架")
    restock_words = ("什么时候补", "补货", "到货提醒", "登记", "通知我", "有货通知")
    asking_stock = any(w in text for w in ("有没有", "还有", "有货吗", "吗"))
    risk_words = ("欺诈", "投诉", "举报", "12315", "赔偿", "曝光", "差评", "假货")
    if (any(w in text for w in stock_words)
            and not any(w in text for w in restock_words)
            and not asking_stock and not any(w in text for w in risk_words)):
        current = PRODUCT_BY_SKU.get(ctx.get("sku"))
        similar_id = SIMILAR_SKU.get(ctx.get("sku"))
        similar = PRODUCT_BY_SKU.get(similar_id) if similar_id else None
        ctx.pop("unclear_attempts", None)
        if similar:
            answer = (f"抱歉，{current['name'] if current else '这款'}暂时没货～"
                      f"同系列的{similar['name']}（{similar['tagline']}，¥{similar['price']}）更接近，"
                      "您看要不要我帮您对比一下？")
            cards.append({"type": "product", "product": similar})
        else:
            answer = "抱歉，这款暂时没货～您看的是哪款？我帮您找相似的替代款～"
        return done(answer=answer, rule=rule["id"], quick_replies=["看看搭配", "转人工"])

    if any(w in text for w in ("还差多少", "差多少", "凑满", "差一点", "还差", "怎么凑单", "凑单还差")):
        ctx.pop("unclear_attempts", None)
        amount = ctx.get("amount")
        if amount is None:
            return done(answer="您好～您当前订单金额大概多少？我帮您算还差多少能满 300 减 50～",
                        rule=rule["id"], quick_replies=["有什么优惠", "转人工"])
        gap = 300 - amount
        if gap <= 0:
            answer = "您好～您当前已经满 300 了，可以直接参与满 300 减 50，我帮您确认一下结算页～"
        elif gap <= 19:
            filler = PRODUCT_BY_SKU["P4"]
            answer = f"您好～您当前 ¥{fmt_num(amount)}，离满 300 减 50 还差 ¥{fmt_num(gap)}，加一件{filler['name']}（¥{filler['price']}）刚好能凑上～"
            cards.append({"type": "product", "product": filler})
        elif gap <= 29:
            filler = PRODUCT_BY_SKU["P5"]
            answer = f"您好～您当前 ¥{fmt_num(amount)}，离满 300 减 50 还差 ¥{fmt_num(gap)}，加一件{filler['name']}（¥{filler['price']}）刚好能凑上～"
            cards.append({"type": "product", "product": filler})
        elif gap <= 48:
            a, b = PRODUCT_BY_SKU["P4"], PRODUCT_BY_SKU["P5"]
            answer = (f"您好～您当前 ¥{fmt_num(amount)}，离满 300 减 50 还差 ¥{fmt_num(gap)}，"
                      f"杯刷套装（¥{a['price']}）+ 杯套（¥{b['price']}）一起刚好能凑上～")
            cards.append({"type": "product", "product": a})
        elif gap <= 50:
            filler = PRODUCT_BY_SKU["P3"]
            answer = f"您好～您当前 ¥{fmt_num(amount)}，离满 300 减 50 还差 ¥{fmt_num(gap)}，可以看看{filler['name']}（¥{filler['price']}）～"
            cards.append({"type": "product", "product": filler})
        else:
            answer = f"您好～您当前 ¥{fmt_num(amount)}，离满 300 减 50 还差 ¥{fmt_num(gap)}，差得有点多，不建议硬凑；有需要我帮您看看更合适的组合～"
        return done(answer=answer, rule=rule["id"], quick_replies=["看看搭配", "转人工"])

    # ⑥ 包裹异常（WISMO）：先看订单状态，再决定直接答 / 澄清 / 收证转人工
    issue = parse_issue_type(text) or ctx.get("issue_type")
    want_help = (is_vague_order_issue(text) or bool(ctx.get("order_help"))
                 or bool(ctx.get("issue_type")))
    if issue and (order or is_order_issue_context(text) or ctx.get("order_help")
                  or ctx.get("issue_type")):
        return order_issue_branch(issue, order)
    if want_help:
        if order is None:
            return ask_order_for_issue(issue if issue in ISSUE_LABELS else None)
        if order.get("status") == "已签收":
            ctx["issue_type_attempts"] = 0
            ctx.pop("order_help", None)
            steps.append({"kind": "slot", "title": "已签收 · 澄清包裹问题类型",
                          "detail": "用 4 个选项区分没收到/签收没拿到/少件空包/破损错发"})
            return done(ask="您好～系统显示已签收，麻烦您看一下是①还没收到 ②显示签收没拿到 ③少件/空包 ④破损/错发？",
                        pending="issue_type", quick_replies=ISSUE_OPTIONS)
        # 待发货 / 运输中：直接答物流或发货时效，不额外追问
        return order_issue_branch("unreceived", order)

    # ⑦ 订单查询缺订单号 → 追问一次
    if is_order_query(text) and not ctx.get("order_no") and not resumed_order:
        ctx.pop("order_attempts", None)
        trace.append("槽位 → 订单查询缺少订单号，先追问")
        steps.append({"kind": "slot", "title": "缺少槽位 · 订单号",
                      "detail": "物流/退款进度需要订单号，先追问一次"})
        return done(ask="麻烦您提供一下订单号（例如 DY20261206001），我帮您查物流和售后进度。",
                    pending="order_no", quick_replies=["DY20261206001", "DY20261201008", "DY20261128003", "算了"])

    # ⑦ 售后规则
    intent_text = "退货" if resumed_aftersale else text
    result = aftersale(intent_text, ctx, trace, steps)
    if result == "__ASK_DAYS__":
        return done(ask="请问您签收几天了？（例如：3 天）", pending="days",
                    quick_replies=["3 天", "7 天", "10 天", "不知道"])
    if result == "__HANDOFF__":
        return handoff("售后已超期，需人工核实", rule["id"])
    if result:
        ctx.pop("unclear_attempts", None)
        exchange = False
        if ctx.get("product_type") != "custom" and ctx.get("days_since_sign") is not None                 and ctx["days_since_sign"] <= 7:
            exchange = ctx.pop("_exchange_request", False)
            if exchange:
                cards.append({"type": "aftersale", "title": "7 天无理由换货", "action": "申请换货",
                              "note": "机器人只发起卡片，不直接退款"})
            else:
                cards.append({"type": "aftersale", "title": "7 天无理由退货", "action": "申请退货",
                              "note": "机器人只发起卡片，不直接退款"})
        return done(answer=result, rule=rule["id"],
                    quick_replies=[("申请换货" if exchange else "申请退货"), "退货运费谁承担", "转人工"])

    # ⑧ 订单查询：已拿到订单号
    if order and (is_order_query(text) or resumed_order):
        intent = ctx.pop("order_intent", None)
        query = "退款到哪了" if (intent == "refund" or "退款" in text) else text
        answer, card = order_answer(order, query, trace, steps)
        cards.append(card)
        return done(answer=answer, rule=rule["id"], quick_replies=["退款进度", "我要退货", "转人工"])

    # ⑫ 流失挽回：轻松、有记忆点
    if any(w in text for w in ("我再想想", "再考虑", "太贵了", "先不买", "下次再说", "再看看")):
        product = PRODUCT_BY_SKU.get(ctx.get("sku"))
        name = product["name"] if product else "这款"
        return done(
            answer=f"没关系～{name}我先帮您记着。您更在意价格还是使用场景？我给您留一个更合适的选择～现在下单还可享店铺限时优惠哦，我帮您算一下怎么买更划算。",
            rule=rule["id"], quick_replies=["给我推荐", "有优惠吗", "转人工"],
        )

    # ⑧.5 搭配推荐 / 优惠咨询：让 quick reply 真的能接住
    if any(w in text for w in ("看看搭配", "怎么搭配", "给我推荐")):
        ctx.pop("unclear_attempts", None)
        current = PRODUCT_BY_SKU.get(ctx.get("sku"))
        related_ids = RELATED_SKUS.get(ctx.get("sku"), [])
        related = PRODUCT_BY_SKU.get(related_ids[0]) if related_ids else None
        if related:
            lead = f"您好～我帮您看了一下，{current['name'] if current else '这款'}可以这样搭："
            why = RELATED_WHY.get(ctx.get("sku"), "一起买更合适")
            others = [PRODUCT_BY_SKU[i]["name"] for i in related_ids[1:] if i in PRODUCT_BY_SKU]
            answer = (f"{lead}{related['name']}（{related['tagline']}，¥{related['price']}），"
                      f"{why}。")
            if others:
                answer += f"另外也可以看看{'、'.join(others)}。"
            answer += "需要的话，我帮您一起加进订单～"
            ctx["last_offer"] = {"name": related["name"], "sku": related["sku"]}
            cards.append({"type": "product", "product": related})
        else:
            answer = (f"您好～同店有儿童保温杯、纯棉 T 恤和定制刻字项链，"
                      f"我可以按您的使用场景帮您挑。{offer_line(ctx)}")
        return done(answer=answer, rule=rule["id"],
                    quick_replies=["有什么优惠", "转人工"])

    if any(w in text for w in ("有什么优惠", "优惠活动", "现在有活动吗")):
        amount = ctx.get("amount")
        if amount is not None and 0 < 300 - amount <= 50:
            gap = 300 - amount
            if gap <= 19:
                filler = PRODUCT_BY_SKU["P4"]
                answer = (f"您好～您当前 ¥{fmt_num(amount)}，离满 300 减 50 还差 ¥{fmt_num(gap)}，"
                          f"可以看看{filler['name']}（¥{filler['price']}）；需要我帮您一起算吗？")
                cards.append({"type": "product", "product": filler})
            elif gap <= 29:
                filler = PRODUCT_BY_SKU["P5"]
                answer = (f"您好～您当前 ¥{fmt_num(amount)}，离满 300 减 50 还差 ¥{fmt_num(gap)}，"
                          f"可以看看{filler['name']}（¥{filler['price']}）；需要我帮您一起算吗？")
                cards.append({"type": "product", "product": filler})
            elif gap <= 48:
                a, b = PRODUCT_BY_SKU["P4"], PRODUCT_BY_SKU["P5"]
                answer = (f"您好～您当前 ¥{fmt_num(amount)}，离满 300 减 50 还差 ¥{fmt_num(gap)}，"
                          f"杯刷套装（¥{a['price']}）+ 杯套（¥{b['price']}）一起刚好能凑上～")
                cards.append({"type": "product", "product": a})
            elif gap <= 50:
                filler = PRODUCT_BY_SKU["P3"]
                answer = (f"您好～您当前 ¥{fmt_num(amount)}，离满 300 减 50 还差 ¥{fmt_num(gap)}，"
                          f"可以看看{filler['name']}（¥{filler['price']}）；需要我帮您一起算吗？")
                cards.append({"type": "product", "product": filler})
            else:
                answer = f"您好～您当前 ¥{fmt_num(amount)}，离满 300 减 50 还差 ¥{fmt_num(gap)}，差得有点多，不建议硬凑～"
        elif amount is not None and amount >= 300:
            answer = "您好～您当前已经满 300，可以直接参与满 300 减 50，我帮您确认一下结算页～"
        else:
            answer = f"您好～{offer_line(ctx)} 您想看的商品我也可以帮您一起算，看看哪套更适合您～"
        return done(answer=answer, rule=rule["id"], quick_replies=["看看搭配", "转人工"])

    # ⑨ 多意图：先答主问题，再答第二个
    parts = [p.strip(" ？?。") for p in re.split(r"[，,。；;]|顺便|另外|还有|再问", text) if p.strip()]
    if len(parts) >= 2:
        hits = []
        for part in parts:
            faq = engine.classify(part)
            if faq and all(faq["id"] != h["id"] for h in hits):
                hits.append(faq)
        if len(hits) >= 2:
            ctx.pop("unclear_attempts", None)
            answers = [pick_answer(f, text) for f in hits]
            if len(answers) > 1:
                answers = [answers[0]] + [strip_tone(a) for a in answers[1:]]
            trace.append("多意图 → " + " + ".join(f"{f['id']}「{f['standard']}」" for f in hits))
            steps.append({"kind": "intent", "title": "识别到多意图",
                          "detail": "先答主问题，再答第二个：" + "、".join(f["standard"] for f in hits)})
            return done(answer="\n\n".join(answers), rule=rule["id"],
                        intent={"id": hits[0]["id"], "name": hits[0]["standard"]},
                        quick_replies=["转人工", "还有别的优惠吗"])

    # ⑩ 单意图 FAQ
    faq = engine.classify(text, trace)
    if faq:
        ctx.pop("unclear_attempts", None)
        if is_expired(faq, now):
            trace.append(f"知识 → {faq['id']} 已过期（valid_to={faq['valid_to']}）")
            steps.append({"kind": "knowledge", "title": f"{faq['id']} · 已过期",
                          "detail": f"valid_to={faq['valid_to']}，改口说活动已结束"})
            return done(answer=f"该活动已于 {faq['valid_to'][:10]} 结束，我帮您看看现在还有哪些优惠～",
                        rule=rule["id"], intent={"id": faq["id"], "name": faq["standard"]},
                        quick_replies=["现在有什么活动", "能便宜点吗"])
        answer = pick_answer(faq, text)
        steps.append({"kind": "knowledge", "title": f"{faq['id']} · {faq['standard']}",
                      "detail": f"命中 FAQ（{faq['category']}），固定答案不让模型自由生成"})
        if faq["id"] == "F05":
            cards.append({"type": "aftersale", "title": "7 天无理由退货", "action": "申请退货",
                          "note": "商品需不影响二次销售、吊牌完整"})
        return done(answer=answer, rule=rule["id"], intent={"id": faq["id"], "name": faq["standard"]},
                    quick_replies=["退货运费谁承担", "退款多久到账", "转人工"])

    # ⑪ 商品属性
    if value := match_attr(text, ctx, trace, steps):
        return done(answer=f"您好～这款的参数是：{value}。需要的话，我也可以帮您看看怎么搭配更合适～", rule=rule["id"],
                    quick_replies=["还有其他颜色吗", "什么时候发货", "转人工"])

    # ⑫ 寒暄 / 道谢：礼貌收尾，不占用人工
    if any(w in text for w in ("谢谢", "感谢", "辛苦", "好的", "收到")) and len(text.strip()) <= 8:
        return done(answer="不客气～还有问题随时找我。", rule=rule["id"],
                    quick_replies=["查物流", "我要退货", "转人工"])
    if text.strip() in ("在吗", "在不在", "你好", "您好") or "在吗" in text:
        return done(answer="在的～我是小禾，查物流、开发票、退换货都可以，您想了解什么？",
                    rule=rule["id"], quick_replies=["什么时候发货", "我要退货", "转人工"])

    # ⑬ 兜底
    trace.append("兜底 → 未识别，转人工")
    return handoff("我帮您转接专员进一步确认", rule["id"])


# ============================================================================
# 会话
# ============================================================================

def respond(text: str, ctx: dict | None = None, pending: str | None = None,
            now: datetime | None = None, engine=None) -> dict:
    """对外入口：核心引擎 + 场景语气层。"""
    res = _respond_core(text, ctx, pending, now, engine)
    return apply_scene_style(res, text, res.get("ctx", ctx or {}))


class Session:
    def __init__(self, engine=None):
        self.ctx: dict = {}
        self.pending: str | None = None
        self.turns: list[str] = []
        self.engine = engine or LocalEngine()

    def ask(self, text: str) -> dict:
        self.turns.append(text)
        res = respond(text, self.ctx, self.pending, engine=self.engine)
        self.ctx = res.get("ctx", self.ctx)
        self.pending = res.get("pending")
        return res

    def reset(self):
        self.ctx = {}
        self.pending = None
        self.turns = []


# ============================================================================
# 评估
# ============================================================================

def evaluate(engine=None, persist: bool = True) -> dict:
    cases = load("cases.json")
    engine = engine or LocalEngine()
    started = time.perf_counter()
    passed, failures, results = 0, [], []
    for c in cases:
        turns = c.get("turns") or [c["text"]]
        session = Session(engine)
        session.ctx.update(c.get("ctx", {}))
        res = None
        for t in turns:
            res = session.ask(t)
        ok = res["route"] == c["expect"]["route"]
        detail = ""
        if ok and c["expect"].get("ask"):
            ok = bool(res.get("ask"))
            detail = "" if ok else "应为追问，实际直接作答"
        if ok and c["expect"].get("contains"):
            if not res.get("answer") or c["expect"]["contains"] not in res["answer"]:
                ok = False
                detail = f"答案缺「{c['expect']['contains']}」"
        if ok and c["expect"].get("contains_all"):
            missing = [x for x in c["expect"]["contains_all"] if not res.get("answer") or x not in res["answer"]]
            if missing:
                ok = False
                detail = "答案缺「" + "、".join(missing) + "」"
        if ok and c["expect"].get("rule"):
            if res.get("rule") != c["expect"]["rule"]:
                ok = False
                detail = f"分流应为 {c['expect']['rule']}，实际 {res.get('rule')}"
        if ok and c["expect"].get("scene"):
            if res.get("scene") != c["expect"]["scene"]:
                ok = False
                detail = f"场景应为 {c['expect']['scene']}，实际 {res.get('scene')}"
        actual = res.get("answer") or (("追问：" + res["ask"]) if res.get("ask") else "（转人工）")
        if not ok:
            detail = detail or f"应为 {c['expect']['route']}，实际 {res['route']}"
            failures.append((c, res, detail))
        passed += ok
        results.append({
            "id": c["id"], "category": c.get("category", "未分类"),
            "text": " / ".join(turns), "turns": turns, "ctx": c.get("ctx", {}),
            "passed": bool(ok), "detail": detail,
            "expected": c["expect"], "actual": actual[:120], "route": res["route"],
            "rule": res.get("rule"), "scene": res.get("scene"),
        })
        if persist:
            store.append(f"eval:{c['id']}", " / ".join(turns), res,
                         {"source": "eval", "case_id": c["id"], "passed": ok,
                          "expected": c["expect"], "actual": actual[:160],
                          "turns": turns, "case_category": c.get("category", "未分类")})

    by_category = {}
    for r in results:
        b = by_category.setdefault(r["category"], {"total": 0, "passed": 0})
        b["total"] += 1
        b["passed"] += int(r["passed"])
    cat_rows = []
    for key in CATEGORY_ORDER + sorted(k for k in by_category if k not in CATEGORY_ORDER):
        if key in by_category:
            b = by_category[key]
            cat_rows.append({"key": key, "total": b["total"], "passed": b["passed"],
                             "rate": round(b["passed"] / b["total"], 3) if b["total"] else 0})
    duration_ms = round((time.perf_counter() - started) * 1000, 1)
    summary = {
        "total": len(cases), "passed": passed,
        "rate": round(passed / len(cases), 3) if cases else 0,
        "engine": getattr(engine, "name", "local"),
        "duration_ms": duration_ms,
        "categories": cat_rows,
        "results": results,
        "failures": [{"id": c["id"], "text": " / ".join(c.get("turns") or [c["text"]]),
                      "why": why,
                      "actual": (res.get("answer") or "（转人工）")[:100]} for c, res, why in failures],
    }

    print(f"评估：{len(cases)} 条用例 · 引擎 = {summary['engine']} · 耗时 {duration_ms}ms")
    print(f"通过 {passed}/{len(cases)} = {passed / len(cases):.1%}" if cases else "没有用例")
    print("按类别：" + " · ".join(f"{r['key']} {r['passed']}/{r['total']}" for r in cat_rows))
    if failures:
        print("\n失败清单：")
        for c, res, why in failures:
            print(f"  · [{c['id']}] {why}")
            print(f"    实际：{(res.get('answer') or '（转人工）')[:80]}")
    else:
        print("（失败用例会自动进网页 /logs 的「待标注」；本次没有失败）")
    return summary


# ============================================================================
# 入口
# ============================================================================

def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--ask")
    ap.add_argument("--chat", action="store_true")
    ap.add_argument("--eval", action="store_true")
    ap.add_argument("--engine", choices=["local", "llm"], default="local")
    ap.add_argument("--days", type=int)
    ap.add_argument("--product", choices=["normal", "custom"], default="normal")
    ap.add_argument("--order-status")
    ap.add_argument("--order-no")
    ap.add_argument("--amount", type=float)
    ap.add_argument("--sku", default="P1")
    ap.add_argument("--logs", action="store_true", help="打印会话日志统计")
    ap.add_argument("--label", nargs="+", metavar=("TURN_ID", "CATEGORY"))
    args = ap.parse_args()

    if args.logs:
        s = store.stats()
        print(f"总轮次 {s['total']}｜转人工率 {s['handoff_rate']:.0%}｜待标注 {s['unlabeled']}")
        print("按路由：", s["by_route"])
        print("按归因：", s["by_category"])
        print("转人工原因 Top5：", s["top_reasons"])
        return 0

    if args.label:
        tid, cat = args.label[0], args.label[1]
        note = " ".join(args.label[2:])
        store.set_label(tid, cat, note)
        print(f"已标注 {tid} → {cat} {note}")
        return 0

    engine = make_engine(args.engine)

    if args.eval:
        summary = evaluate(engine)
        return 0 if not summary["failures"] else 1

    session = Session(engine)
    session.ctx.update({"product_type": args.product, "sku": args.sku})
    if args.days is not None:
        session.ctx["days_since_sign"] = args.days
    if args.order_status:
        session.ctx["order_status"] = args.order_status
    if args.order_no:
        session.ctx["order_no"] = args.order_no
    if args.amount:
        session.ctx["amount"] = args.amount

    def show(res: dict):
        for line in res["trace"]:
            if line:
                print("  -", line)
        if res["route"] == "human":
            print("→ 转人工（" + res.get("reason", "") + "）")
        elif res.get("answer"):
            print("→ 机器人：", res["answer"])
        elif res.get("ask"):
            print("→ 机器人（追问）：", res["ask"])

    if args.ask:
        print("用户：", args.ask)
        res = session.ask(args.ask)
        show(res)
        store.append("cli", args.ask, res)
        return 0

    if args.chat:
        print("输入问题（exit 退出）。上下文：普通商品、白天、正常订单。")
        while True:
            try:
                text = input("用户：").strip()
            except (EOFError, KeyboardInterrupt):
                break
            if text in ("exit", "quit"):
                break
            res = session.ask(text)
            show(res)
            store.append("cli", text, res)
        return 0

    print("用法：--ask \"问题\" | --eval | --chat [--engine local|llm]")
    return 0


if __name__ == "__main__":
    sys.exit(main())
