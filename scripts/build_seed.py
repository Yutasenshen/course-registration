"""Build db/seed.sql from the NTUST course lists in data/ntust/.

    python scripts/build_seed.py            (writes db/seed.sql)

Input (exported from https://querycourse.ntust.edu.tw, term 1151):
  data/ntust/en/<DEPT>.xlsx   English export: titles, instructors, notes shown to users
  data/ntust/en/GEN.xlsx      English export of all general education courses (with their area A-F)
  data/ntust/zh/<DEPT>.xlsx   Chinese export (optional): its notes are more complete, so enrollment
                              rules (department only, odd/even IDs, open to 3rd/4th year) are read from it
Left out (cannot be registered online here): no class time, 0 credits, in-service programs (9xxx),
authorization code only, "not available online", exchange-program-only and foreign-student-only sections,
and the NTU / NTNU general education courses (inter-school registration).
"""
import re
import sys
import unicodedata
from pathlib import Path

from openpyxl import load_workbook

ROOT = Path(__file__).resolve().parent.parent
DATA = ROOT / "data" / "ntust"
OUT = ROOT / "db" / "seed.sql"
TERM = "1151"
PERIOD_OPENS, PERIOD_CLOSES = "2026-12-01 09:00:00+08", "2027-01-31 17:00:00+08"   # default add / drop period
PASSWORD_HASH = "$2b$10$aA75ibejNBAE16RumrXsQePgvL8TTs198Xyom.mq4cUV6LpbRW8.i"   # "demo"

# dept_code (course prefix), id_code (student ID digits 5-6), name
DEPARTMENTS = [
    ("ET", "02", "Electronic and Computer Engineering"),
    ("ME", "03", "Mechanical Engineering"),
    ("MI", "09", "Information Management"),
    ("DT", "10", "Design"),
    ("CS", "15", "Computer Science and Information Engineering"),
    # Units that only offer general education here (no student ID code: no students in the seed)
    ("TC", None, "Center for General Education"),
    ("GE", None, "Humanities and Social Sciences"),
    ("AD", None, "Architecture"),
    ("BA", None, "Business Administration"),
    ("CX", None, "Color Imaging and Illumination"),
    ("EC", None, "EECS Bachelor Program"),
    ("EE", None, "Electrical Engineering"),
    ("IB", None, "Intellectual Property Bachelor Program"),
    ("MB", None, "Management Bachelor Program"),
    ("VE", None, "Digital Learning and Education"),
]
# General education areas (GE Type in the export)
GE_AREAS = {
    "A": "Humanities and Thinking",
    "B": "Contemporary Civilization",
    "C": "Aesthetics and Life Wisdom",
    "D": "Social Cultures and History",
    "E": "Community and Relationship",
    "F": "Nature Science and Life Science",
}
AREA_TOPICS = {"A": "humanities", "B": "society", "C": "arts", "D": "society", "E": "society", "F": "science"}
ZH_DEPT = {"電子": "ET", "機械": "ME", "資管": "MI", "資訊管理": "MI", "設計": "DT", "資工": "CS", "資訊工程": "CS"}

PERIODS = [("0", "07:10", "08:00"), ("1", "08:10", "09:00"), ("2", "09:10", "10:00"), ("3", "10:20", "11:10"),
           ("4", "11:20", "12:10"), ("5", "12:20", "13:10"), ("6", "13:20", "14:10"), ("7", "14:20", "15:10"),
           ("8", "15:30", "16:20"), ("9", "16:30", "17:20"), ("10", "17:30", "18:20"), ("A", "18:25", "19:15"),
           ("B", "19:20", "20:10"), ("C", "20:15", "21:05"), ("D", "21:10", "22:00")]
SLOT_RE = re.compile(r"^([MTWRFSU])(10|[0-9A-D])$")

