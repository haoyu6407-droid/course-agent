# 智慧課程諮詢 Agent（Smart Course Consultation Agent）

本專案為具備工具呼叫（Tool Calling）與多步推理（ReAct）能力的課程諮詢 Agent，支援透過 Podman 容器化部署，並可連接任何相容 OpenAI API 規格之 LLM 服務（如 Google Gemini API、OpenAI API 或本機 Ollama）。

## 系統架構

```text
User Input
   |
   v
CourseAgent (ReAct Loop + Short-Term Memory)
   |
   +---> LLM Server (Gemini / OpenAI / Ollama via OpenAI-compatible API)
   |
   +---> Local Tools (src/tools.py)
            |-- query_course_db()  --> data/courses.json
            |-- audit_credits()    --> data/courses.json
   |
   v
Final Output + Execution Trace
```

## 專案目錄結構

```text
course-agent/
├── Containerfile         # Podman 容器建置檔
├── requirements.txt      # Python 相依套件
├── .env.example          # 環境變數設定範例
├── .gitignore            # 排除敏感設定檔 (.env)
├── README.md             # 專案說明、執行追蹤與失敗分析
├── data/
│   └── courses.json      # 課程資料庫、縮寫對照表與畢業學分門檻
└── src/
    ├── tools.py          # 外部工具實作與確定性計算邏輯
    └── agent.py          # Agent 主程式（ReAct 迴圈、記憶管理、Trace 紀錄）
```

## Tool 定義與規格

| Tool 名稱 | 目的 | 輸入參數（Input） | 輸出格式（Output） | 錯誤處理（Error Handling） |
| :--- | :--- | :--- | :--- | :--- |
| `query_course_db` | 查詢系所課程資料庫，取得課程代碼、學分數、授課教師、開課時段與先修要求。 | `keyword` (string, 選填)：課名關鍵字或代碼<br>`category` (string, 選填)：`required` 或 `elective` | JSON 字串，成功時回傳 `status: "success"` 與符合條件之 `courses` 清單。 | 查無符合課程時回傳 `status: "not_found"` 與提示訊息，避免模型自行編造開課資料。 |
| `audit_credits` | 依據入學年度與已修課程清單，進行確定性學分缺口計算與目標課程先修資格比對。 | `admission_year` (string, 必填)：入學年度（如 `112`、`113`）<br>`completed_courses` (array[string], 必填)：已修課程清單<br>`target_course` (string, 選填)：欲檢核先修之課程 | JSON 字串，包含 `earned_credits`、`remaining_credits`、`unrecognized_courses` 與選填之 `prerequisite_check`。 | 1. 資料庫未收錄該入學年度時回傳 `status: "error"` 與支援年度清單。<br>2. 無法辨識的已修課程列於 `unrecognized_courses`。<br>3. 查無目標課程時於 `prerequisite_check` 回傳 `not_found`。 |

> **測試環境說明**：本專案實測與以下 Execution Trace 皆使用 **Google Gemini API (`gemini-3.5-flash-lite`)**。因底層採用 OpenAI 相容 SDK 實作，評測時亦可直接替換環境變數改接 OpenAI API 或本機 Ollama。

## 環境建置與 Podman 執行方式

### 1. 前置條件
* 已安裝並啟動 Podman（Windows / macOS 需先完成 `podman machine init` 與 `podman machine start`）。
* 準備任一支援 OpenAI 相容介面與 Tool Calling 之 LLM 端點（Google Gemini API、OpenAI API 或本機 Ollama）。

### 2. 建置容器映像檔
於專案根目錄執行：

```bash
podman build -t course-agent:hw2 -f Containerfile .
```

### 3. 設定環境變數並啟動容器

#### 方式 A：使用 `.env` 檔啟動（建議）
複製 `.env.example` 為 `.env` 並填入實際金鑰與設定（切勿將 `.env` 上傳至版控）：

```env
LLM_API_KEY=your_api_key_here
LLM_BASE_URL=[https://generativelanguage.googleapis.com/v1beta/openai/](https://generativelanguage.googleapis.com/v1beta/openai/)
LLM_MODEL=gemini-3.5-flash-lite
```

