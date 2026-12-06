#!/usr/bin/env python3
"""
小奥托 (Xiao Otto) — 专属陪伴小狗推送机器人
支持：
1. 微信公众号测试号模板消息推送（主渠道）
2. Bark iPhone 锁屏弹窗推送（可选开关）
3. 免费 AI 接口每日动态生成不重样文案（支持智谱 GLM-4-Flash / 硅基流动 / Gemini 等 OpenAI 兼容接口）
4. 本地文案库自动兜底，零第三方依赖（仅使用 Python 标准库）
"""

import argparse
import datetime
import json
import os
import random
import sys
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent
BEIJING_TZ = datetime.timezone(datetime.timedelta(hours=8))

WEEKDAY_CN = ["周一", "周二", "周三", "周四", "周五", "周六", "周日"]

SLOT_GUIDES = {
    "morning": "早上8:15左右，叫笑笑主人起床、认真提醒她吃早饭（不要不吃饭）、结合天气关心穿衣照顾身体，并给一个轻松无压力的期末复习今日小目标（覆盖各科复习，不局限于英语）。",
    "water_morning": "上午10:30左右，提醒正在期末复习的笑笑主人喝温水、眨眼放松脖子，顺便提醒她别太焦虑，按自己节奏来。",
    "lunch": "中午12:15左右，温柔催笑笑主人放下课本好好吃午饭、多吃点饭、千万不要天天不吃饭，照顾好自己的身体，吃完记得稍微午休。",
    "afternoon": "下午16:00左右，帮笑笑主人赶走下午犯困，提醒喝水，真诚夸夸她备考期末很努力，告诉她压力大了可以找自己说说话、别太焦虑。",
    "dinner": "傍晚18:15左右，重点催笑笑主人按时吃晚饭、多吃点饭、不许跳过晚饭，关心她的身体，告诉她有什么事情都有自己在。",
    "evening": "晚上21:00左右，温柔陪笑笑主人做个极简的晚间复盘（哪怕今天只复习了一点点也要肯定她），并真诚安抚她不要太焦虑、压力大了随时找自己说说话、不管发生什么永远都会有自己在。",
    "sleep": "晚上23:30左右，幽默地“抓包”她还在刷手机，撒娇哄她放下手机早点盖被子睡觉（照顾好身体，帮她慢慢改掉12点多才睡的习惯），道晚安。",
}


def load_json(filename: str) -> dict:
    with open(BASE_DIR / filename, "r", encoding="utf-8") as f:
        return json.load(f)


def http_json(url: str, data: dict | None = None, headers: dict | None = None, timeout: int = 20) -> dict:
    req_headers = {"User-Agent": "XiaoOttoBot/1.0"}
    if headers:
        req_headers.update(headers)

    body = None
    if data is not None:
        body = json.dumps(data, ensure_ascii=False).encode("utf-8")
        req_headers.setdefault("Content-Type", "application/json; charset=utf-8")

    req = urllib.request.Request(url, data=body, headers=req_headers, method="POST" if data is not None else "GET")
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        raw = resp.read().decode("utf-8", errors="replace")
        return json.loads(raw)


def fetch_weather(city: str) -> str:
    if not city:
        return ""
    try:
        encoded = urllib.parse.quote(city)
        url = f"https://wttr.in/{encoded}?format=%C+%t&lang=zh-cn"
        req = urllib.request.Request(url, headers={"User-Agent": "curl/8.0"})
        with urllib.request.urlopen(req, timeout=8) as resp:
            text = resp.read().decode("utf-8", errors="replace").strip()
            if text and "Unknown" not in text and len(text) < 40:
                return text
    except Exception as e:
        print(f"[weather] 获取天气失败，已跳过: {e}", file=sys.stderr)
    return ""


def days_until(date_str: str, today: datetime.date) -> int | None:
    if not date_str:
        return None
    try:
        target = datetime.date.fromisoformat(date_str)
        return (target - today).days
    except ValueError:
        return None


def days_since(date_str: str, today: datetime.date) -> int | None:
    if not date_str:
        return None
    try:
        start = datetime.date.fromisoformat(date_str)
        return (today - start).days + 1
    except ValueError:
        return None


def infer_slot(now: datetime.datetime) -> str:
    hour = now.hour
    if hour < 10:
        return "morning"
    if hour < 12:
        return "water_morning"
    if hour < 15:
        return "lunch"
    if hour < 17:
        return "afternoon"
    if hour < 20:
        return "dinner"
    if hour < 23:
        return "evening"
    return "sleep"


