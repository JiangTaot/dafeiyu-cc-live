"""Lightweight real-time tools for C.C.: Weather (Open-Meteo) & Info-Channel Search."""
from __future__ import annotations

import html
import os
import re
import time
import urllib.parse
import xml.etree.ElementTree as ET
from pathlib import Path
from typing import List, Optional, Tuple

import aiohttp
from dotenv import load_dotenv

_PROJECT_ENV = Path(__file__).resolve().parent.parent / ".env"
if _PROJECT_ENV.exists():
    load_dotenv(_PROJECT_ENV, override=False)
_EXTRA_ENV = os.getenv("EXTRA_ENV_PATH", "").strip()
if _EXTRA_ENV and Path(_EXTRA_ENV).exists():
    load_dotenv(_EXTRA_ENV, override=False)

_INFO_CHANNELS_ENV = os.getenv("INFO_CHANNELS_PATH", "").strip()
INFO_CHANNELS_PATH = Path(_INFO_CHANNELS_ENV) if _INFO_CHANNELS_ENV else Path("__disabled_info_channels__")

# Priority authoritative media names extracted from 信息渠道.md
PRIORITY_MEDIA_KEYWORDS = (
    "IT之家", "机器之心", "量子位", "智东西", "雷峰网", "InfoQ", "36氪", "爱范儿", "掘金", "东方财富",
    "澎湃", "新华社", "新华网", "人民网", "央视", "中国政府网", "外交部", "参考消息", "环球网", "联合早报",
    "财新", "第一财经", "华尔街见闻", "经济观察", "路透", "Reuters", "美联社", "AP", "BBC", "卫报", "NHK",
    "OpenAI", "Anthropic", "DeepMind", "Google", "Meta", "Microsoft", "NVIDIA", "Hugging Face", "arXiv",
)

WMO_WEATHER_CODES = {
    0: "晴朗",
    1: "大部晴朗",
    2: "多云",
    3: "阴天",
    45: "有雾",
    48: "冻雾",
    51: "毛毛雨",
    53: "小雨",
    55: "中雨",
    61: "小雨",
    63: "中雨",
    65: "大雨",
    71: "小雪",
    73: "中雪",
    75: "大雪",
    80: "阵雨",
    81: "强阵雨",
    95: "雷阵雨",
}

WEATHER_KEYWORDS = ("天气", "气温", "温度", "几度", "下雨", "下雪", "带伞", "冷不冷", "热不热")
SEARCH_KEYWORDS = (
    "新闻",
    "消息",
    "最新",
    "今天",
    "近期",
    "最近",
    "论文",
    "ai",
    "大模型",
    "新模型",
    "模型",
    "deepseek",
    "gpt",
    "openai",
    "claude",
    "gemini",
    "发布",
    "辟谣",
    "热搜",
    "发生了什么",
    "多少钱",
    "股价",
    "汇率",
    "是什么",
    "是谁",
    "介绍",
)

COMMON_CITIES = [
    "北京", "上海", "广州", "深圳", "杭州", "成都", "重庆", "武汉", "南京",
    "西安", "苏州", "天津", "长沙", "郑州", "青岛", "厦门", "哈尔滨", "沈阳",
    "大连", "昆明", "福州", "合肥", "济南", "太原", "南昌", "南宁", "海口",
    "香港", "台北", "东京", "大阪", "伦敦", "纽约", "巴黎",
]


def load_channel_domains() -> List[str]:
    """Extract authoritative media names/domains from 信息渠道.md."""
    if not INFO_CHANNELS_PATH.exists():
        return []
    try:
        text = INFO_CHANNELS_PATH.read_text(encoding="utf-8")
        domains = re.findall(r"https?://([a-zA-Z0-9.-]+)", text)
        return list(dict.fromkeys(domains))
    except Exception:
        return []


def extract_city(text: str) -> str:
    for city in COMMON_CITIES:
        if city in text:
            return city
    m = re.search(r"([\u4e00-\u9fa5]{2,5})(?:的)?(?:天气|气温|温度|几度|下雨|下雪)", text)
    if m:
        cand = m.group(1)
        if cand not in ("今天", "明天", "现在", "目前", "当地"):
            return cand
    return "北京"


