"""Ziwei Doushu live integration: strict datetime trigger, full ziwei.jtworld.cn API client (parse + chart + interpret), and dedicated reading/feedback logger."""
from __future__ import annotations

import json
import os
import re
import time
import uuid
from collections import deque
from pathlib import Path
from typing import Any, Deque, Dict, List, Optional, Tuple

import aiohttp

ZIWEI_API_BASE = os.getenv("ZIWEI_API_BASE", "https://ziwei.jtworld.cn").rstrip("/")

# Compact numeric birth datetime: YYYYMMDDHHMM or YYYYMMDDHH (e.g. 199506151430)
_COMPACT_DT_RE = re.compile(
    r"(?<!\d)(19\d{2}|20\d{2})(0[1-9]|1[0-2])(0[1-9]|[12]\d|3[01])([01]\d|2[0-3])([0-5]\d)?(?!\d)"
)

# Strict regex components requiring explicit Year + Month + Day + Hour (supports full-width colon ：)
_YEAR_RE = re.compile(r"(?:19\d{2}|20\d{2})\s*[年\-/.]|(?<!\d)\d{2}\s*年")
_MONTH_RE = re.compile(
    r"(?:1[0-2]|0?[1-9])\s*月|(?:正|冬|腊|[一二三四五六七八九十]{1,2})\s*月|(?:19\d{2}|20\d{2})[\-/.](?:1[0-2]|0?[1-9])[\-/.]"
)
_DAY_RE = re.compile(
    r"(?:3[01]|[12]\d|0?[1-9])\s*[日号]|(?:初[一二三四五六七八九十]|十[一二三四五六七八九]?|廿[一二三四五六七八九]?|二十[一二三四五六七八九]?|三十)|[\-/.](?:1[0-2]|0?[1-9])[\-/.](?:3[01]|[12]\d|0?[1-9])(?:\D|$)"
)
_HOUR_RE = re.compile(
    r"[子丑寅卯辰巳午未申酉戌亥]\s*时|(?:2[0-3]|1\d|0?\d)\s*[点时](?:\s*\d{1,2}\s*分?)?|(?:2[0-3]|1\d|0?\d)\s*[:：]\s*[0-5]\d"
)

_FEEDBACK_POS = ("准", "真准", "好准", "太准", "确实", "说中", "神了", "厉害", "符合", "一模一样", "就是这样", "对极了", "谢谢", "感谢", "牛")
_FEEDBACK_NEG = ("不准", "不太准", "不对", "不像", "差远了", "扯", "瞎说", "完全不是", "胡说")


def normalize_birth_text(text: str) -> str:
    """Normalize full-width colons and compact 10/12-digit datetimes for ziwei.jtworld.cn /api/parse-birth."""
    t = text.strip().replace("：", ":")

    def _repl(m: re.Match) -> str:
        y, mo, d, h, mi = m.group(1), m.group(2), m.group(3), m.group(4), m.group(5) or "00"
        return f"{y}年{int(mo)}月{int(d)}日 {h}:{mi}"

    return _COMPACT_DT_RE.sub(_repl, t)


def has_explicit_birth_datetime(text: str) -> bool:
    """Return True only when text explicitly contains Year, Month, Day, and Hour."""
    t = text.strip()
    if len(t) < 6:
        return False
    if _COMPACT_DT_RE.search(t):
        return True
    return bool(
        _YEAR_RE.search(t)
        and _MONTH_RE.search(t)
        and _DAY_RE.search(t)
        and _HOUR_RE.search(t)
    )


def detect_dimension(text: str) -> str:
    """Map user query to exact DIMENSION_KEYS on https://ziwei.jtworld.cn."""
    if any(k in text for k in ("事业", "工作", "升职", "职场", "创业", "官禄", "前途")):
        return "事业"
    if any(k in text for k in ("财", "钱", "发财", "投资", "赚钱", "暴富")):
        return "财运"
    if any(k in text for k in ("感情", "恋爱", "婚姻", "桃花", "对象", "脱单", "夫妻", "姻缘")):
        return "感情"
    if any(k in text for k in ("健康", "身体", "疾厄")):
        return "健康"
    if any(k in text for k in ("大运", "流年", "今年", "明年", "运势")):
        return "大运"
    return "格局总评"


