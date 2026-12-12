"""Turn what a student says they want to focus on into course topics (table course_topics).

The model normally does this (plan_courses(interests=[...])). These word lists are the safety net
when it does not, and they also map the model's own words ("operating system", "ML") onto the
topic names stored in the database. Chinese words are included because students may answer in Chinese.
"""
import re

ANY = "any"
SYNONYMS: dict[str, list[str]] = {
    "hardware": ["hardware", "computer architecture", "architecture", "embedded", "electronics", "electronic",
                 "circuit", "circuits", "chip", "chips", "ic design", "vlsi", "fpga", "硬體", "硬件", "計算機結構",
                 "電子", "電路", "晶片", "嵌入式"],
    "semiconductors": ["semiconductors", "semiconductor", "devices", "device", "process", "半導體", "元件", "製程"],
    "signals": ["signals", "signal", "signal processing", "communication", "communications", "wireless", "rf",
                "訊號", "信號", "通訊", "無線"],
    "networking": ["networking", "network", "networks", "internet", "iot", "網路", "網絡", "物聯網"],
    "systems": ["systems", "system", "operating system", "operating systems", "os", "compiler", "系統", "作業系統"],
    "programming": ["programming", "coding", "code", "software", "software engineering", "程式", "寫程式",
                    "程式設計", "編程", "軟體", "軟件"],
    "algorithms": ["algorithms", "algorithm", "data structures", "data structure", "演算法", "算法", "資料結構"],
    "ai": ["ai", "artificial intelligence", "machine learning", "machine-learning", "ml", "deep learning",
           "computer vision", "nlp", "人工智慧", "人工智能", "機器學習", "深度學習"],
    "data": ["data", "data science", "database", "databases", "big data", "data mining", "資料", "數據", "資料庫",
             "大數據"],
    "security": ["security", "cybersecurity", "cyber security", "cryptography", "hacking", "資安", "資訊安全", "密碼學"],
    "math": ["math", "maths", "mathematics", "calculus", "linear algebra", "statistics", "probability", "數學",
             "微積分", "線性代數", "統計", "機率"],
    "science": ["science", "physics", "chemistry", "optics", "electromagnetics", "物理", "化學", "光學", "電磁"],
    "mechanics": ["mechanics", "mechanical", "dynamics", "fluid", "fluids", "thermodynamics", "heat transfer",
                  "machine design", "力學", "機械", "流體", "熱力學", "熱傳"],
    "manufacturing": ["manufacturing", "machining", "materials", "fabrication", "製造", "加工", "材料"],
    "control": ["control", "automation", "robot", "robots", "robotics", "mechatronics", "sensors", "控制", "自動化",
                "機器人", "機電"],
    "image": ["image", "images", "image processing", "graphics", "computer graphics", "video", "multimedia",
              "game", "games", "animation", "vr", "virtual reality", "影像", "圖學", "遊戲", "動畫", "多媒體"],
    "web": ["web", "website", "websites", "frontend", "front-end", "backend", "back-end", "e-commerce", "網頁",
            "網站", "前端", "後端"],
    "energy": ["energy", "renewable", "power", "electric vehicle", "ev", "hydrogen", "能源", "綠能", "電動車"],
    "design": ["design", "visual design", "product design", "drawing", "art", "arts", "creative", "設計", "美術",
               "藝術", "繪圖", "創意"],
    "business": ["business", "management", "marketing", "economics", "finance", "enterprise", "商業", "管理",
                 "行銷", "經濟", "財務", "企業"],
    "lab": ["lab", "labs", "laboratory", "hands-on", "practice", "project", "projects", "實驗", "實作", "專題"],
}
ANY_WORDS = ["anything", "any", "no preference", "whatever", "don't care", "dont care", "doesn't matter",
             "隨便", "都可以", "沒有偏好", "不限"]


def _has(text: str, word: str) -> bool:
    if re.search(r"[一-鿿]", word):                    # Chinese: plain substring
        return word in text
    return re.search(r"(?<![a-z0-9])" + re.escape(word) + r"(?![a-z0-9])", text) is not None


def extract_interests(text: str) -> list[str]:
    """'I want to strengthen my hardware skills' -> ['hardware']; '想加強硬體' -> ['hardware'];
    'machine learning and databases' -> ['ai', 'data'];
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


# 整句剛好是某個主題或同義詞（例如 "ai"、"machine learning"、"網路"）時回傳該主題
def topic_of_phrase(text: str) -> str | None:
    """'Artificial Intelligence' -> 'ai'; 'network' -> 'networking'; 'Calculus (I)' -> None (a course title)."""
    t = re.sub(r"\s+", " ", (text or "").strip().lower())
    for topic, words in SYNONYMS.items():
        if t == topic or t in words:
            return topic
    return None
