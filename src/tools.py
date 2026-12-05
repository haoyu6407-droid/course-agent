import difflib
import json
import re
from functools import partial
from pathlib import Path
from typing import Optional

DATA_PATH = Path(__file__).resolve().parent.parent / "data" / "courses.json"

with open(DATA_PATH, "r", encoding="utf-8") as f:
    DB = json.load(f)

ENGLISH_ALIASES = {
    "data structure": "資料結構",
    "data structures": "資料結構",
    "ds": "資料結構",
    "algorithm": "演算法設計",
    "algorithms": "演算法設計",
    "algorithm design": "演算法設計",
    "computer graphics": "電腦圖學",
    "graphics": "電腦圖學",
    "cg": "電腦圖學",
    "database": "資料庫系統",
    "database system": "資料庫系統",
    "database systems": "資料庫系統",
    "dbms": "資料庫系統",
    "db": "資料庫系統",
}


def _strip_parens(name: str) -> str:
    cleaned = re.sub(r"[\(\（].*?[\)\）]", "", str(name)).strip()
    return re.sub(r"\s+", " ", cleaned)


def _normalize_id(text: str) -> str:
    return re.sub(r"[\s\-_]+", "", str(text)).upper()


def _clean_admission_year(raw_year: str) -> str:
    text = str(raw_year).strip()
    match = re.search(r"(1\d{2})", text)
    return match.group(1) if match else text


def _normalize_baseline(name: str) -> str:
    cleaned = re.sub(r"[\(\（].*?[\)\）]", "", str(name)).strip()
    cleaned = re.sub(r"\s+", "", cleaned)
    return DB.get("aliases", {}).get(cleaned, cleaned)


def _resolve_course_enhanced(query: str):
    """回傳 (course_dict | None, match_method, score, suggestion_course | None)"""
    cleaned = _strip_parens(query)
    if not cleaned:
        return None, "empty", 0.0, None

    id_norm = _normalize_id(cleaned)
    courses = DB["courses"]
    aliases = DB.get("aliases", {})

    # 1. 清洗後課號精確比對（支援 CS-305、cs 305）
    for c in courses:
        if id_norm == c["id"].upper():
            method = "exact_id" if cleaned.upper() == c["id"].upper() else "cleaned_id"
            return c, method, 1.0, None

    # 2. 英文課名或簡稱對照
    low = cleaned.lower()
    if low in ENGLISH_ALIASES:
        target_name = ENGLISH_ALIASES[low]
        for c in courses:
            if c["name"] == target_name:
                return c, "english_alias", 1.0, None

    # 3. 正式課名或資料庫俗稱精確比對
    no_space = cleaned.replace(" ", "")
    mapped = aliases.get(no_space, no_space)
    for c in courses:
        if mapped == c["name"]:
            method = "alias" if no_space in aliases else "exact_name"
            return c, method, 1.0, None

    # 4. 雙向子字串比對（處理「電腦圖學概論」、「演算法概論」等綴詞變體）
    if len(no_space) >= 2:
        for c in courses:
            if no_space in c["name"]:
                return c, "substring", 0.95, None
            if c["name"] in no_space:
                return c, "fuzzy_substring", 0.90, None
        for alias_key, official_name in aliases.items():
            if len(alias_key) >= 2 and alias_key in no_space:
                for c in courses:
                    if c["name"] == official_name:
                        return c, "fuzzy_alias_substring", 0.85, None

    # 5. difflib 模糊相似度比對（處理錯別字如「資料結購」、「資料庫系通」）
    best_course = None
    best_score = 0.0
    for c in courses:
        candidates = [c["name"]] + [k for k, v in aliases.items() if v == c["name"]]
        for cand in candidates:
            ratio = difflib.SequenceMatcher(None, no_space, cand).ratio()
            if ratio > best_score:
                best_score = ratio
                best_course = c

    if best_score >= 0.65 and best_course is not None:
        return best_course, "fuzzy_similarity", round(best_score, 2), None
    if best_score >= 0.45 and best_course is not None:
        return None, "suggestion_only", round(best_score, 2), best_course

    return None, "not_found", round(best_score, 2), None