def extract_core_interpretation(raw_md: str) -> str:
    """Extract the concise core conclusion from ziwei.jtworld.cn /api/interpret markdown output."""
    if not raw_md:
        return ""
    text = raw_md.strip()
    # Prefer Stage 2 "核心结论" section if present
    for marker in ("## 核心结论", "### 核心结论", "核心结论"):
        idx = text.find(marker)
        if idx != -1:
            sub = text[idx + len(marker):].strip()
            # Drop leading colons/newlines
            sub = re.sub(r"^[:：\s#*\-]+", "", sub)
            if len(sub) >= 40:
                return _clean_md(sub)[:600]
    # Otherwise take the last non-empty summary paragraph or first 500 chars
    return _clean_md(text)[:500]


def _clean_md(md: str) -> str:
    s = re.sub(r"```[\s\S]*?```", "", md)
    s = re.sub(r"^#{1,6}\s*", "", s, flags=re.MULTILINE)
    s = s.replace("**", "").replace("__", "").replace("`", "")
    s = re.sub(r"\n{2,}", "\n", s)
    return s.strip()


def _format_stars(palace: Dict[str, Any]) -> str:
    majors = [
        f"{s['name']}({s['brightness']})" if s.get("brightness") else s["name"]
        for s in palace.get("major_stars", [])
    ]
    if not majors and palace.get("borrowed_stars"):
        majors = [f"借{s['name']}" for s in palace.get("borrowed_stars", [])]
    minors = [
        s["name"]
        for s in palace.get("minor_stars", [])
        if s.get("category") in ("吉", "煞")
    ][:4]
    parts = []
    if majors:
        parts.append("主星:" + "、".join(majors))
    else:
        parts.append("空宫")
    if minors:
        parts.append("辅煞:" + "、".join(minors))
    if palace.get("si_hua"):
        parts.append("四化:" + "、".join(palace["si_hua"]))
    return " ".join(parts)


def summarize_chart(chart: Dict[str, Any]) -> Dict[str, Any]:
    """Extract concise structured summary for display, narration, and logging."""
    derived = chart.get("derived", {})
    inp = chart.get("input", {})
    greg = inp.get("gregorian", {})
    palaces: List[Dict[str, Any]] = chart.get("palaces", [])
    by_name = {p.get("name"): p for p in palaces}

    ming = next((p for p in palaces if p.get("is_ming")), by_name.get("命宫", {}))
    shen = next((p for p in palaces if p.get("is_shen")), {})
    guan = by_name.get("官禄", {})
    cai = by_name.get("财帛", {})
    qian = by_name.get("迁移", {})
    fuqi = by_name.get("夫妻", {})

    gender_cn = "男" if inp.get("gender") == "male" else "女"
    birth_str = (
        f"{greg.get('year')}年{greg.get('month')}月{greg.get('day')}日 "
        f"{greg.get('hour'):02d}:{greg.get('minute', 0):02d} ({gender_cn})"
    )
    lunar = derived.get("lunar", {})
    lunar_str = (
        f"农历{lunar.get('year')}年{'闰' if lunar.get('is_leap') else ''}"
        f"{lunar.get('month')}月{lunar.get('day')}日 {derived.get('ganzhi', {}).get('hour', '')}"
    )

    sihua = chart.get("sihua", {})
    sihua_str = "，".join(f"{k}:{v}" for k, v in sihua.items())

    prompt_text = (
        f"生辰：{birth_str} / {lunar_str}\n"
        f"干支：{derived.get('ganzhi', {}).get('year', '')}年 "
        f"{derived.get('ganzhi', {}).get('month', '')}月 "
        f"{derived.get('ganzhi', {}).get('day', '')}日 {derived.get('ganzhi', {}).get('hour', '')}\n"
        f"五行局：{derived.get('wuxing_ju', '')} | 命宫({ming.get('zhi', '')}) | 身宫({shen.get('name', '')}/{shen.get('zhi', '')})\n"
        f"生年四化：{sihua_str}\n"
        f"命宫：{_format_stars(ming)}\n"
        f"官禄宫(事业)：{_format_stars(guan)}\n"
        f"财帛宫(财运)：{_format_stars(cai)}\n"
        f"迁移宫(外缘)：{_format_stars(qian)}\n"
        f"夫妻宫(感情)：{_format_stars(fuqi)}"
    )

    ming_majors = [s["name"] for s in ming.get("major_stars", [])] or [
        f"借{s['name']}" for s in ming.get("borrowed_stars", [])
    ]
    return {
        "birth_str": birth_str,
        "lunar_str": lunar_str,
        "wuxing_ju": derived.get("wuxing_ju", ""),
        "ming_zhi": ming.get("zhi", ""),
        "shen_name": shen.get("name", ""),
        "ming_stars": "、".join(ming_majors) or "空宫",
        "sihua_str": sihua_str,
        "prompt_text": prompt_text,
    }


