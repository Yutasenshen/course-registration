"""scripts/build_seed.py: NTUST Excel exports -> db/seed.sql."""
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))
import build_seed as b  # noqa: E402


def test_seed_file_is_up_to_date():
    """db/seed.sql must be exactly what the script builds (run: python scripts/build_seed.py)."""
    sql, stats = b.build()
    assert (ROOT / "db" / "seed.sql").read_text(encoding="utf-8") == sql
    assert stats["sections"] == 528 and stats["courses"] == 404 and not stats["untagged"]
    assert sum(1 for code, _, why in stats["skipped"] if why.startswith("NTU / NTNU")) == 37
    assert sql.isascii()                       # psql on a Windows cp950 console fails on other characters


def test_split_instructors():
    assert b.split_instructors("Cheng-Yi Zhuang,Chen, Yie-Tarng,Liaw, Shien-Kuei") == [
        "Cheng-Yi Zhuang", "Chen, Yie-Tarng", "Liaw, Shien-Kuei"]
    assert b.split_instructors("Kai-Lung Hua,Tai,Wen-Kai") == ["Kai-Lung Hua", "Tai, Wen-Kai"]
    assert b.split_instructors("Lee, ken tsai,,,") == ["Lee, ken tsai"]
    assert b.split_instructors("") == []


def test_rules_from_notes():
    assert b.parity("學號單數／W10演算課，由助教上課") == "odd"
    assert b.parity("Students with an even student ID number") == "even"
    assert b.parity("電資學士班學號雙數") is None                  # another program's rule: not modelled
    assert b.open_to_undergrads("加退選時開放本系大四選課／開放外系研究所選課", "") == (4, True)
    assert b.open_to_undergrads("加退選開放全校大三、大四選修", "") == (3, False)
    assert b.open_to_undergrads("加退選開放本系大四採授權碼選課", "") == (None, True)   # authorization code
    assert b.dept_rules("MI", "限本校資管系學生選課,外系限授權碼選課", "") == [("MI", "only")]
    assert b.dept_rules("MI", "初選限本校資管系學生選課，加退選開放外系選課", "") == []
    assert b.dept_rules("MI", "資訊跨域微學程課程,電機工程系、電子工程系、資訊工程系及資訊管理系學生不得修習本課程", "") == [
        ("ET", "excluded"), ("MI", "excluded"), ("CS", "excluded")]


def test_chinese_notes_are_kept_for_students():
    """The Chinese export's 備註 is stored as written (HTML removed), written as an ASCII U&'' literal."""
    assert b.clean_notes_zh("甲班／英語授課／<B style='color:red'>PBL課程</B> ／／英語授課") == "甲班／英語授課／PBL課程"
    assert b.clean_notes_zh("") == ""
    assert b.qu("限29人") == "U&'\\9650" + "29" + "\\4EBA'"
    assert b.qu("PBL") == "'PBL'" and b.qu(None) == "NULL"
    sql, _ = b.build()
    assert "('CS3009301', 'CS3009', '1151', true, 55, NULL, true, NULL, NULL, U&'\\7532\\73ED')" in sql   # 甲班


def test_sections_that_cannot_be_registered_online_are_left_out():
    assert b.excluded("授權碼方式選課／限23人", "") == "授權碼方式選課"
    assert b.excluded("", "Not available add course online, contact course-offering department")
    assert b.excluded("限機械所在職專班選課", "")
    assert b.excluded("開放工程學院各研究所在職專班選修", "") is None          # also open to others
    assert b.excluded("加退選開放本系大四採授權碼選課", "") is None


def test_general_education_area_and_unit():
    sql, _ = b.build()
    assert "('TCG037', 'TC', 'Wisdom in Classics', 2, 'general', 'C')" in sql
    assert "('DTG008', 'DT', 'Animation Appreciation Analysis and Script Design', 2, 'general', 'C')" in sql
    assert "('TC', NULL, 'Center for General Education')" in sql
    assert "3TG031701" not in sql and "3NG115701" not in sql            # NTU / NTNU: left out


def test_topics_from_titles():
    assert b.topics_for("Operating Systems") == ["systems"]
    assert "hardware" in b.topics_for("Microcomputer Principles and Applications")
    assert "ai" in b.topics_for("Introduction to Artificial Intelligence")