def query_course_db(
    keyword: Optional[str] = None,
    category: Optional[str] = None,
    mode: str = "enhanced",
) -> str:
    courses = DB["courses"]

    # ---- Baseline (作業二原版邏輯) ----
    if mode == "baseline":
        results = courses
        if category:
            results = [c for c in results if c["category"] == category]
        if keyword:
            kw_norm = _normalize_baseline(keyword)
            kw_low = kw_norm.lower()
            results = [
                c
                for c in results
                if kw_low in c["id"].lower() or kw_norm in c["name"]
            ]
        if not results:
            return json.dumps(
                {
                    "status": "not_found",
                    "message": f"查無符合關鍵字「{keyword}」的課程，請確認課名是否正確或提供課程代碼。",
                },
                ensure_ascii=False,
            )
        return json.dumps({"status": "success", "courses": results}, ensure_ascii=False)

    # ---- Enhanced (作業三強化邏輯) ----
    filtered = courses
    if category:
        filtered = [c for c in filtered if c["category"] == category]

    if not keyword:
        return json.dumps({"status": "success", "courses": filtered}, ensure_ascii=False)

    matched_course, method, score, suggestion = _resolve_course_enhanced(keyword)
    if matched_course is not None and (not category or matched_course["category"] == category):
        payload = {"status": "success", "courses": [matched_course], "match_method": method}
        if method not in ("exact_id", "exact_name", "alias", "substring"):
            payload["auto_corrected"] = {
                "original_input": keyword,
                "matched_course": f"{matched_course['id']} {matched_course['name']}",
                "method": method,
                "similarity": score,
            }
        return json.dumps(payload, ensure_ascii=False)

    available = [f"{c['id']} {c['name']}" for c in courses]
    response = {
        "status": "not_found",
        "retryable": False,
        "message": (
            f"資料庫中查無符合「{keyword}」的課程（已完成精確、英文與模糊比對）。"
            "此為確定性查無資料，請勿以縮短關鍵字重複呼叫工具，請直接告知使用者並可列出目前有開設之課程。"
        ),
        "available_courses": available,
    }
    if suggestion is not None:
        response["suggestions"] = [f"{suggestion['id']} {suggestion['name']}"]
    return json.dumps(response, ensure_ascii=False)