async def fetch_ziwei_chart_and_interpret(
    text: str, dimension: str
) -> Optional[Tuple[Dict[str, Any], Dict[str, Any], Dict[str, Any], str]]:
    """Call https://ziwei.jtworld.cn to:
    1) parse birth text (/api/parse-birth)
    2) generate authoritative 12-palace chart (/api/charts)
    3) fetch authoritative RAG interpretation (/api/interpret)

    Returns (parsed_birth, chart_json, summary, site_core_interpretation) or None.
    """
    norm_text = normalize_birth_text(text)
    headers = {"Content-Type": "application/json", "User-Agent": "dafeiyu-live/1.0"}
    try:
        async with aiohttp.ClientSession(headers=headers) as sess:
            # 1. Parse birth
            async with sess.post(
                f"{ZIWEI_API_BASE}/api/parse-birth",
                json={"text": norm_text[:200]},
                timeout=aiohttp.ClientTimeout(total=15),
            ) as r1:
                if r1.status != 200:
                    print(f"[Ziwei] parse-birth HTTP {r1.status}")
                    return None
                parsed = await r1.json()
            if not parsed.get("ok"):
                return None
            year, month, day, hour = (
                parsed.get("year"),
                parsed.get("month"),
                parsed.get("day"),
                parsed.get("hour"),
            )
            if any(v is None for v in (year, month, day, hour)):
                return None

            payload = {
                "year": int(year),
                "month": int(month),
                "day": int(day),
                "hour": int(hour),
                "minute": int(parsed.get("minute") or 0),
                "gender": parsed.get("gender") if parsed.get("gender") in ("male", "female") else "male",
            }

            # 2. Build chart from ziwei.jtworld.cn
            async with sess.post(
                f"{ZIWEI_API_BASE}/api/charts",
                json=payload,
                timeout=aiohttp.ClientTimeout(total=15),
            ) as r2:
                if r2.status != 200:
                    err = await r2.text()
                    print(f"[Ziwei] charts HTTP {r2.status}: {err[:200]}")
                    return None
                chart = await r2.json()

            summary = summarize_chart(chart)

            # 3. Fetch authoritative RAG interpretation from ziwei.jtworld.cn
            site_core = ""
            try:
                async with sess.post(
                    f"{ZIWEI_API_BASE}/api/interpret",
                    json={"chart": chart, "dimension": dimension},
                    timeout=aiohttp.ClientTimeout(total=55),
                ) as r3:
                    if r3.status == 200:
                        raw_interpret = await r3.text()
                        site_core = extract_core_interpretation(raw_interpret)
                    else:
                        print(f"[Ziwei] interpret HTTP {r3.status}")
            except Exception as ie:
                print(f"[Ziwei] interpret timeout/error (will fallback to chart summary): {ie}")

            summary["site_interpretation"] = site_core
            return payload, chart, summary, site_core
    except Exception as e:
        print(f"[Ziwei] API error: {e}")
        return None