執行容器：

```bash
podman run -it --rm --env-file .env course-agent:hw2
```

#### 方式 B：直接透過命令列注入環境變數

* **使用 Google Gemini API**：
  ```bash
  podman run -it --rm \
    -e LLM_API_KEY="YOUR_GEMINI_API_KEY" \
    -e LLM_BASE_URL="[https://generativelanguage.googleapis.com/v1beta/openai/](https://generativelanguage.googleapis.com/v1beta/openai/)" \
    -e LLM_MODEL="gemini-3.5-flash-lite" \
    course-agent:hw2
  ```
* **使用 OpenAI API**：
  ```bash
  podman run -it --rm \
    -e LLM_API_KEY="YOUR_OPENAI_API_KEY" \
    -e LLM_BASE_URL="[https://api.openai.com/v1](https://api.openai.com/v1)" \
    -e LLM_MODEL="gpt-4o-mini" \
    course-agent:hw2
  ```
* **使用本機 Ollama（LLM Server 獨立於容器外）**：
  ```bash
  podman run -it --rm \
    -e LLM_API_KEY="ollama" \
    -e LLM_BASE_URL="[http://host.containers.internal:11434/v1](http://host.containers.internal:11434/v1)" \
    -e LLM_MODEL="qwen2.5:7b" \
    course-agent:hw2
  ```

## 完整執行追蹤紀錄（Execution Trace）

以下為容器內實際執行紀錄（使用模型：`gemini-3.5-flash-lite`），展示從使用者輸入、Agent 決策、工具呼叫、觀察結果到最終輸出的完整流程，並驗證跨輪對話記憶能力。

### 場景 1：學分檢核與先修資格比對（呼叫 `audit_credits`）

```text
You> 我是 112 學年入學，已經修完資結跟演算法，請問還差幾學分畢業？我想修電腦圖學，符合先修資格嗎？

[User Input] 我是 112 學年入學，已經修完資結跟演算法，請問還差幾學分畢業？我想修電腦圖學，符合先修資格嗎？
[Status] Step 1: 正在呼叫 gemini-3.5-flash-lite ...
[Agent Decision] Step 1: 需要呼叫外部工具
[Tool Call] audit_credits({"completed_courses":["資料結構","演算法"],"admission_year":"112","target_course":"電腦圖學"})
[Observation] {"status": "success", "admission_year": "112", "earned_credits": {"required": 6, "elective": 0, "total": 6}, "remaining_credits": {"required": 0, "elective": 6, "total": 6}, "unrecognized_courses": [], "prerequisite_check": {"target_course": "CS305 電腦圖學", "eligible": true, "missing_prerequisites": []}}
[Status] Step 2: 正在呼叫 gemini-3.5-flash-lite ...
[Agent Decision] Step 2: 資訊已足夠，生成最終回答
[Final Output]
根據系統計算結果：

1. **畢業學分缺口**：
  - 你目前已取得 6 學分。
  - 還差 **6 學分**（均為選修學分）即可達到畢業要求。

2. **先修資格檢查**：
- 欲修習的課程 **「電腦圖學」**：**符合先修資格**（沒有缺少的先修課程）。
```

### 場景 2：多輪對話記憶與課程資訊查詢（呼叫 `query_course_db`）

```text
You> 那這堂課是哪位教授開的？什麼時候上課？

[User Input] 那這堂課是哪位教授開的？什麼時候上課？
[Status] Step 1: 正在呼叫 gemini-3.5-flash-lite ...
[Agent Decision] Step 1: 需要呼叫外部工具
[Tool Call] query_course_db({"keyword":"電腦圖學"})
[Observation] {"status": "success", "courses": [{"id": "CS305", "name": "電腦圖學", "credits": 3, "category": "elective", "semester": "115-2", "professor": "陳志強", "time": "週四 2-4節", "prerequisites": ["CS201"]}]}
[Status] Step 2: 正在呼叫 gemini-3.5-flash-lite ...
[Agent Decision] Step 2: 資訊已足夠，生成最終回答
[Final Output]
根據課程資料庫的查詢結果，「電腦圖學」的開課資訊如下：

- **授課教師**：陳志強 教授
- **上課時段**：週四 2-4節
- **課程代碼**：CS305
- **學分數**：3 學分（選修）
```

