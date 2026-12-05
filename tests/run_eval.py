import argparse
import json
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from src.agent import CourseAgent


def evaluate_case(case: dict, result: dict) -> bool:
    answer = result["answer"]
    for group in case["must_include_groups"]:
        if not any(kw in answer for kw in group):
            return False

    expected_rem = case.get("expected_remaining_total")
    if expected_rem is not None:
        audit = result.get("last_audit_result")
        if not audit:
            return False
        if audit.get("remaining_credits", {}).get("total") != expected_rem:
            return False
    return True


def run_mode(mode: str, dataset: list, delay: float) -> dict:
    print(f"\n{'=' * 60}\n開始評測模式：{mode.upper()}（共 {len(dataset)} 題）\n{'=' * 60}", flush=True)
    agent = CourseAgent(mode=mode, verbose=False)
    records = []

    for idx, case in enumerate(dataset, 1):
        agent.reset_memory()
        res = agent.chat_with_metrics(case["query"])
        passed = evaluate_case(case, res)

        records.append(
            {
                "id": case["id"],
                "category": case["category"],
                "is_valid_lookup": case["is_valid_lookup"],
                "passed": passed,
                "llm_calls": res["llm_calls"],
                "tool_calls": res["tool_calls"],
                "tool_successes": res["tool_successes"],
                "tool_failures": res["tool_failures"],
                "loop_interventions": res["loop_interventions"],
                "latency_sec": res["latency_sec"],
                "trace_tools": res["trace_tools"],
                "answer_preview": res["answer"].replace("\n", " ")[:120],
            }
        )
        status_tag = "PASS" if passed else "FAIL"
        print(
            f"[{mode:8s}] {case['id']} ({case['category']}) -> {status_tag} | "
            f"LLM Calls: {res['llm_calls']} | Tool OK/All: {res['tool_successes']}/{res['tool_calls']} | "
            f"Loop Guard: {res['loop_interventions']} | Latency: {res['latency_sec']:.2f}s",
            flush=True,
        )
        if idx < len(dataset) and delay > 0:
            time.sleep(delay)

    total = len(records)
    pass_count = sum(1 for r in records if r["passed"])
    valid_records = [r for r in records if r["is_valid_lookup"]]
    valid_tool_calls = sum(r["tool_calls"] for r in valid_records)
    valid_tool_ok = sum(r["tool_successes"] for r in valid_records)
    edge_records = [r for r in records if not r["is_valid_lookup"]]

    summary = {
        "mode": mode,
        "total_cases": total,
        "passed_cases": pass_count,
        "accuracy_pct": round(pass_count / total * 100, 1),
        "valid_tool_success_rate_pct": round(valid_tool_ok / valid_tool_calls * 100, 1) if valid_tool_calls else 0.0,
        "avg_llm_calls": round(sum(r["llm_calls"] for r in records) / total, 2),
        "edge_avg_llm_calls": round(sum(r["llm_calls"] for r in edge_records) / len(edge_records), 2),
        "avg_latency_sec": round(sum(r["latency_sec"] for r in records) / total, 2),
        "total_loop_interventions": sum(r["loop_interventions"] for r in records),
        "records": records,
    }
    return summary


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--delay", type=float, default=2.5, help="每題之間等待秒數，避免觸發 API Rate Limit")
    args = parser.parse_args()

    dataset_path = ROOT / "tests" / "test_dataset.json"
    with open(dataset_path, "r", encoding="utf-8") as f:
        dataset = json.load(f)

    before = run_mode("baseline", dataset, args.delay)
    after = run_mode("enhanced", dataset, args.delay)

    print("\n" + "=" * 72)
    print("Before (Baseline) vs. After (Enhanced) 實驗結果總表")
    print("=" * 72)
    print("| 驗證標準 (Metric) | Before (HW2 Baseline) | After (HW3 Enhanced) | 變化 |")
    print("| :--- | :---: | :---: | :---: |")
    print(
        f"| 準確性 (Accuracy) | {before['passed_cases']}/{before['total_cases']} ({before['accuracy_pct']}%) | "
        f"{after['passed_cases']}/{after['total_cases']} ({after['accuracy_pct']}%) | "
        f"{after['accuracy_pct'] - before['accuracy_pct']:+.1f}% |"
    )
    print(
        f"| 有效查詢 Tool 成功率 (T01–T09) | {before['valid_tool_success_rate_pct']}% | "
        f"{after['valid_tool_success_rate_pct']}% | "
        f"{after['valid_tool_success_rate_pct'] - before['valid_tool_success_rate_pct']:+.1f}% |"
    )
    print(
        f"| 平均 LLM 呼叫次數 (全 12 題) | {before['avg_llm_calls']} | {after['avg_llm_calls']} | "
        f"{after['avg_llm_calls'] - before['avg_llm_calls']:+.2f} |"
    )
    print(
        f"| 邊界錯誤平均 LLM 次數 (T10–T12) | {before['edge_avg_llm_calls']} | {after['edge_avg_llm_calls']} | "
        f"{after['edge_avg_llm_calls'] - before['edge_avg_llm_calls']:+.2f} |"
    )
    print(
        f"| 平均延遲 (Avg. Latency) | {before['avg_latency_sec']}s | {after['avg_latency_sec']}s | "
        f"{after['avg_latency_sec'] - before['avg_latency_sec']:+.2f}s |"
    )
    print(
        f"| Loop Control 攔截次數 | {before['total_loop_interventions']} | {after['total_loop_interventions']} | - |"
    )

    print("\n逐題對照明細：")
    print("| ID | 類別 | Before 結果 (LLM次) | After 結果 (LLM次) |")
    print("| :---: | :--- | :---: | :---: |")
    for b, a in zip(before["records"], after["records"]):
        b_str = f"{'PASS' if b['passed'] else 'FAIL'} ({b['llm_calls']})"
        a_str = f"{'PASS' if a['passed'] else 'FAIL'} ({a['llm_calls']})"
        print(f"| {b['id']} | {b['category']} | {b_str} | {a_str} |")

    out_path = ROOT / "tests" / "eval_results.json"
    with open(out_path, "w", encoding="utf-8") as f:
        json.dump({"before": before, "after": after}, f, ensure_ascii=False, indent=2)
    print(f"\n詳細實驗數據已寫入：{out_path}", flush=True)


if __name__ == "__main__":
    main()