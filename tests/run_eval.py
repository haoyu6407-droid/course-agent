import json
import os
import statistics
import sys
import time
from pathlib import Path

ROOT_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT_DIR / "src"))

from agent import CourseAgent  # noqa: E402


def percentile(sorted_vals, pct):
    if not sorted_vals:
        return 0.0
    k = (len(sorted_vals) - 1) * (pct / 100.0)
    f = int(k)
    c = min(f + 1, len(sorted_vals) - 1)
    if f == c:
        return sorted_vals[f]
    return sorted_vals[f] + (sorted_vals[c] - sorted_vals[f]) * (k - f)


def compute_latency_stats(records):
    latencies = [r["latency_s"] for r in records]
    s = sorted(latencies)
    raw_mean = statistics.mean(s) if s else 0.0
    p50 = percentile(s, 50)
    p95 = percentile(s, 95)
    max_val = max(s) if s else 0.0

    # 統一使用 Tukey IQR 法則偵測延遲離群值
    q1 = percentile(s, 25)
    q3 = percentile(s, 75)
    iqr = q3 - q1
    upper_bound = q3 + 1.5 * iqr
    kept = [r["latency_s"] for r in records if r["latency_s"] <= upper_bound]
    outliers = [f"{r['id']}({r['latency_s']:.2f}s)" for r in records if r["latency_s"] > upper_bound]
    iqr_mean = statistics.mean(kept) if kept else raw_mean

    return {
        "raw_mean": round(raw_mean, 2),
        "median_p50": round(p50, 2),
        "p95": round(p95, 2),
        "max": round(max_val, 2),
        "iqr_upper_bound": round(upper_bound, 2),
        "iqr_mean": round(iqr_mean, 2),
        "outliers": outliers,
    }


def evaluate_case(case, metrics):
    answer = str(metrics.get("answer", "") or "")
    # 1. 檢查必要關鍵字群組
    kw_ok = all(any(kw in answer for kw in group) for group in case.get("required_groups", []))
    # 2. 檢查禁用關鍵字（避免偽陽性誤修正）
    forbid_ok = all(fw not in answer for fw in case.get("forbidden_keywords", []))
    # 3. 檢查學分計算是否與標準答案一致（若有預期值）
    credit_ok = True
    expected_total = case.get("expected_remaining_total")
    if expected_total is not None:
        credit_ok = False
        audit_res = metrics.get("last_audit_result")
        if isinstance(audit_res, str):
            try:
                audit_res = json.loads(audit_res)
            except Exception:
                audit_res = None
        if isinstance(audit_res, dict) and audit_res.get("status") == "success":
            rem = audit_res.get("remaining_credits", {})
            if rem.get("total") == expected_total:
                credit_ok = True
    return kw_ok and forbid_ok and credit_ok


def run_mode(mode, dataset):
    print(f"\n{'=' * 64}")
    print(f"開始評測模式：{mode.upper()}（共 {len(dataset)} 題，模型：{os.getenv('LLM_MODEL')}）")
    print("=" * 64)

    agent = CourseAgent(mode=mode)

    # 冷啟動預熱（不計入評測數據）
    agent.reset_memory()
    print(f"[{mode}] 執行模型冷啟動預熱...")
    _ = agent.chat_with_metrics("你好")
    agent.reset_memory()

    records = []
    for case in dataset:
        agent.reset_memory()
        t0 = time.perf_counter()
        metrics = agent.chat_with_metrics(case["query"])
        elapsed = time.perf_counter() - t0

        passed = evaluate_case(case, metrics)
        tool_calls = metrics.get("tool_calls", 0)
        tool_ok = metrics.get("tool_successes", 0)
        llm_calls = metrics.get("llm_calls", 0)
        loop_guard = metrics.get("loop_interventions", 0)

        status = "PASS" if passed else "FAIL"
        print(
            f"[{mode}] {case['id']} ({case['category']}) -> {status} | "
            f"LLM Calls: {llm_calls} | Tool OK/All: {tool_ok}/{tool_calls} | "
            f"Loop Guard: {loop_guard} | Latency: {elapsed:.2f}s"
        )
        records.append({
            "id": case["id"],
            "category": case["category"],
            "query": case["query"],
            "passed": passed,
            "llm_calls": llm_calls,
            "tool_calls": tool_calls,
            "tool_ok": tool_ok,
            "loop_interventions": loop_guard,
            "latency_s": round(elapsed, 2),
            "expect_tool_success": case.get("expect_tool_success", True),
            "answer": str(metrics.get("answer", "") or ""),
            "last_audit_result": metrics.get("last_audit_result"),
        })
    return records