async def fetch_weather(city: str) -> Optional[str]:
    """Query Open-Meteo Geocoding + Forecast API (no key required)."""
    try:
        async with aiohttp.ClientSession() as sess:
            geo_url = (
                "https://geocoding-api.open-meteo.com/v1/search"
                f"?name={urllib.parse.quote(city)}&count=1&language=zh&format=json"
            )
            async with sess.get(geo_url, timeout=aiohttp.ClientTimeout(total=4)) as r:
                if r.status != 200:
                    return None
                geo = await r.json()
                results = geo.get("results") or []
                if not results:
                    return None
                lat = results[0]["latitude"]
                lon = results[0]["longitude"]
                name = results[0].get("name", city)

            fc_url = (
                "https://api.open-meteo.com/v1/forecast"
                f"?latitude={lat}&longitude={lon}"
                "&current=temperature_2m,apparent_temperature,relative_humidity_2m,weather_code,wind_speed_10m"
                "&daily=temperature_2m_max,temperature_2m_min&timezone=auto&forecast_days=1"
            )
            async with sess.get(fc_url, timeout=aiohttp.ClientTimeout(total=4)) as r:
                if r.status != 200:
                    return None
                fc = await r.json()
                cur = fc.get("current", {})
                daily = fc.get("daily", {})
                wcode = int(cur.get("weather_code", 0))
                wdesc = WMO_WEATHER_CODES.get(wcode, "多云")
                temp = cur.get("temperature_2m")
                feel = cur.get("apparent_temperature")
                hum = cur.get("relative_humidity_2m")
                wind = cur.get("wind_speed_10m")
                tmax = (daily.get("temperature_2m_max") or [None])[0]
                tmin = (daily.get("temperature_2m_min") or [None])[0]
                return (
                    f"[出处: Open-Meteo] {name}当前天气：{wdesc}，实时气温 {temp}°C（体感 {feel}°C），"
                    f"今日 {tmin}~{tmax}°C，湿度 {hum}%，风速 {wind} km/h。"
                )
    except Exception as e:
        print(f"[Tools] Weather error: {e}")
        return None


async def fetch_hf_daily_papers() -> Optional[str]:
    """Fetch top 3 Hugging Face Daily Papers (from 信息渠道.md)."""
    try:
        async with aiohttp.ClientSession() as sess:
            async with sess.get(
                "https://huggingface.co/api/daily_papers",
                timeout=aiohttp.ClientTimeout(total=4),
            ) as r:
                if r.status != 200:
                    return None
                items = await r.json()
                top = items[:3]
                lines = []
                for it in top:
                    p = it.get("paper", {})
                    title = p.get("title", "").strip()
                    votes = p.get("upvotes", 0)
                    if title:
                        lines.append(f"- {title} (赞数 {votes})")
                return "今日热门论文（出处：Hugging Face Daily Papers）：\n" + "\n".join(lines) if lines else None
    except Exception:
        return None


async def fetch_ithome_ai(limit: int = 4) -> Optional[str]:
    """Fetch latest tech/AI news from IT之家 RSS (from 信息渠道.md)."""
    try:
        url = "https://www.ithome.com/rss/"
        headers = {"User-Agent": "Mozilla/5.0"}
        async with aiohttp.ClientSession() as sess:
            async with sess.get(url, headers=headers, timeout=aiohttp.ClientTimeout(total=4)) as r:
                if r.status != 200:
                    return None
                xml_text = await r.text()
        root = ET.fromstring(xml_text)
        items = root.findall(".//item")
        ai_kws = ("ai", "人工智能", "大模型", "openai", "claude", "gemini", "deepseek", "qwen", "gpt", "英伟达", "芯片", "模型")
        matched = []
        fallback = []
        for it in items[:40]:
            title = (it.findtext("title") or "").strip()
            if not title:
                continue
            if any(k in title.lower() for k in ai_kws):
                matched.append(f"- [IT之家] {title}")
            elif len(fallback) < limit:
                fallback.append(f"- [IT之家] {title}")
            if len(matched) >= limit:
                break
        picks = matched if matched else fallback
        return "IT之家最新快讯：\n" + "\n".join(picks[:limit]) if picks else None
    except Exception as e:
        print(f"[Tools] IThome error: {e}")
        return None


def _clean_search_query(text: str) -> str:
    q = re.sub(
        r"(今天有什么|最近有什么|有没有什么|关于|请问|帮我查一下|查一下|告诉我|新的消息|消息|是什么|发了一部|发了|一部|的|怎么样|吗|呢|啊|呀|[？?！!。,.，])",
        " ",
        text,
    )
    q = re.sub(r"\s+", " ", q).strip()
    return q or text