# Demo students: one bachelor per department, plus one master student. Names and IDs are made up.
STUDENTS = [
    ("B11202012", "Amy Wang"),      # ET, 4th year, even seat
    ("B11315027", "Ben Lee"),       # CS, 3rd year, odd seat
    ("B11403008", "Cathy Chen"),    # ME, 2nd year
    ("B11509031", "David Lin"),     # MI, 1st year
    ("B11310015", "Emma Hsu"),      # DT, 3rd year
    ("M11402005", "Frank Wu"),      # ET master, 1st year
]
# Ben starts with 16 credits (third-year CS courses, no overlaps): adding 3 more hits the 18-credit limit.
DEMO_ENROLLMENTS = [("B11315027", s) for s in ("CS3003301", "CS3004301", "CS3009301", "CS3025301", "CS3026701",
                                               "CS3901701")]

# Course topics for auto-select by interest: (topic, title keywords). Keywords match whole words, lower case.
TOPICS = [
    ("hardware", ["circuit", "circuits", "electronics", "electronic", "microprocessor", "microcomputer",
                  "digital system", "digital systems", "embedded", "vlsi", "integrated circuit", "computer architecture",
                  "computer organization", "logic design", "semiconductor", "device", "devices", "fpga", "chip",
                  "hardware", "measurement", "electrical", "high-frequency"]),
    ("semiconductors", ["semiconductor", "semiconductors", "device", "devices", "solid state", "vlsi",
                        "integrated circuit", "thin film", "vacuum", "sub-micron", "process integration",
                        "nano-fabrication", "micro"]),
    ("signals", ["signal", "signals", "communication", "communications", "wireless", "fiber", "optical",
                 "antenna", "microwave", "rf", "ultrasound", "high-frequency"]),
    ("networking", ["network", "networks", "networking", "internet", "wireless", "communication networks", "iot",
                    "cloud", "networked", "apps"]),
    ("systems", ["operating system", "operating systems", "system programming", "compiler", "compilers",
                 "storage", "distributed", "parallel", "cloud", "embedded", "systems research", "devops"]),
    ("programming", ["programming", "program", "object-oriented", "object oriented", "python", "java", "c++",
                     "software", "coding", "live coding", "computer science", "computers", "devops"]),
    ("algorithms", ["algorithm", "algorithms", "data structure", "data structures", "discrete"]),
    ("ai", ["artificial intelligence", "machine learning", "deep learning", "neural", "ai", "intelligent",
            "computer vision", "pattern recognition", "data mining", "llm", "agent", "agents",
            "reinforcement learning", "human-computer"]),
    ("data", ["data", "database", "databases", "big data", "data mining", "statistics", "statistical",
              "information retrieval", "analytics"]),
    ("security", ["security", "cryptography", "secure", "threat", "penetration", "privacy", "trustworthy"]),
    ("math", ["calculus", "algebra", "mathematics", "probability", "statistics", "differential equations",
              "numerical", "discrete", "engineering mathematics", "linear", "optimization", "reliability"]),
    ("science", ["physics", "chemistry", "electromagnetics", "electromagnetic", "optics", "opto-machtronic",
                 "quantum", "waves", "multiphysics"]),
    ("mechanics", ["mechanics", "dynamics", "statics", "vibration", "vibrations", "kinematics", "fluid",
                   "thermodynamics", "heat transfer", "mechanism", "mechanisms", "machine design", "stress",
                   "flow", "turbulent", "laminar", "railway", "mechanical"]),
    ("manufacturing", ["manufacturing", "machining", "materials", "processes", "fabrication", "precision",
                       "metal", "welding", "casting", "additive", "3d printing", "model making", "molds",
                       "dies", "heat treatment", "metallography", "laser", "coating", "nano-fabrication"]),
    ("control", ["control", "controls", "automation", "automatic", "robot", "robotics", "mechatronics", "servo",
                 "sensors", "sensor", "system identification", "railway", "electric vehicle"]),
    ("image", ["image", "images", "video", "multimedia", "graphics", "game", "games", "vision", "visual",
               "animation", "3d", "virtual reality", "virtual worlds", "immersive"]),
    ("web", ["web", "website", "webpages", "internet", "e-commerce", "electronic commerce", "html", "apps"]),
    ("energy", ["energy", "renewable", "hydrogen", "electric vehicle", "solar", "battery", "power", "sustainable"]),
    ("design", ["design", "drawing", "sketch", "form", "color", "typography", "layout", "photography",
                "illustration", "aesthetics", "creative", "sculpture", "human engineering", "prototype",
                "observation"]),
    ("business", ["management", "business", "marketing", "economics", "accounting", "finance", "enterprise",
                  "commerce", "service", "innovation", "entrepreneurship", "strategy", "organization",
                  "industrial analysis", "technology and life", "ethics"]),
    ("lab", ["laboratory", "lab", "practice", "experiment", "experiments", "project", "workshop"]),
]