def audit_credits(
    admission_year: str,
    completed_courses: list,
    target_course: Optional[str] = None,
    mode: str = "enhanced",
) -> str:
    rules = DB["graduation_rules"]
    courses = DB["courses"]
    course_by_id = {c["id"]: c for c in courses}

    # ---- Baseline (作業二原版邏輯) ----
    if mode == "baseline":
        year_str = str(admission_year).strip()
        if year_str not in rules:
            return json.dumps(
                {
                    "status": "error",
                    "message": f"資料庫尚無 {year_str} 入學年度之畢業門檻，目前支援年度：{list(rules.keys())}",
                },
                ensure_ascii=False,
            )

        completed_ids = set()
        unrecognized = []
        for raw_name in completed_courses:
            norm = _normalize_baseline(raw_name)
            found = None
            for c in courses:
                if norm.upper() == c["id"].upper() or norm == c["name"]:
                    found = c
                    break
            if found:
                completed_ids.add(found["id"])
            else:
                unrecognized.append(raw_name)

        req_earned = sum(course_by_id[cid]["credits"] for cid in completed_ids if course_by_id[cid]["category"] == "required")
        elec_earned = sum(course_by_id[cid]["credits"] for cid in completed_ids if course_by_id[cid]["category"] == "elective")
        total_earned = req_earned + elec_earned

        rule = rules[year_str]
        result = {
            "status": "success",
            "admission_year": year_str,
            "earned_credits": {"required": req_earned, "elective": elec_earned, "total": total_earned},
            "remaining_credits": {
                "required": max(0, rule["required"] - req_earned),
                "elective": max(0, rule["elective"] - elec_earned),
                "total": max(0, rule["total"] - total_earned),
            },
            "unrecognized_courses": unrecognized,
        }

        if target_course:
            norm_t = _normalize_baseline(target_course)
            t_course = next((c for c in courses if norm_t.upper() == c["id"].upper() or norm_t == c["name"]), None)
            if not t_course:
                result["prerequisite_check"] = {"status": "not_found", "target_course": target_course}
            else:
                missing = [
                    f"{pid} {course_by_id[pid]['name']}"
                    for pid in t_course["prerequisites"]
                    if pid not in completed_ids
                ]
                result["prerequisite_check"] = {
                    "target_course": f"{t_course['id']} {t_course['name']}",
                    "eligible": len(missing) == 0,
                    "missing_prerequisites": missing,
                }
        return json.dumps(result, ensure_ascii=False)

    # ---- Enhanced (作業三強化邏輯) ----
    year_str = _clean_admission_year(admission_year)
    if year_str not in rules:
        return json.dumps(
            {
                "status": "error",
                "retryable": False,
                "message": (
                    f"資料庫尚無 {year_str} 入學年度之畢業門檻，目前僅支援年度：{list(rules.keys())}。"
                    "請勿重試，請直接告知使用者系統支援範圍並建議洽詢系辦。"
                ),
                "supported_years": list(rules.keys()),
            },
            ensure_ascii=False,
        )

    completed_ids = set()
    unrecognized = []
    auto_corrected = []

    if str(admission_year).strip() != year_str:
        auto_corrected.append({"input": str(admission_year), "matched": year_str, "method": "cleaned_year"})

    for raw_name in completed_courses:
        found, method, score, suggestion = _resolve_course_enhanced(raw_name)
        if found:
            completed_ids.add(found["id"])
            if method not in ("exact_id", "exact_name", "alias"):
                auto_corrected.append(
                    {
                        "input": raw_name,
                        "matched": f"{found['id']} {found['name']}",
                        "method": method,
                    }
                )
        else:
            entry = {"input": raw_name}
            if suggestion:
                entry["suggestion"] = f"{suggestion['id']} {suggestion['name']}"
            unrecognized.append(entry)

    req_earned = sum(course_by_id[cid]["credits"] for cid in completed_ids if course_by_id[cid]["category"] == "required")
    elec_earned = sum(course_by_id[cid]["credits"] for cid in completed_ids if course_by_id[cid]["category"] == "elective")
    total_earned = req_earned + elec_earned

    rule = rules[year_str]
    result = {
        "status": "success",
        "admission_year": year_str,
        "earned_credits": {"required": req_earned, "elective": elec_earned, "total": total_earned},
        "remaining_credits": {
            "required": max(0, rule["required"] - req_earned),
            "elective": max(0, rule["elective"] - elec_earned),
            "total": max(0, rule["total"] - total_earned),
        },
        "unrecognized_courses": unrecognized,
        "auto_corrected": auto_corrected,
    }

    if target_course:
        t_course, t_method, _, t_sugg = _resolve_course_enhanced(target_course)
        if not t_course:
            pcheck = {"status": "not_found", "retryable": False, "target_course": target_course}
            if t_sugg:
                pcheck["suggestion"] = f"{t_sugg['id']} {t_sugg['name']}"
            result["prerequisite_check"] = pcheck
        else:
            if t_method not in ("exact_id", "exact_name", "alias"):
                auto_corrected.append(
                    {
                        "input": target_course,
                        "matched": f"{t_course['id']} {t_course['name']}",
                        "method": t_method,
                    }
                )
            missing = [
                f"{pid} {course_by_id[pid]['name']}"
                for pid in t_course["prerequisites"]
                if pid not in completed_ids
            ]
            result["prerequisite_check"] = {
                "target_course": f"{t_course['id']} {t_course['name']}",
                "eligible": len(missing) == 0,
                "missing_prerequisites": missing,
            }

    return json.dumps(result, ensure_ascii=False)


def get_tool_map(mode: str = "enhanced") -> dict:
    return {
        "query_course_db": partial(query_course_db, mode=mode),
        "audit_credits": partial(audit_credits, mode=mode),
    }