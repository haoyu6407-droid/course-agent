import json
import os
import sys
import time
from dotenv import load_dotenv
from openai import OpenAI, RateLimitError

try:
    from src.tools import get_tool_map
except ImportError:
    from tools import get_tool_map

load_dotenv()

SYSTEM_PROMPT_BASELINE = """你是大學資訊工程學系的智慧課程諮詢 Agent。
請遵守以下規則：
1. 任何課程時間、授課教授、學分數與先修規定，必須呼叫 query_course_db 查詢，嚴禁自行捏造。
2. 任何畢業學分缺口與先修資格計算，必須呼叫 audit_credits，嚴禁心算。
3. 若工具回傳查無資料或錯誤，請誠實告知使用者，不要編造結果。
4. 請使用繁體中文清楚條列回覆。"""

SYSTEM_PROMPT_ENHANCED = """你是大學資訊工程學系的智慧課程諮詢 Agent。
請嚴格遵守以下規則：
1. 任何課程時間、授課教授、學分數與先修規定，必須呼叫 query_course_db 查詢，嚴禁自行捏造。
2. 任何畢業學分缺口與先修資格計算，必須呼叫 audit_credits，嚴禁心算。
3. 保留使用者的原始輸入傳給工具即可（工具已內建課號清洗、英文對照與錯字模糊比對）。
4. 若工具回傳結果中包含 auto_corrected，請在最終回覆中簡短提醒使用者系統已自動對應至正確課名。
5. 【防重複查詢規範】當工具回傳 `"retryable": false` 時，代表資料庫已完成完整比對且確定無資料或規則不支援，請**立刻停止呼叫工具**並直接誠實回覆使用者，切勿縮短關鍵字重複查詢。
6. 請使用繁體中文清楚條列回覆。"""