# ---------------------------------------------------------------- reading
def read_rows(path: Path) -> list[dict]:
    ws = load_workbook(path, read_only=True).worksheets[0]
    rows = ws.iter_rows(values_only=True)
    header = [str(h).strip() if h is not None else "" for h in next(rows)]
    return [dict(zip(header, r)) for r in rows]


def text(v) -> str:
    return "" if v is None else str(v).strip()


ROOM_WORDS = {"公館校區": "Gongguan Campus ", "棟": ""}


def ascii_text(v: str) -> str:
    """seed.sql stays ASCII (psql on a Windows cp950 console fails on other characters):
    full-width forms -> ASCII, '–' -> '-', known Chinese room words -> English, anything else dropped."""
    v = unicodedata.normalize("NFKC", v or "").replace("–", "-").replace("—", "-")
    for zh, en in ROOM_WORDS.items():
        v = v.replace(zh, en)
    return re.sub(r"\s+", " ", v.encode("ascii", "ignore").decode()).strip()


def merge_continuations(rows: list[dict], code_key: str, time_key: str, room_key: str) -> dict[str, dict]:
    """A row without a course code is another meeting (often another room) of the row above."""
    out: dict[str, dict] = {}
    last = None
    for r in rows:
        code = text(r.get(code_key)).upper()
        if code:
            if code not in out:
                out[code] = {**r, "_meetings": []}
            last = out[code]
        if last is None:
            continue
        times = text(r.get(time_key))
        if times:
            last["_meetings"].append((times, text(r.get(room_key)) or None))
    return out


def clean_notes(raw: str) -> str:
    """English notes for display: no HTML, no Chinese fragments, no empty parts."""
    raw = re.sub(r"<[^>]+>", "", raw or "")
    parts = []
    for part in re.split(r"[／/]", raw):
        part = re.sub(r"[　-〿一-鿿＀-￯]+", " ", part)
        part = re.sub(r"\s+", " ", part).strip(" ,.;")
        if len(part) >= 3 and part not in parts:
            parts.append(part)
    return ascii_text(" / ".join(parts))


def clean_notes_zh(raw: str) -> str:
    """Chinese notes (備註) for display: no HTML, parts separated by ／, no empty or repeated parts."""
    raw = re.sub(r"<[^>]+>", "", raw or "")
    parts = []
    for part in raw.split("／"):
        part = re.sub(r"\s+", " ", part).strip()
        if part and part not in parts:
            parts.append(part)
    return "／".join(parts)


def split_instructors(raw: str) -> list[str]:
    """'Cheng-Yi Zhuang,Chen, Yie-Tarng' -> ['Cheng-Yi Zhuang', 'Chen, Yie-Tarng'].
    The export separates people with ',' but also writes 'Surname, Given-Name' with a comma:
    a piece without a space is a surname and is joined with the next piece."""
    pieces = [p.strip() for p in (raw or "").split(",") if p.strip()]
    names, i = [], 0
    while i < len(pieces):
        p = pieces[i]
        if " " not in p and i + 1 < len(pieces):
            names.append(f"{p}, {pieces[i + 1]}")
            i += 2
        else:
            names.append(p)
            i += 1
    return names