def summarize(records):
    n = len(records)
    passed = sum(1 for r in records if r["passed"])
    valid = [r for r in records if r["expect_tool_success"]]
    valid_tool_ok = sum(r["tool_ok"] for r in valid)
    valid_tool_all = sum(r["tool_calls"] for r in valid)
    edge = [r for r in records if r["category"] == "邊界錯誤與迴圈控制"]
    return {
        "accuracy_count": passed,
        "total": n,
        "accuracy_pct": round(passed / n * 100, 1) if n else 0.0,
        "valid_tool_sr_pct": round(valid_tool_ok / valid_tool_all * 100, 1) if valid_tool_all else 0.0,
        "avg_llm_calls": round(sum(r["llm_calls"] for r in records) / n, 2) if n else 0.0,
        "edge_avg_llm_calls": round(sum(r["llm_calls"] for r in edge) / len(edge), 2) if edge else 0.0,
        "total_loop_interventions": sum(r["loop_interventions"] for r in records),
        "latency": compute_latency_stats(records),
    }


def main():
    dataset_path = ROOT_DIR / "tests" / "test_dataset.json"
    with open(dataset_path, "r", encoding="utf-8") as f:
        dataset = json.load(f)

    baseline_records = run_mode("baseline", dataset)
    enhanced_records = run_mode("enhanced", dataset)

    b_sum = summarize(baseline_records)
    e_sum = summarize(enhanced_records)

    print(f"\n{'=' * 72}")
    print(f"Before (Baseline) vs. After (Enhanced) 實驗結果總表（模型：{os.getenv('LLM_MODEL')}）")
    print("=" * 72)
    print(f"| 指標 (Metric) | Before (Baseline) | After (Enhanced) | 變化 |")
    print(f"| :--- | :---: | :---: | :---: |")
    print(f"| 準確性 (Accuracy) | {b_sum['accuracy_count']}/{b_sum['total']} ({b_sum['accuracy_pct']}%) | {e_sum['accuracy_count']}/{e_sum['total']} ({e_sum['accuracy_pct']}%) | {e_sum['accuracy_pct'] - b_sum['accuracy_pct']:+.1f}% |")
    print(f"| 有效查詢 Tool 成功率 | {b_sum['valid_tool_sr_pct']}% | {e_sum['valid_tool_sr_pct']}% | {e_sum['valid_tool_sr_pct'] - b_sum['valid_tool_sr_pct']:+.1f}% |")
    print(f"| 平均 LLM 呼叫次數 (全 {len(dataset)} 題) | {b_sum['avg_llm_calls']} | {e_sum['avg_llm_calls']} | {e_sum['avg_llm_calls'] - b_sum['avg_llm_calls']:+.2f} |")
    print(f"| 邊界錯誤平均 LLM 次數 | {b_sum['edge_avg_llm_calls']} | {e_sum['edge_avg_llm_calls']} | {e_sum['edge_avg_llm_calls'] - b_sum['edge_avg_llm_calls']:+.2f} |")
    print(f"| Loop Control 攔截次數 | {b_sum['total_loop_interventions']} | {e_sum['total_loop_interventions']} | {e_sum['total_loop_interventions'] - b_sum['total_loop_interventions']:+d} |")
    print(f"| 延遲 Raw Mean (未剔除) | {b_sum['latency']['raw_mean']}s | {e_sum['latency']['raw_mean']}s | {e_sum['latency']['raw_mean'] - b_sum['latency']['raw_mean']:+.2f}s |")
    print(f"| 延遲 Median (P50) | {b_sum['latency']['median_p50']}s | {e_sum['latency']['median_p50']}s | {e_sum['latency']['median_p50'] - b_sum['latency']['median_p50']:+.2f}s |")
    print(f"| 延遲 P95 / Max | {b_sum['latency']['p95']}s / {b_sum['latency']['max']}s | {e_sum['latency']['p95']}s / {e_sum['latency']['max']}s | - |")
    print(f"| 延遲 IQR 剔除後平均 | {b_sum['latency']['iqr_mean']}s | {e_sum['latency']['iqr_mean']}s | {e_sum['latency']['iqr_mean'] - b_sum['latency']['iqr_mean']:+.2f}s |")
    print(f"\nIQR 離群值明細（上限 Q3 + 1.5*IQR）：")
    print(f"  - Baseline (上限 {b_sum['latency']['iqr_upper_bound']}s): {b_sum['latency']['outliers'] or '無'}")
    print(f"  - Enhanced (上限 {e_sum['latency']['iqr_upper_bound']}s): {e_sum['latency']['outliers'] or '無'}")

    model_tag = os.getenv("LLM_MODEL", "local").replace(":", "_").replace("/", "_")
    out_path = ROOT_DIR / "tests" / f"eval_results_hw4_{model_tag}.json"
    with open(out_path, "w", encoding="utf-8") as f:
        json.dump(
            {
                "model": os.getenv("LLM_MODEL"),
                "baseline_summary": b_sum,
                "enhanced_summary": e_sum,
                "baseline_records": baseline_records,
                "enhanced_records": enhanced_records,
            },
            f,
            ensure_ascii=False,
            indent=2,
        )
    print(f"\n詳細實驗數據已寫入：{out_path}")


if __name__ == "__main__":
    main()