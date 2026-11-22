import json
import os
import sys
from dotenv import load_dotenv
from openai import OpenAI
from tools import query_course_db, audit_credits

load_dotenv()

API_KEY = os.getenv("LLM_API_KEY", "ollama").strip()
BASE_URL = os.getenv("LLM_BASE_URL", "http://host.containers.internal:11434/v1").strip()
MODEL_NAME = os.getenv("LLM_MODEL", "qwen2.5:7b").strip()

client = OpenAI(
    api_key=API_KEY,
    base_url=BASE_URL,
    timeout=30.0,
    max_retries=1,
)

SYSTEM_PROMPT = """你是臺北大學資工系智慧課程諮詢 Agent。
規則：
1. 查詢開課資訊、教授、時段或先修課時，必須呼叫 query_course_db，不可自行編造。
2. 計算學分缺口或檢查先修資格時，必須呼叫 audit_credits，不可自行心算。
3. 若使用者未提供入學年度而無法執行學分檢核，請禮貌追問入學年度。
4. 若工具回傳 not_found 或 error，請誠實告知使用者，不要編造課程資料。
"""

TOOLS_SCHEMA = [
    {
        "type": "function",
        "function": {
            "name": "query_course_db",
            "description": "查詢系所課程資料庫，取得課程代碼、學分數、授課教師、開課時段與先修要求。",
            "parameters": {
                "type": "object",
                "properties": {
                    "keyword": {"type": "string", "description": "課程名稱關鍵字或課程代碼，查詢全部課程可留空"},
                    "category": {"type": "string", "enum": ["", "required", "elective"], "description": "必選修類別"},
                },
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "audit_credits",
            "description": "依據入學年度與已修課程清單，計算剩餘畢業學分缺口，並可檢查目標課程是否符合先修資格。",
            "parameters": {
                "type": "object",
                "properties": {
                    "admission_year": {"type": "string", "description": "入學年度，例如 112 或 113"},
                    "completed_courses": {
                        "type": "array",
                        "items": {"type": "string"},
                        "description": "學生已修過的課程名稱或代碼清單",
                    },
                    "target_course": {"type": "string", "description": "欲檢查先修資格的目標課程名稱或代碼（選填）"},
                },
                "required": ["admission_year", "completed_courses"],
            },
        },
    },
]

TOOL_MAP = {
    "query_course_db": query_course_db,
    "audit_credits": audit_credits,
}


class CourseAgent:
    def __init__(self):
        self.messages = [{"role": "system", "content": SYSTEM_PROMPT}]

    def chat(self, user_input: str) -> str:
        print(f"\n[User Input] {user_input}", flush=True)
        self.messages.append({"role": "user", "content": user_input})

        for step in range(5):
            print(f"[Status] Step {step + 1}: 正在呼叫 {MODEL_NAME} ...", flush=True)
            try:
                response = client.chat.completions.create(
                    model=MODEL_NAME,
                    messages=self.messages,
                    tools=TOOLS_SCHEMA,
                    tool_choice="auto",
                )
            except Exception as e:
                error_msg = f"LLM 連線或推論失敗：{type(e).__name__}: {e}"
                print(f"[Error] {error_msg}", flush=True)
                return error_msg

            msg = response.choices[0].message

            if msg.tool_calls:
                print(f"[Agent Decision] Step {step + 1}: 需要呼叫外部工具", flush=True)
                assistant_msg = {
                    "role": "assistant",
                    "tool_calls": [tc.model_dump(exclude_none=True) for tc in msg.tool_calls],
                }
                if msg.content:
                    assistant_msg["content"] = msg.content
                if hasattr(msg, "extra_content") and msg.extra_content:
                    assistant_msg["extra_content"] = msg.extra_content
                self.messages.append(assistant_msg)

                for tc in msg.tool_calls:
                    fn_name = tc.function.name
                    raw_args = tc.function.arguments
                    print(f"[Tool Call] {fn_name}({raw_args})", flush=True)

                    try:
                        args = json.loads(raw_args) if raw_args else {}
                        if fn_name not in TOOL_MAP:
                            observation = json.dumps({"status": "error", "message": f"未知工具：{fn_name}"}, ensure_ascii=False)
                        else:
                            observation = TOOL_MAP[fn_name](**args)
                    except Exception as e:
                        observation = json.dumps({"status": "error", "message": f"工具執行異常：{e}"}, ensure_ascii=False)

                    print(f"[Observation] {observation}", flush=True)
                    self.messages.append(
                        {
                            "role": "tool",
                            "tool_call_id": tc.id,
                            "content": observation,
                        }
                    )
            else:
                print(f"[Agent Decision] Step {step + 1}: 資訊已足夠，生成最終回答", flush=True)
                final_answer = msg.content or "（模型未回傳內容）"
                self.messages.append({"role": "assistant", "content": final_answer})
                print(f"[Final Output]\n{final_answer}", flush=True)
                return final_answer

        return "系統超過最大工具呼叫次數限制，請簡化問題後再試。"


if __name__ == "__main__":
    agent = CourseAgent()
    print(f"=== 智慧課程諮詢 Agent 已啟動 | Model: {MODEL_NAME} ===", flush=True)
    print(f"=== Endpoint: {BASE_URL} (輸入 exit 離開) ===", flush=True)
    while True:
        print("\nYou> ", end="", flush=True)
        line = sys.stdin.readline()
        if not line:
            break
        user_text = line.strip()
        if user_text.lower() in {"exit", "quit"}:
            break
        if user_text:
            agent.chat(user_text)