# ---------------------------------------------------------------- rules from notes
EXCLUDE_ZH = ["不開放電腦選課", "限臺巴科大學生修讀", "臺巴交換生課程", "限外籍生選修"]
EXCLUDE_EN = ["not available add course online", "only for exchange student", "course for exchange student",
              "only for in-service", "for foreigner students"]


def excluded(notes_zh: str, notes_en: str) -> str | None:
    parts_zh = [p.strip() for p in re.split(r"[／]", notes_zh or "")]
    parts_en = [p.strip().lower() for p in re.split(r"[／/]", re.sub(r"<[^>]+>", "", notes_en or ""))]
    for p in parts_zh:
        if p.startswith("授權碼方式選課") or any(k in p for k in EXCLUDE_ZH):
            return p
        if p.startswith("限") and "在職專班" in p:            # 限在職專班選修 (not 開放...在職專班選修)
            return p
    for p in parts_en:
        if p.startswith("限") and "在職專班" in p:
            return p
        q = re.sub(r"[^\x00-\x7f]+", "", p).strip()
        if q.startswith("add course with authorization code") or any(k in q for k in EXCLUDE_EN):
            return q
    return None


def parity(notes: str) -> str | None:
    for p in re.split(r"[／/]", notes or ""):
        p = p.strip()
        if p in ("學號單數", "限單號學生選修") or re.search(r"(^|限)\S{0,4}組?學號單號", p) and "不分系" not in p \
                or "odd student id" in p.lower():
            return "odd"
        if p in ("學號雙數", "限雙號學生選修") or re.search(r"(^|限)\S{0,4}組?學號雙號", p) and "不分系" not in p \
                or "even student id" in p.lower():
            return "even"
    return None


def open_to_undergrads(notes_zh: str, notes_en: str) -> tuple[int | None, bool]:
    """Graduate course open to undergraduates during add/drop: (minimum year, own department only)."""
    for p in re.split(r"[／]", notes_zh or ""):
        if "授權碼" in p or "人工" in p or "開放" not in p:
            continue
        own = "本系" in p
        if "大三" in p:
            return 3, own
        if "大四" in p:
            return 4, own
    for p in re.split(r"[／/]", notes_en or ""):
        p = p.lower()
        if not p.strip().startswith("open for") or "authorization" in p or "manually" in p:
            continue
        own = "within this department" in p
        if "junior" in p:
            return 3, own
        if "senior" in p:
            return 4, own
    return None, True


def dept_rules(dept: str, notes_zh: str, notes_en: str) -> list[tuple[str, str]]:
    """[(dept_code, 'only' | 'excluded')] from notes such as 限本校資管系學生選課 or 限設計系學生修讀."""
    rules = []
    for p in re.split(r"[／]", (notes_zh or "") + "／" + (notes_en or "")):
        p = p.strip()
        if not p or p.startswith("初選限") or "開放" in p:
            continue
        m = re.search(r"([一-鿿、及]+系)學生不得修習", p)
        if m:
            for name, code in ZH_DEPT.items():
                if name in m.group(1):
                    rules.append((code, "excluded"))
            continue
        if re.match(r"限(本校)?(本系|資管系|設計系|機械系|電子系|資工系)", p) or p.startswith(("限商設組", "限工設組")):
            rules.append((dept, "only"))
        elif p.startswith("限電資學院"):
            rules += [("ET", "only"), ("CS", "only")]
    seen, out = set(), []
    for r in rules:
        if r not in seen:
            seen.add(r)
            out.append(r)
    return out


def course_topic_list(s: dict) -> list[str]:
    """Title keywords, plus the topic of its general education area (C -> arts, F -> science, ...)."""
    found = topics_for(s["title"])
    extra = AREA_TOPICS.get(s.get("ge_area") or "")
    return found + [extra] if extra and extra not in found else found


def topics_for(title: str) -> list[str]:
    t = " " + re.sub(r"[^a-z0-9+\-]+", " ", title.lower()) + " "
    found = []
    for topic, words in TOPICS:
        if any(f" {w} " in t for w in words):
            found.append(topic)
    return found