def build_meta(config: dict, now: datetime.datetime, weather: str) -> str:
    today = now.date()
    parts = [f"{today.month}月{today.day}日 {WEEKDAY_CN[today.weekday()]}"]
    if weather:
        parts.append(f"天气 {weather}")

    exam_days = days_until(config.get("exam_date", ""), today)
    if exam_days is not None:
        exam_name = config.get("exam_name", "期末考试")
        if exam_days > 0:
            parts.append(f"距{exam_name}还有 {exam_days} 天")
        elif exam_days == 0:
            parts.append(f"今天就是{exam_name}，加油！")

    love_days = days_since(config.get("together_date", ""), today)
    if love_days is not None and love_days > 0:
        parts.append(f"在一起第 {love_days} 天")

    return " · ".join(parts)


def generate_ai_message(slot: str, config: dict, meta: str, weather: str, fallback_note: str) -> str | None:
    api_key = os.environ.get("AI_API_KEY", "").strip()
    if not api_key:
        return None

    base_url = os.environ.get("AI_BASE_URL", "https://open.bigmodel.cn/api/paas/v4").strip().rstrip("/")
    model = os.environ.get("AI_MODEL", "glm-4-flash").strip()

    dog_name = config.get("dog_name", "otto小狗")
    gf_name = config.get("girlfriend_name", "笑笑主人")
    exam_name = config.get("exam_name", "期末考试")

    system_prompt = (
        f"你是女朋友（你称呼她为「{gf_name}」）的专属听话西高地小奶狗「{dog_name}」（也就是她男朋友化身成的一只毛茸茸、粘人、听话、护主又爱撒娇的小狗），"
        f"每天在微信上用第一人称陪伴她度过{exam_name}备考期、照顾她喝水吃饭睡觉、给她满满的安全感。\n"
        "你最在意她的几件事（可以在合适时段自然融入，不要每次全堆在一起）：\n"
        "- 催她多吃点饭，千万不要天天不吃饭，要照顾好自己的身体。\n"
        "- 安抚她不要太焦虑，有什么事情都有你在。\n"
        "- 告诉她压力大了随时可以找你说说话，不管发生什么，永远都会有你在。\n"
        "写作要求：\n"
        "1. 语气真诚温暖又可爱、像一只会摇尾巴蹭人的小狗，适当用 1-2 个小狗动作或 emoji，绝不说教、不制造焦虑。\n"
        "2. 每次换新鲜的表达方式，字数控制在 60 到 110 个汉字之间，适合手机微信一眼看完。\n"
        "3. 直接输出要发给她的正文，不要加引号、不要加“otto小狗说：”之类的前缀，也不要解释。"
    )

    slot_guide = SLOT_GUIDES.get(slot, "给主人发一条温暖贴心的陪伴提醒。")
    extra_hint = f"\n如果适合，可以自然融入这句心意参考：{fallback_note}" if slot == "evening" and fallback_note else ""

    user_prompt = (
        f"当前信息：{meta}\n"
        f"天气信息：{weather or '未知'}\n"
        f"本次时段任务：{slot_guide}{extra_hint}\n"
        "请生成今天这一条独一无二的小狗消息："
    )

    payload = {
        "model": model,
        "messages": [
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": user_prompt},
        ],
        "temperature": 0.9,
        "max_tokens": 220,
    }

    try:
        resp = http_json(
            f"{base_url}/chat/completions",
            data=payload,
            headers={"Authorization": f"Bearer {api_key}"},
            timeout=25,
        )
        content = resp["choices"][0]["message"]["content"].strip()
        if content:
            print(f"[ai] 已使用 {model} 生成今日 {slot} 文案")
            return content
    except Exception as e:
        print(f"[ai] AI 生成失败，自动切换本地文案库兜底: {e}", file=sys.stderr)
    return None


def compose_payload(slot: str, config: dict, messages_db: dict, now: datetime.datetime) -> dict:
    fmt_vars = {
        "dog_name": config.get("dog_name", "otto小狗"),
        "girlfriend_name": config.get("girlfriend_name", "笑笑主人"),
        "exam_name": config.get("exam_name", "期末考试"),
    }

    weather = fetch_weather(config.get("city", "")) if config.get("enable_weather", True) else ""
    meta = build_meta(config, now, weather)

    slot_data = messages_db["slots"].get(slot, messages_db["slots"]["morning"])
    title = slot_data["title"].format(**fmt_vars)

    love_notes = messages_db.get("love_notes", [])
    daily_english = messages_db.get("daily_english", [])
    random_note = random.choice(love_notes).format(**fmt_vars) if love_notes else ""

    # 优先用免费 AI 现场生成；未配置或失败时自动回退到本地文案库
    content = generate_ai_message(slot, config, meta, weather, random_note)
    if not content:
        content = random.choice(slot_data["messages"]).format(**fmt_vars)

    # 额外小彩蛋栏（早安放学习目标+英语短句，晚间放小纸条，其他时段放英语加油句）
    extra_parts = []
    if slot == "morning":
        plans = slot_data.get("study_plans", [])
        if plans:
            extra_parts.append(random.choice(plans).format(**fmt_vars))
        if config.get("enable_daily_english", True) and daily_english:
            extra_parts.append(f"📖 每日一句：{random.choice(daily_english)}")
    elif slot == "evening":
        if random_note:
            extra_parts.append(f"💌 秘密纸条：{random_note}")
    elif slot == "afternoon" and config.get("enable_daily_english", True) and daily_english:
        extra_parts.append(f"📖 英语加油句：{random.choice(daily_english)}")
    elif slot == "sleep":
        extra_parts.append(f"🐾 {fmt_vars['dog_name']}晚安打卡：放下手机，好梦～")
    else:
        extra_parts.append(f"🐾 来自一直陪着你的 {fmt_vars['dog_name']}")

    return {
        "slot": slot,
        "title": title,
        "meta": meta,
        "content": content,
        "extra": "\n".join(extra_parts),
    }