class ZiweiLogger:
    """Dedicated logger for Ziwei Doushu readings and audience feedback."""

    def __init__(self, logs_root: Path) -> None:
        self.dir = logs_root / "ziwei"
        self.dir.mkdir(parents=True, exist_ok=True)
        self.user_sessions: Dict[str, Dict[str, Any]] = {}
        self.recent_records: Deque[Dict[str, Any]] = deque(maxlen=50)
        self._load_today()

    def _today_paths(self) -> Tuple[Path, Path]:
        date_str = time.strftime("%Y-%m-%d")
        return self.dir / f"ziwei_{date_str}.log", self.dir / f"ziwei_{date_str}.jsonl"

    def _load_today(self) -> None:
        _, jsonl_path = self._today_paths()
        if not jsonl_path.exists():
            return
        try:
            for line in jsonl_path.read_text(encoding="utf-8").splitlines()[-50:]:
                if line.strip():
                    self.recent_records.appendleft(json.loads(line))
        except Exception as e:
            print(f"[ZiweiLog] load error: {e}")

    def log_reading(
        self,
        user: str,
        danmu: str,
        birth: Dict[str, Any],
        dimension: str,
        summary: Dict[str, Any],
        site_interpretation: str,
        cc_reply: str,
    ) -> str:
        chart_id = f"zw_{int(time.time())}_{uuid.uuid4().hex[:6]}"
        now_ts = time.time()
        date_str = time.strftime("%Y-%m-%d")
        time_str = time.strftime("%H:%M:%S")
        entry = {
            "type": "reading",
            "chart_id": chart_id,
            "date": date_str,
            "time": time_str,
            "user": user,
            "danmu": danmu,
            "birth": birth,
            "birth_str": summary.get("birth_str", ""),
            "wuxing_ju": summary.get("wuxing_ju", ""),
            "ming_stars": summary.get("ming_stars", ""),
            "sihua": summary.get("sihua_str", ""),
            "dimension": dimension,
            "site_interpretation": site_interpretation[:500],
            "cc_reply": cc_reply,
            "feedbacks": [],
        }
        self.user_sessions[user] = {
            "chart_id": chart_id,
            "ts": now_ts,
            "birth_str": entry["birth_str"],
            "ming_stars": entry["ming_stars"],
            "entry": entry,
        }
        self.recent_records.appendleft(entry)

        txt_path, jsonl_path = self._today_paths()
        try:
            with txt_path.open("a", encoding="utf-8") as f:
                f.write(
                    f"[{date_str} {time_str}] [排盘解读:{chart_id}] 观众:{user} | 弹幕:{danmu}\n"
                    f"  生辰:{entry['birth_str']} | {entry['wuxing_ju']} | 命宫:{entry['ming_stars']} | 维度:{dimension}\n"
                    f"  网站解读:{site_interpretation[:220].replace(chr(10), ' ')}\n"
                    f"  C.C.口播:{cc_reply}\n"
                )
            with jsonl_path.open("a", encoding="utf-8") as f:
                f.write(json.dumps(entry, ensure_ascii=False) + "\n")
        except Exception as e:
            print(f"[ZiweiLog] write reading error: {e}")
        return chart_id

    def maybe_log_feedback(self, user: str, text: str) -> Optional[Dict[str, Any]]:
        """Automatically capture audience feedback after a recent Ziwei reading (within 15 min)."""
        sess = self.user_sessions.get(user)
        if not sess:
            return None
        age = time.time() - sess["ts"]
        if age > 900:
            return None

        sentiment = "neutral"
        is_explicit_fb = False
        if any(k in text for k in _FEEDBACK_NEG):
            sentiment = "negative"
            is_explicit_fb = True
        elif any(k in text for k in _FEEDBACK_POS):
            sentiment = "positive"
            is_explicit_fb = True

        if not is_explicit_fb and age > 180:
            return None

        return self.log_feedback(
            chart_id=sess["chart_id"],
            user=user,
            feedback_text=text,
            sentiment=sentiment,
            source="danmu_auto",
        )

    def log_feedback(
        self,
        chart_id: str,
        user: str,
        feedback_text: str,
        sentiment: str = "neutral",
        source: str = "manual",
    ) -> Dict[str, Any]:
        date_str = time.strftime("%Y-%m-%d")
        time_str = time.strftime("%H:%M:%S")
        fb = {
            "type": "feedback",
            "chart_id": chart_id,
            "date": date_str,
            "time": time_str,
            "user": user,
            "feedback": feedback_text,
            "sentiment": sentiment,
            "source": source,
        }
        for rec in self.recent_records:
            if rec.get("type") == "reading" and rec.get("chart_id") == chart_id:
                rec.setdefault("feedbacks", []).append(fb)
                break
        self.recent_records.appendleft(fb)

        txt_path, jsonl_path = self._today_paths()
        try:
            with txt_path.open("a", encoding="utf-8") as f:
                f.write(
                    f"[{date_str} {time_str}] [用户反馈:{chart_id}] 观众:{user} | 倾向:{sentiment} | 来源:{source} | 内容:{feedback_text}\n"
                )
            with jsonl_path.open("a", encoding="utf-8") as f:
                f.write(json.dumps(fb, ensure_ascii=False) + "\n")
        except Exception as e:
            print(f"[ZiweiLog] write feedback error: {e}")
        return fb

    def list_recent(self, limit: int = 20) -> List[Dict[str, Any]]:
        return list(self.recent_records)[:limit]