# ---------------------------------------------------------------- build
def level_of(course_id: str) -> str:
    """Course number 1xxx-4xxx undergraduate, 5xxx and up graduate, Gxxx general education.
    (Courses from GEN.xlsx are general education whatever their number, e.g. GE3604.)"""
    c = course_id[2]
    return "general" if c == "G" else "undergraduate" if c in "1234" else "graduate"


def q(v) -> str:
    if v is None:
        return "NULL"
    if isinstance(v, bool):
        return "true" if v else "false"
    if isinstance(v, int):
        return str(v)
    return "'" + str(v).replace("'", "''") + "'"


def qu(v) -> str:
    """Text that may hold Chinese as a U&'...' literal (\\XXXX escapes), so seed.sql stays ASCII."""
    if v is None or str(v).isascii():
        return q(v)
    out = []
    for ch in str(v):
        if ch == "'":
            out.append("''")
        elif ch == "\\":
            out.append("\\\\")
        elif ord(ch) < 128:
            out.append(ch)
        else:
            out.append(f"\\{ord(ch):04X}" if ord(ch) <= 0xFFFF else f"\\+{ord(ch):06X}")
    return "U&'" + "".join(out) + "'"


def make_section(code: str, r: dict, dept: str, notes_zh: str, level: str, skipped: list) -> dict | None:
    """One row of an export -> a section dict, or None (and a line in `skipped`) if it is left out."""
    notes_en = text(r.get("Notes"))
    credits = int(float(r.get("Credits") or 0))
    if not r["_meetings"]:
        reason = "no class time"
    elif credits <= 0:
        reason = "0 credits"
    elif code[2] == "9":
        reason = "in-service program"
    else:
        reason = excluded(notes_zh, notes_en)
    if reason:
        skipped.append((code, text(r.get("Course Title")), reason))
        return None
    cap = r.get("Maxi Capacity for NTUST Student during Add/Drop Period  (Maxi Capacity for NTUST Freshman "
                "during Fall Preregistration Period)")
    slots = []
    for times, room in r["_meetings"]:
        for tok in times.split(","):
            m = SLOT_RE.match(tok.strip().upper())
            if not m:
                sys.exit(f"{code}: unknown time slot {tok!r}")
            if (m.group(1), m.group(2)) not in [(d, p) for d, p, _ in slots]:
                slots.append((m.group(1), m.group(2), ascii_text(room) if room else None))
    year, own = open_to_undergrads(notes_zh, notes_en)
    area = text(r.get("GE Type")).upper()
    return {
        "section_id": code, "course_id": code[:6], "dept": dept, "title": ascii_text(text(r.get("Course Title"))),
        "credits": credits, "required": code[6] in "03", "capacity": int(cap or 55), "level": level,
        "ge_area": area if area in GE_AREAS else None,
        "instructors": [ascii_text(n) for n in split_instructors(text(r.get("Instructor")))], "slots": slots,
        "open_year": year if level == "graduate" else None,
        "open_own_dept": own if year and level == "graduate" else True,
        "id_parity": parity(notes_zh or notes_en) or parity(notes_en),
        "dept_rules": dept_rules(dept, notes_zh, notes_en), "notes": clean_notes(notes_en) or None,
        "notes_zh": clean_notes_zh(notes_zh) or None,
    }


