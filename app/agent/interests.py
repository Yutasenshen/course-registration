"""Turn what a student says they want to focus on into course topics (table course_topics).

The model normally does this (plan_courses(interests=[...])). These word lists are the safety net
when it does not, and they also map the model's own words ("operating system", "ML") onto the
topic names stored in the database. Chinese words are included because students may answer in Chinese.
"""
import re

ANY = "any"
SYNONYMS: dict[str, list[str]] = {
    "hardware": ["hardware", "computer architecture", "architecture", "embedded", "electronics", "circuit",
                 "chip", "硬體", "硬件", "計算機結構", "電子", "晶片", "嵌入式"],
    "systems": ["systems", "system", "operating system", "operating systems", "os", "系統", "作業系統"],
    "low-level": ["low-level", "low level", "底層"],
    "concurrency": ["concurrency", "parallel", "並行", "平行"],
    "networking": ["networking", "network", "networks", "網路", "網絡"],
    "internet": ["internet", "網際網路"],
    "ai": ["ai", "artificial intelligence", "人工智慧", "人工智能"],
    "machine-learning": ["machine-learning", "machine learning", "ml", "deep learning", "機器學習", "深度學習"],
    "math": ["math", "maths", "mathematics", "linear algebra", "數學", "線性代數"],
    "data": ["data", "data science", "statistics", "資料", "數據", "統計"],
    "databases": ["databases", "database", "資料庫"],
    "sql": ["sql"],
    "web": ["web", "website", "websites", "網頁", "網站"],
    "frontend": ["frontend", "front-end", "front end", "前端"],
    "backend": ["backend", "back-end", "back end", "server", "後端"],
    "programming": ["programming", "coding", "code", "程式", "寫程式", "程式設計", "編程"],
    "algorithms": ["algorithms", "algorithm", "演算法", "算法"],
    "software": ["software", "software engineering", "軟體", "軟件", "軟體工程"],
    "teamwork": ["teamwork", "team", "團隊"],
    "language": ["language", "nlp", "natural language", "語言", "自然語言"],
}
ANY_WORDS = ["anything", "any", "no preference", "whatever", "don't care", "dont care", "doesn't matter",
             "隨便", "都可以", "沒有偏好", "不限"]


def _has(text: str, word: str) -> bool:
    if re.search(r"[一-鿿]", word):                    # Chinese: plain substring
        return word in text
    return re.search(r"(?<![a-z0-9])" + re.escape(word) + r"(?![a-z0-9])", text) is not None


def extract_interests(text: str) -> list[str]:
    """'I want to strengthen my hardware skills' -> ['hardware']; '想加強硬體' -> ['hardware'];
    'anything is fine' -> ['any']; nothing recognised -> []."""
    t = (text or "").lower()
    found = [topic for topic, words in SYNONYMS.items() if any(_has(t, w) for w in words)]
    if found:
        return found
    return [ANY] if any(_has(t, w) for w in ANY_WORDS) else []


def normalize(interests) -> list[str]:
    """The model's keywords -> topic names. Unknown words are kept (lower-case) so the reply can say so."""
    if isinstance(interests, str):
        interests = re.split(r"[,/;]| and ", interests)
    out: list[str] = []
    for raw in interests or []:
        word = str(raw).strip().lower()
        if not word:
            continue
        mapped = extract_interests(word) or [word.replace(" ", "-")]
        for m in mapped:
            if m not in out:
                out.append(m)
    if ANY in out and len(out) > 1:
        out.remove(ANY)
    return out