async def _bing_rss_once(query: str) -> List[Tuple[int, str]]:
    """Return list of (priority_score, formatted_line)."""
    url = (
        "https://www.bing.com/news/search"
        f"?q={urllib.parse.quote(query)}&format=rss&setlang=zh-hans"
    )
    headers = {
        "User-Agent": (
            "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
            "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
        ),
        "Accept": "application/rss+xml, application/xml, text/xml, */*",
    }
    async with aiohttp.ClientSession() as sess:
        async with sess.get(url, headers=headers, timeout=aiohttp.ClientTimeout(total=4)) as r:
            if r.status != 200:
                return []
            xml_text = await r.text()
    root = ET.fromstring(xml_text)
    items: List[Tuple[int, str]] = []
    for it in root.findall(".//item")[:8]:
        title = (it.findtext("title") or "").strip()
        desc_raw = (it.findtext("description") or "").strip()
        desc = html.unescape(re.sub(r"<[^>]+>", "", desc_raw)).strip()
        src = ""
        for child in it:
            if child.tag.endswith("Source") and child.text:
                src = re.sub(r"\s+on\s+MSN$", "", child.text.strip(), flags=re.IGNORECASE)
                break
        if not title:
            continue
        is_priority = 1 if any(m.lower() in src.lower() or m.lower() in title.lower() for m in PRIORITY_MEDIA_KEYWORDS) else 0
        tag = f"[出处: {src}]" if src else "[出处: 必应新闻]"
        snippet = f" —— {desc[:110]}" if desc else ""
        items.append((is_priority, f"- {tag} {title}{snippet}"))
    # Sort so 信息渠道.md authoritative sources appear first without dropping others
    items.sort(key=lambda x: x[0], reverse=True)
    return items[:4]


async def fetch_tavily_search(query: str) -> Optional[str]:
    """Use Tavily AI Search if TAVILY_API_KEY is configured."""
    api_key = os.getenv("TAVILY_API_KEY", "").strip()
    if not api_key:
        return None
    try:
        async with aiohttp.ClientSession() as sess:
            async with sess.post(
                "https://api.tavily.com/search",
                json={
                    "api_key": api_key,
                    "query": query,
                    "search_depth": "basic",
                    "max_results": 4,
                    "include_answer": True,
                },
                timeout=aiohttp.ClientTimeout(total=6),
            ) as r:
                if r.status != 200:
                    return None
                data = await r.json()
                lines = []
                if data.get("answer"):
                    lines.append(f"- [出处: Tavily AI总结] {data['answer']}")
                for res in data.get("results", [])[:3]:
                    lines.append(f"- [出处: {res.get('title', '网页')}] {res.get('content', '')[:120]}")
                return "AI 全网深度检索：\n" + "\n".join(lines) if lines else None
    except Exception as e:
        print(f"[Tools] Tavily error: {e}")
        return None


async def fetch_bing_news(query: str) -> Optional[str]:
    """Fetch Bing News RSS via www.bing.com with keyword fallback and 信息渠道 priority."""
    try:
        clean_q = _clean_search_query(query)
        scored = await _bing_rss_once(clean_q)
        if not scored:
            eng = re.findall(r"[A-Za-z0-9.-]{2,}", query)
            if eng:
                fb_q = " ".join(eng[:2]) + (" 新模型" if "模型" in query else " 最新")
                scored = await _bing_rss_once(fb_q)
        lines = [line for _, line in scored]
        return "全网新闻检索结果（已优先排序权威信源）：\n" + "\n".join(lines) if lines else None
    except Exception as e:
        print(f"[Tools] Bing news error: {e}")
        return None


async def gather_context(text: str) -> Tuple[str, str]:
    """Detect user intent and return (context_str, tool_used)."""
    low = text.lower()
    now_str = time.strftime("%Y-%m-%d %H:%M (%A)")
    parts = [f"当前时间：{now_str}"]
    used = []

    if any(k in text for k in WEATHER_KEYWORDS):
        city = extract_city(text)
        w = await fetch_weather(city)
        if w:
            parts.append(w)
            used.append("weather")

    if "论文" in text or "arxiv" in low or "hugging" in low:
        papers = await fetch_hf_daily_papers()
        if papers:
            parts.append(papers)
            used.append("hf_papers")

    if any(k in low for k in SEARCH_KEYWORDS) and "weather" not in used:
        tavily = await fetch_tavily_search(text)
        if tavily:
            parts.append(tavily)
            used.append("tavily")
        if any(k in low for k in ("ai", "人工智能", "大模型", "科技")):
            it_news = await fetch_ithome_ai()
            if it_news:
                parts.append(it_news)
                used.append("ithome")
        news = await fetch_bing_news(text)
        if news:
            parts.append(news)
            used.append("bing_news")

    return "\n".join(parts), "+".join(used)