## 失敗案例與分析（Failure Cases Analysis）

### Failure Case 1：查詢資料庫中不存在的課程（查無資料與自動放寬重試）

* **實際執行紀錄**：
```text
You> 幫我查量子計算的開課時間跟教授。

[User Input] 幫我查量子計算的開課時間跟教授。
[Status] Step 1: 正在呼叫 gemini-3.5-flash-lite ...
[Agent Decision] Step 1: 需要呼叫外部工具
[Tool Call] query_course_db({"keyword":"量子計算"})
[Observation] {"status": "not_found", "message": "查無符合關鍵字「量子計算」的課程，請確認課名是否正確或提供課程代碼。"}
[Status] Step 2: 正在呼叫 gemini-3.5-flash-lite ...
[Agent Decision] Step 2: 需要呼叫外部工具
[Tool Call] query_course_db({"keyword":"量子"})
[Observation] {"status": "not_found", "message": "查無符合關鍵字「量子」的課程，請確認課名是否正確或提供課程代碼。"}
[Status] Step 3: 正在呼叫 gemini-3.5-flash-lite ...
[Agent Decision] Step 3: 資訊已足夠，生成最終回答
[Final Output]
查詢不到有關「量子計算」或「量子」的課程資料。可能是目前系上並未開設此門課程，建議您確認課名是否正確，或是向系辦進一步洽詢。
```
* **失敗原因**：使用者查詢的「量子計算」並未收錄於本地課程資料庫 `data/courses.json` 中，因此 `query_course_db` 無法比對到任何紀錄並回傳 `status: "not_found"`。
* **系統反應與分析**：Agent 在收到第一次 `not_found` 後，並未直接放棄或產生幻覺，而是透過 ReAct 推理主動在 Step 2 將關鍵字縮短為「量子」進行二次檢索；確認仍查無資料後，依 System Prompt 規範誠實回覆查無開課紀錄並引導洽詢系辦。
* **改進方法**：未來可在資料庫擴充歷年開課清單或串接學校公開課務 API，並在工具內加入模糊比對（Fuzzy Matching）或相關領域課程推薦，提升查詢容錯率。

### Failure Case 2：輸入未收錄的入學年度（規則缺失錯誤）

* **實際執行紀錄**：
```text
You> 如果我是 109 學年入學，修完資料結構，還差幾學分畢業？

[User Input] 如果我是 109 學年入學，修完資料結構，還差幾學分畢業？
[Status] Step 1: 正在呼叫 gemini-3.5-flash-lite ...
[Agent Decision] Step 1: 需要呼叫外部工具
[Tool Call] audit_credits({"completed_courses":["資料結構"],"admission_year":"109"})
[Observation] {"status": "error", "message": "資料庫尚無 109 入學年度之畢業門檻，目前支援年度：['112', '113']"}
[Status] Step 2: 正在呼叫 gemini-3.5-flash-lite ...
[Agent Decision] Step 2: 資訊已足夠，生成最終回答
[Final Output]
目前系統的畢業門檻資料庫僅支援 112 與 113 學年度入學的學生，因此無法為您計算 109 學年度入學的學分缺口。建議您洽詢系辦或參考系上的畢業學分規定來確認剩餘學分！
```
* **失敗原因**：不同入學年度對應不同的必修與選修畢業門檻，目前 `data/courses.json` 僅建置了 `112` 與 `113` 兩屆的規則，當使用者輸入 `109` 學年度時，確定性檢核工具拒絕進行無依據的推算並回傳 `status: "error"`。
* **系統反應與分析**：透過在工具層明確驗證 `admission_year` 並回傳支援年度清單，成功阻止 LLM 擅自套用其他年度的學分標準給出錯誤答案。
* **改進方法**：可將系所近 5～6 個學年度的正式必修科目表結構化匯入 `graduation_rules`，或於 `audit_credits` 中允許使用者手動提供該年度門檻參數作為臨時計算依據。