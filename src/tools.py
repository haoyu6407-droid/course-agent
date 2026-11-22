import json
import re
from pathlib import Path

DATA_PATH = Path(__file__).resolve().parent.parent / "data" / "courses.json"

with open(DATA_PATH, "r", encoding="utf-8") as f:
    DB = json.load(f)


def normalize_course_name(raw_name: str) -> str:
    """清除多餘空白與全/半形括號備註，並將常見縮寫正規化。"""
    cleaned = re.sub(r"\s+", "", raw_name.strip())
    cleaned = re.sub(r"[（(].*?[)）]", "", cleaned)
    return DB["aliases"].get(cleaned, cleaned)


def query_course_db(keyword: str = "", category: str = "") -> str:
    """工具 1：查詢課程資料庫。"""
    norm_kw = normalize_course_name(keyword) if keyword else ""
    results = []

    for course in DB["courses"]:
        match_kw = (
            not norm_kw
            or norm_kw.lower() in course["id"].lower()
            or norm_kw in course["name"]
        )
        match_cat = not category or course["category"] == category.lower()

        if match_kw and match_cat:
            results.append(course)

    if not results:
        return json.dumps(
            {
                "status": "not_found",
                "message": f"查無符合關鍵字「{keyword}」的課程，請確認課名是否正確或提供課程代碼。",
            },
            ensure_ascii=False,
        )

    return json.dumps({"status": "success", "courses": results}, ensure_ascii=False)


def audit_credits(
    admission_year: str,
    completed_courses: list[str],
    target_course: str = "",
) -> str:
    """工具 2：確定性學分檢核與先修條件比對工具。"""
    year_str = str(admission_year).strip()
    if year_str not in DB["graduation_rules"]:
        return json.dumps(
            {
                "status": "error",
                "message": f"資料庫尚無 {year_str} 入學年度之畢業門檻，目前支援年度：{list(DB['graduation_rules'].keys())}",
            },
            ensure_ascii=False,
        )

    rule = DB["graduation_rules"][year_str]
    course_by_id = {c["id"]: c for c in DB["courses"]}
    course_by_name = {c["name"]: c for c in DB["courses"]}

    earned = {"required": 0, "elective": 0, "total": 0}
    completed_ids = set()
    unrecognized = []

    for item in completed_courses:
        norm = normalize_course_name(item)
        matched = course_by_id.get(norm.upper()) or course_by_name.get(norm)
        if not matched:
            unrecognized.append(item)
            continue
        if matched["id"] not in completed_ids:
            completed_ids.add(matched["id"])
            earned[matched["category"]] += matched["credits"]
            earned["total"] += matched["credits"]

    result = {
        "status": "success",
        "admission_year": year_str,
        "earned_credits": earned,
        "remaining_credits": {
            "required": max(0, rule["required"] - earned["required"]),
            "elective": max(0, rule["elective"] - earned["elective"]),
            "total": max(0, rule["total"] - earned["total"]),
        },
        "unrecognized_courses": unrecognized,
    }

    if target_course:
        norm_target = normalize_course_name(target_course)
        target_obj = course_by_id.get(norm_target.upper()) or course_by_name.get(norm_target)
        if not target_obj:
            result["prerequisite_check"] = {
                "status": "not_found",
                "message": f"找不到目標課程「{target_course}」，無法檢核先修條件。",
            }
        else:
            missing = [
                f"{pid} ({course_by_id[pid]['name']})"
                for pid in target_obj["prerequisites"]
                if pid not in completed_ids
            ]
            result["prerequisite_check"] = {
                "target_course": f"{target_obj['id']} {target_obj['name']}",
                "eligible": len(missing) == 0,
                "missing_prerequisites": missing,
            }

    return json.dumps(result, ensure_ascii=False)