def build() -> tuple[str, dict]:
    sections, skipped = [], []
    for dept, id_code, _ in DEPARTMENTS:
        if id_code is None:                       # offers general education only (data/ntust/en/GEN.xlsx)
            continue
        en = merge_continuations(read_rows(DATA / "en" / f"{dept}.xlsx"), "Course Code", "Time", "Location")
        zh_path = DATA / "zh" / f"{dept}.xlsx"
        zh = merge_continuations(read_rows(zh_path), "課程代碼", "節次", "教室") if zh_path.exists() else {}
        for code, r in en.items():
            sec = make_section(code, r, dept, text(zh.get(code, {}).get("備註")), level_of(code[:6]), skipped)
            if sec:
                sections.append(sec)
    dept_instructors = {n for s in sections for n in s["instructors"]}

    # General education: every NTUST unit's courses with their area (GE Type A-F). NTU (3T) and NTNU (3N)
    # courses need an inter-school application and use another time format: left out.
    by_id = {s["section_id"]: s for s in sections}
    known_depts = {d for d, _, _ in DEPARTMENTS}
    gen = merge_continuations(read_rows(DATA / "en" / "GEN.xlsx"), "Course Code", "Time", "Location")
    for code, r in gen.items():
        if code[0].isdigit():
            skipped.append((code, text(r.get("Course Title")), "NTU / NTNU course (inter-school)"))
            continue
        if code in by_id:                        # also in a department export (e.g. DTG008301): add its area
            area = text(r.get("GE Type")).upper()
            by_id[code]["ge_area"] = area if area in GE_AREAS else None
            continue
        if code[:2] not in known_depts:
            sys.exit(f"{code}: add department {code[:2]} to DEPARTMENTS")
        sec = make_section(code, r, code[:2], "", "general", skipped)
        if sec:
            sections.append(sec)

    courses: dict[str, dict] = {}
    for s in sections:
        courses.setdefault(s["course_id"], s)
    # Department instructors keep the numbers they had before general education was added (T0001...).
    first = sorted(dept_instructors, key=str.lower)
    later = sorted({n for s in sections for n in s["instructors"]} - dept_instructors, key=str.lower)
    iid = {n: f"T{i:04d}" for i, n in enumerate(first + later, 1)}
    instructors = first + later

    L = ["-- seed.sql - GENERATED by scripts/build_seed.py from data/ntust/ (NTUST term 1151). Do not edit by hand.",
         "-- Run after schema.sql:  psql -d course_reg -f db/seed.sql",
         "-- Every account's password is \"demo\". Students log in with their student ID, instructors with T0001...,",
         "-- the administrator with admin.",
         "-- Change the student emails to your own test inbox before testing Gmail.", ""]
    L.append("INSERT INTO departments (dept_code, id_code, name) VALUES")
    L.append(",\n".join(f"  ({q(d)}, {q(i)}, {q(n)})" for d, i, n in DEPARTMENTS) + ";\n")
    L.append("INSERT INTO periods (period, sort_order, start_time, end_time) VALUES")
    L.append(",\n".join(f"  ({q(p)}, {n}, {q(a)}, {q(b)})" for n, (p, a, b) in enumerate(PERIODS)) + ";\n")
    L.append("INSERT INTO students (student_id, name, email) VALUES")
    L.append(",\n".join(f"  ({q(s)}, {q(n)}, {q(s.lower() + '@example.edu')})" for s, n in STUDENTS) + ";\n")
    L.append("INSERT INTO instructors (instructor_id, name, email) VALUES")
    L.append(",\n".join(f"  ({q(iid[n])}, {q(n)}, {q(iid[n].lower() + '@example.edu')})" for n in instructors) + ";\n")
    L.append("INSERT INTO users (username, password_hash, role, student_id, instructor_id) VALUES")
    users = [f"  ({q(s)}, {q(PASSWORD_HASH)}, 'student', {q(s)}, NULL)" for s, _ in STUDENTS]
    users += [f"  ({q(iid[n])}, {q(PASSWORD_HASH)}, 'instructor', NULL, {q(iid[n])})" for n in instructors]
    L.append(",\n".join(users) + ";\n")
    L.append("INSERT INTO users (username, password_hash, role, display_name) VALUES")
    L.append(f"  ('admin', {q(PASSWORD_HASH)}, 'admin', 'Registrar Office');\n")
    L.append(f"-- Add / drop period of {TERM} (the administrator can change it). Times are Taipei time (+08).")
    L.append("INSERT INTO registration_periods (term, opens_at, closes_at) VALUES")
    L.append(f"  ({q(TERM)}, {q(PERIOD_OPENS)}, {q(PERIOD_CLOSES)});\n")
    L.append("INSERT INTO ge_areas (area, name) VALUES")
    L.append(",\n".join(f"  ({q(a)}, {q(n)})" for a, n in GE_AREAS.items()) + ";\n")
    L.append("INSERT INTO courses (course_id, dept_code, title, credits, level, ge_area) VALUES")
    L.append(",\n".join(f"  ({q(c)}, {q(s['dept'])}, {q(s['title'])}, {s['credits']}, {q(s['level'])}, "
                        f"{q(s['ge_area'])})" for c, s in sorted(courses.items())) + ";\n")
    topic_rows = [(c, t) for c, s in sorted(courses.items()) for t in course_topic_list(s)]
    L.append("-- Topics for auto-select by interest (generated from title keywords in scripts/build_seed.py).")
    L.append("INSERT INTO course_topics (course_id, topic) VALUES")
    L.append(",\n".join(f"  ({q(c)}, {q(t)})" for c, t in topic_rows) + ";\n")
    L.append("INSERT INTO sections (section_id, course_id, term, required, capacity, open_year, open_own_dept, "
             "id_parity, notes, notes_zh) VALUES")
    L.append(",\n".join(
        f"  ({q(s['section_id'])}, {q(s['course_id'])}, {q(TERM)}, {q(s['required'])}, {s['capacity']}, "
        f"{q(s['open_year'])}, {q(s['open_own_dept'])}, {q(s['id_parity'])}, {q(s['notes'])}, {qu(s['notes_zh'])})"
        for s in sorted(sections, key=lambda s: s["section_id"])) + ";\n")
    L.append("INSERT INTO section_instructors (section_id, instructor_id) VALUES")
    L.append(",\n".join(f"  ({q(s['section_id'])}, {q(iid[n])})"
                        for s in sorted(sections, key=lambda s: s["section_id"]) for n in s["instructors"]) + ";\n")
    L.append("INSERT INTO section_slots (section_id, day, period, room) VALUES")
    L.append(",\n".join(f"  ({q(s['section_id'])}, {q(d)}, {q(p)}, {q(room)})"
                        for s in sorted(sections, key=lambda s: s["section_id"]) for d, p, room in s["slots"]) + ";\n")
    rules = [(s["section_id"], d, r) for s in sorted(sections, key=lambda s: s["section_id"]) for d, r in s["dept_rules"]]
    if rules:
        L.append("INSERT INTO section_dept_rules (section_id, dept_code, rule) VALUES")
        L.append(",\n".join(f"  ({q(a)}, {q(b)}, {q(c)})" for a, b, c in rules) + ";\n")
    L.append("-- Demo: Ben starts with 16 credits, so any 3-credit course hits the 18-credit limit.")
    L.append("INSERT INTO enrollments (student_id, section_id) VALUES")
    L.append(",\n".join(f"  ({q(a)}, {q(b)})" for a, b in DEMO_ENROLLMENTS) + ";")
    stats = {"sections": len(sections), "courses": len(courses), "instructors": len(instructors),
             "topics": len(topic_rows), "rules": len(rules), "skipped": skipped,
             "untagged": [c for c, s in courses.items() if not course_topic_list(s)]}
    return "\n".join(L) + "\n", stats


if __name__ == "__main__":
    sql, stats = build()
    OUT.write_text(sql, encoding="utf-8", newline="\n")
    print(f"wrote {OUT.relative_to(ROOT)}: {stats['sections']} sections, {stats['courses']} courses, "
          f"{stats['instructors']} instructors, {stats['topics']} topics, {stats['rules']} department rules")
    print(f"left out {len(stats['skipped'])} sections:")
    for code, title, why in stats["skipped"]:
        print(f"  {code} {title}: {why}")
    if "-v" in sys.argv:
        print("courses without a topic:", ", ".join(sorted(stats["untagged"])))