TOOLS_SCHEMA = [
    {
        "type": "function",
        "function": {
            "name": "query_course_db",
            "description": "查詢系所課程資料庫，取得課程代碼、學分數、授課教師、開課時段與先修要求。",
            "parameters": {
                "type": "object",
                "properties": {
                    "keyword": {
                        "type": "string",
                        "description": "課名關鍵字、英文課名或課程代碼（例如：電腦圖學、CS305）",
                    },
                    "category": {
                        "type": "string",
                        "enum": ["required", "elective"],
                        "description": "課程類別：required（必修）或 elective（選修）",
                    },
                },
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "audit_credits",
            "description": "依據入學年度與已修課程清單，計算剩餘畢業學分缺口並檢核目標課程先修資格。",
            "parameters": {
                "type": "object",
                "properties": {
                    "admission_year": {
                        "type": "string",
                        "description": "入學年度（例如：112、113）",
                    },
                    "completed_courses": {
                        "type": "array",
                        "items": {"type": "string"},
                        "description": "已修完之課程名稱或代碼清單",
                    },
                    "target_course": {
                        "type": "string",
                        "description": "選填：欲檢核先修資格的目標課程",
                    },
                },
                "required": ["admission_year", "completed_courses"],
            },
        },
    },
]


class CourseAgent:
    def __init__(self, mode: str = None, verbose: bool = True):
        self.mode = mode or os.getenv("AGENT_MODE", "enhanced")
        self.verbose = verbose
        self.model = os.getenv("LLM_MODEL", "gemini-3.5-flash-lite")
        self.timeout = float(os.getenv("LLM_TIMEOUT", "120"))

        api_key = os.getenv("LLM_API_KEY")
        base_url = os.getenv("LLM_BASE_URL")
        if not api_key or not base_url:
            raise ValueError("請確認環境變數 LLM_API_KEY 與 LLM_BASE_URL 已設定。")

        self.client = OpenAI(
            api_key=api_key,
            base_url=base_url,
            timeout=self.timeout,
            max_retries=1,
        )
        self.tool_map = get_tool_map(self.mode)
        self.reset_memory()

    def reset_memory(self):
        prompt = SYSTEM_PROMPT_ENHANCED if self.mode == "enhanced" else SYSTEM_PROMPT_BASELINE
        self.messages = [{"role": "system", "content": prompt}]

    def _log(self, text: str):
        if self.verbose:
            print(text, flush=True)

    def _call_llm(self, allow_tools: bool = True):
        kwargs = {"model": self.model, "messages": self.messages}
        if allow_tools:
            kwargs["tools"] = TOOLS_SCHEMA
            kwargs["tool_choice"] = "auto"
        else:
            kwargs["tools"] = TOOLS_SCHEMA
            kwargs["tool_choice"] = "none"

        for attempt in range(3):
            try:
                return self.client.chat.completions.create(**kwargs)
            except RateLimitError:
                wait_sec = 12 * (attempt + 1)
                self._log(f"[Rate Limit] 觸發 API 頻率限制，等待 {wait_sec} 秒後重試...")
                time.sleep(wait_sec)
            except Exception as e:
                if not allow_tools and "tool_choice" in str(e).lower():
                    kwargs.pop("tool_choice", None)
                    kwargs.pop("tools", None)
                    return self.client.chat.completions.create(**kwargs)
                raise
        return self.client.chat.completions.create(**kwargs)

    def chat_with_metrics(self, user_input: str) -> dict:
        start_time = time.perf_counter()
        self._log(f"\n[User Input] ({self.mode}) {user_input}")
        self.messages.append({"role": "user", "content": user_input})

        llm_calls = 0
        tool_calls_count = 0
        tool_successes = 0
        tool_failures = 0
        loop_interventions = 0
        trace_tools = []
        last_audit_result = None

        # Loop Control 狀態（僅 enhanced 模式啟用）
        seen_signatures = set()
        non_retryable_tools = set()
        force_final = False

        final_answer = "系統達到最大推論步數限制，請簡化問題後再試。"

        for step in range(1, 6):
            self._log(f"[Status] Step {step}: 正在呼叫 {self.model} ...")
            resp = self._call_llm(allow_tools=not force_final)
            llm_calls += 1
            msg = resp.choices[0].message

            if msg.tool_calls and not force_final:
                self._log(f"[Agent Decision] Step {step}: 需要呼叫外部工具")
                assistant_msg = msg.model_dump(exclude_none=True)
                assistant_msg["role"] = "assistant"
                self.messages.append(assistant_msg)

                for tc in msg.tool_calls:
                    func_name = tc.function.name
                    raw_args = tc.function.arguments or "{}"
                    try:
                        parsed_args = json.loads(raw_args)
                    except json.JSONDecodeError:
                        parsed_args = {}

                    canonical_args = json.dumps(parsed_args, sort_keys=True, ensure_ascii=False)
                    signature = (func_name, canonical_args)

                    # Loop Control 攔截機制
                    if self.mode == "enhanced" and (
                        signature in seen_signatures or func_name in non_retryable_tools
                    ):
                        loop_interventions += 1
                        force_final = True
                        obs = json.dumps(
                            {
                                "status": "intercepted",
                                "message": (
                                    f"[Loop Control] 已攔截對 {func_name} 的重複或不可重試呼叫。"
                                    "請立即根據先前的觀察結果整理最終回覆給使用者。"
                                ),
                            },
                            ensure_ascii=False,
                        )
                        self._log(f"[Loop Control] 攔截重複/無效呼叫: {func_name}({canonical_args})")
                        self.messages.append(
                            {"role": "tool", "tool_call_id": tc.id, "content": obs}
                        )
                        continue

                    seen_signatures.add(signature)
                    tool_calls_count += 1
                    self._log(f"[Tool Call] {func_name}({canonical_args})")

                    func = self.tool_map.get(func_name)
                    if not func:
                        obs = json.dumps(
                            {"status": "error", "retryable": False, "message": f"未知工具：{func_name}"},
                            ensure_ascii=False,
                        )
                    else:
                        try:
                            obs = func(**parsed_args)
                        except TypeError as e:
                            obs = json.dumps(
                                {"status": "error", "message": f"工具參數錯誤：{e}"},
                                ensure_ascii=False,
                            )

                    self._log(f"[Observation] {obs}")
                    self.messages.append(
                        {"role": "tool", "tool_call_id": tc.id, "content": obs}
                    )

                    try:
                        obs_json = json.loads(obs)
                    except json.JSONDecodeError:
                        obs_json = {}

                    status = obs_json.get("status", "unknown")
                    if status == "success":
                        tool_successes += 1
                    else:
                        tool_failures += 1

                    if func_name == "audit_credits" and status == "success":
                        last_audit_result = obs_json

                    if self.mode == "enhanced" and obs_json.get("retryable") is False:
                        non_retryable_tools.add(func_name)

                    trace_tools.append(
                        {"step": step, "tool": func_name, "args": parsed_args, "status": status}
                    )
            else:
                self._log(f"[Agent Decision] Step {step}: 資訊已足夠，生成最終回答")
                final_answer = (msg.content or "").strip()
                self.messages.append({"role": "assistant", "content": final_answer})
                self._log(f"[Final Output]\n{final_answer}")
                break

        latency = round(time.perf_counter() - start_time, 2)
        return {
            "answer": final_answer,
            "llm_calls": llm_calls,
            "tool_calls": tool_calls_count,
            "tool_successes": tool_successes,
            "tool_failures": tool_failures,
            "loop_interventions": loop_interventions,
            "latency_sec": latency,
            "trace_tools": trace_tools,
            "last_audit_result": last_audit_result,
        }

    def chat(self, user_input: str) -> str:
        return self.chat_with_metrics(user_input)["answer"]


if __name__ == "__main__":
    agent = CourseAgent()
    print(f"智慧課程諮詢 Agent 已啟動（模式：{agent.mode}，模型：{agent.model}）。輸入 exit 結束。", flush=True)
    while True:
        print("\nYou> ", end="", flush=True)
        line = sys.stdin.readline()
        if not line:
            break
        user_text = line.strip()
        if not user_text:
            continue
        if user_text.lower() in ("exit", "quit"):
            break
        agent.chat(user_text)