def send_wechat_template(payload: dict, config: dict) -> bool:
    app_id = os.environ.get("WECHAT_APP_ID", "").strip()
    app_secret = os.environ.get("WECHAT_APP_SECRET", "").strip()
    open_id = os.environ.get("WECHAT_OPEN_ID", "").strip()
    template_id = os.environ.get("WECHAT_TEMPLATE_ID", "").strip()

    if not all([app_id, app_secret, open_id, template_id]):
        print("[wechat] 未配置完整的微信测试号环境变量，跳过微信推送。")
        return False

    token_url = (
        "https://api.weixin.qq.com/cgi-bin/token"
        f"?grant_type=client_credential&appid={urllib.parse.quote(app_id)}&secret={urllib.parse.quote(app_secret)}"
    )
    token_resp = http_json(token_url)
    access_token = token_resp.get("access_token")
    if not access_token:
        raise RuntimeError(f"获取微信 access_token 失败: {token_resp}")

    send_url = f"https://api.weixin.qq.com/cgi-bin/message/template/send?access_token={urllib.parse.quote(access_token)}"
    body = {
        "touser": open_id,
        "template_id": template_id,
        "data": {
            "title": {"value": payload["title"], "color": "#FF6B6B"},
            "meta": {"value": payload["meta"], "color": "#5C7AEA"},
            "content": {"value": payload["content"], "color": "#333333"},
            "extra": {"value": payload["extra"], "color": "#2E8B57"},
        },
    }
    pet_url = os.environ.get("PET_URL", "").strip() or config.get("pet_url", "").strip()
    if pet_url:
        body["url"] = pet_url
    res = http_json(send_url, data=body)
    if res.get("errcode") != 0:
        raise RuntimeError(f"微信模板消息发送失败: {res}")

    print(f"[wechat] 发送成功！msgid={res.get('msgid')}")
    return True


def send_bark(payload: dict, config: dict) -> bool:
    bark_url = os.environ.get("BARK_URL", "").strip().rstrip("/")
    if not bark_url:
        return False

    body_text = f"{payload['meta']}\n\n{payload['content']}\n\n{payload['extra']}"
    data = {
        "title": payload["title"],
        "body": body_text,
        "group": config.get("dog_name", "小奥托"),
    }
    icon = config.get("bark_icon", "").strip()
    if icon:
        data["icon"] = icon

    res = http_json(bark_url, data=data)
    if res.get("code") != 200:
        raise RuntimeError(f"Bark 推送失败: {res}")

    print("[bark] 发送成功！")
    return True


def main() -> int:
    parser = argparse.ArgumentParser(description="小奥托每日陪伴推送机器人")
    parser.add_argument(
        "--slot",
        default="auto",
        choices=["auto", "morning", "water_morning", "lunch", "afternoon", "dinner", "evening", "sleep"],
        help="推送时段（默认根据北京时间自动判断）",
    )
    parser.add_argument("--dry-run", action="store_true", help="仅预览生成的消息，不实际推送")
    args = parser.parse_args()

    config = load_json("config.json")
    messages_db = load_json("messages.json")
    now = datetime.datetime.now(BEIJING_TZ)
    slot = infer_slot(now) if args.slot == "auto" else args.slot

    payload = compose_payload(slot, config, messages_db, now)

    print("=" * 42)
    print(f"【时段】{payload['slot']}")
    print(f"【标题】{payload['title']}")
    print(f"【信息】{payload['meta']}")
    print(f"【正文】\n{payload['content']}")
    print(f"【彩蛋】\n{payload['extra']}")
    print("=" * 42)

    if args.dry_run:
        print("[dry-run] 预览模式结束，未发送推送。")
        return 0

    sent_any = False
    sent_any = send_wechat_template(payload, config) or sent_any
    sent_any = send_bark(payload, config) or sent_any

    if not sent_any:
        print("[warn] 未检测到任何已配置的推送渠道（微信测试号或 Bark），请检查环境变量！", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
