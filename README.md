# 智慧課程諮詢 Agent（Smart Course Consultation Agent）

本專案為「AI Agent 系統實作」課程之連續開發專案，採用「推論（LLM）與執行（Local Tools）分離」的 ReAct 架構，並以 Podman 完成容器化封裝。系統整合確定性本地工具、短期對話記憶、輸入清洗與模糊容錯（Error Handling）以及迴圈攔截控制（Loop Control），可協助學生查詢系所課程資訊、計算畢業學分缺口與檢核先修資格。

---

## 一、系統架構與專案目錄

```text
User Input
   |
   v
CourseAgent (src/agent.py：ReAct Loop + Short-Term Memory + Loop Control)
   |
   +---> External LLM Server (Gemini / OpenAI / Ollama via OpenAI-compatible API)
   |
   +---> Local Tools (src/tools.py：Input Sanitization + Fuzzy Matching + Audit Logic)
            |-- query_course_db()  --> data/courses.json
            |-- audit_credits()    --> data/courses.json
   |
   v
Final Output + Execution Trace / Evaluation Metrics
```

```text
course-agent/
├── Containerfile             # Podman 容器建置設定檔
├── requirements.txt          # Python 套件相依清單
├── .env.example              # 環境變數設定範本（不含真實金鑰）
├── .gitignore                # 排除敏感設定檔（.env）與暫存快取
├── README.md                 # 系統規格、執行方式與實驗驗證報告
├── data/
│   └── courses.json          # 課程資料庫、俗稱對照表與畢業學分門檻（原型驗證模擬資料）
├── src/
│   ├── tools.py              # 確定性工具實作（支援 baseline / enhanced 模式）
│   └── agent.py              # ReAct Agent 核心、Loop Control 與指標追蹤
└── tests/
    ├── test_dataset.json     # 作業三 12 題自動化評測資料集
    ├── run_eval.py           # Before (Baseline) vs. After (Enhanced) 自動化評測腳本
    └── eval_results.json     # 實測評測原始紀錄輸出
```

> **資料說明**：`data/courses.json` 目前採用精簡模擬資料（收錄 4 門代表性課程 `CS201`–`CS310` 與 112、113 學年度簡化畢業學分門檻），用於原型驗證與可預測之對照實驗；因資料層與程式邏輯解耦，後續可直接擴充匯入完整系所課表與歷年畢業規則。

---

## 二、Tool 定義與錯誤處理

系統於 `src/tools.py` 實作兩項外部工具，並於作業三新增 `mode="enhanced"` 強化邏輯（預設啟用；可透過環境變數 `AGENT_MODE=baseline` 切換回作業二原版邏輯）：

| Tool 名稱 | 目的 | 輸入參數（Input） | 輸出格式（Output） | 錯誤處理與容錯機制（Error Handling） |
| :--- | :--- | :--- | :--- | :--- |
| `query_course_db` | 查詢系所課程資料庫，取得課程代碼、學分數、授課教師、開課時段與先修要求。 | `keyword`（string，選填）：課名、英文課名或代碼<br>`category`（string，選填）：`required` / `elective` | JSON 字串；成功時回傳 `status: "success"`、`courses`、`match_method` 與選填之 `auto_corrected`。 | 1. 內建五階段解析（課號清洗、英文對照、正式課名與俗稱、雙向子字串、`difflib` 模糊比對）。<br>2. 確定查無資料時回傳 `status: "not_found"`、`retryable: false` 與現有課程清單，防止重複重試。 |
| `audit_credits` | 依據入學年度與已修課程清單，進行確定性學分缺口計算與先修資格比對。 | `admission_year`（string，必填）：入學年度<br>`completed_courses`（array[string]，必填）：已修課程清單<br>`target_course`（string，選填）：欲檢核先修之課程 | JSON 字串；包含 `earned_credits`、`remaining_credits`、`unrecognized_courses`、`auto_corrected` 與 `prerequisite_check`。 | 1. 正規表達式自動清洗入學年度（如 `民國112學年度` → `112`）與課號（`CS-201` → `CS201`）。<br>2. 資料庫未收錄該年度時回傳 `status: "error"`、`retryable: false` 與支援年度清單。<br>3. 無法辨識課程歸入 `unrecognized_courses` 並視相似度提供 `suggestion`。 |

---

## 三、環境建置與 Podman 執行方式

### 1. 前置需求
* 已安裝並啟動 Podman（Windows / macOS 請先執行 `podman machine start`）。
* 準備任一支援 OpenAI 相容 API 與 Tool Calling 之 LLM 端點（Google Gemini API、OpenAI API 或本機 Ollama）。

> **測試環境與相容性說明**：
> - 本專案之實測與下方數據皆於 Podman 容器內使用 **Google Gemini API（`gemini-3.5-flash-lite`）** 完成。
> - 因底層採用 OpenAI 相容 SDK 實作，可透過環境變數直接切換至 OpenAI API 或本機 Ollama（預設 `LLM_TIMEOUT=120` 秒以容納本機模型載入與推論時間）。
> - 若使用本機 Ollama 測試，請選用支援 Tool Calling 之模型（如 `qwen2.5:7b`、`llama3.1`），並確認主機端已開放容器連線（例如設定 `OLLAMA_HOST=0.0.0.0`，或於 Linux 環境改加 `--network=host` 並將 `LLM_BASE_URL` 設為 `http://127.0.0.1:11434/v1`）。

### 2. 建置容器映像檔

```bash
git clone [https://github.com/haoyu6407-droid/course-agent-hw2.git](https://github.com/haoyu6407-droid/course-agent-hw2.git)
cd course-agent-hw2
podman build -t course-agent:hw3 -f Containerfile .
```

### 3. 設定環境變數
複製 `.env.example` 為 `.env` 並填入實際設定（`.env` 已列入 `.gitignore`，不隨專案上傳）：

```env
LLM_API_KEY=your_api_key_here
LLM_BASE_URL=[https://generativelanguage.googleapis.com/v1beta/openai/](https://generativelanguage.googleapis.com/v1beta/openai/)
LLM_MODEL=gemini-3.5-flash-lite
LLM_TIMEOUT=120
AGENT_MODE=enhanced
```

### 4. 啟動互動式 Agent（預設為作業三強化版）

```bash
podman run -it --rm --env-file .env course-agent:hw3
```

*(若要切換回作業二原版 Baseline 進行互動測試，可加上 `-e AGENT_MODE=baseline`。)*

### 5. 執行作業三 Before vs. After 自動化評測（12 題）

```bash
# Windows PowerShell（將評測結果 eval_results.json 寫回本機 tests/ 目錄）
podman run -it --rm --env-file .env -v "${PWD}\tests:/app/tests" course-agent:hw3 python tests/run_eval.py

# Linux / macOS
podman run -it --rm --env-file .env -v "$(pwd)/tests:/app/tests" course-agent:hw3 python tests/run_eval.py
```

---

## 四、作業三：功能強化與 Before vs. After 實驗驗證

針對作業二暴露出的「非標準格式與錯別字查詢失敗」及「查無資料時可能重複重試」問題，作業三於 `src/tools.py` 與 `src/agent.py` 導入 **Error Handling 強化**與 **Loop Control**：

1. **輸入清洗與多階段模糊比對**：自動正規化帶連字號課號（`CS-305`）與中文年度前綴（`民國112學年度`），並結合英文別名對照、雙向子字串與 `difflib` 相似度比對處理錯別字（如「資料結購」）與綴詞變體（如「電腦圖學概論」）。
2. **結構化不可重試訊號與迴圈攔截**：工具於確定查無資料或年度不支援時回傳 `"retryable": false`；`CourseAgent` 另追蹤工具呼叫簽章與不可重試清單，一旦偵測到重複或無效二次呼叫即攔截並透過 `tool_choice="none"` 強制收斂輸出。

### 實驗結果總表（12 題對照評測，模型：`gemini-3.5-flash-lite`）

| 驗證標準（Metric） | Before (HW2 Baseline) | After (HW3 Enhanced) | 變化幅度 |
| :--- | :---: | :---: | :---: |
| **準確性（Accuracy）** | 8 / 12（66.7%） | 12 / 12（100.0%） | **+33.3%** |
| **有效查詢 Tool 成功率（T01–T09）** | 72.7% | 100.0% | **+27.3%** |
| **平均 LLM 呼叫次數（全 12 題）** | 2.17 次 | 2.00 次 | **-0.17 次** |
| **邊界錯誤平均 LLM 次數（T10–T12）** | 2.00 次 | 2.00 次 | +0.00 次 |
| **平均延遲（全 12 題含限流離群值）** | 4.05 s | 4.08 s | +0.03 s |
| **平均延遲（剔除 API 限流離群值，11 題）** | 1.89 s | 1.93 s | +0.04 s |
| **Loop Control 攔截次數** | 0 次 | 0 次 | - |

### 關鍵實驗發現
* **修復全部 4 題失敗案例（T04、T05、T07、T08）**：Baseline 在課號連字號、中文年度前綴、錯別字與綴詞變體上均出現查詢失敗或學分靜默漏算；Enhanced 全數一次命中，準確率達 100%。
* **推論次數收斂至理論下限**：T06（英文課名 `Computer Graphics`）在 Baseline 需失敗一次後翻譯重查（3 次 LLM Calls），Enhanced 一次命中（2 次），整體平均 LLM Calls 降至 2.00 次。
* **幾乎零延遲開銷**：兩組各遭遇 1 筆外部 API 頻率限制重試離群值（Baseline T08 `27.86s`、Enhanced T04 `27.77s`）；剔除後平均延遲僅差 `0.04s`，驗證本機端清洗與模糊比對成本極低。
* **Loop Control 防禦角色**：本輪評測中 `"retryable": false` 結合 System Prompt 已讓模型主動收斂，故程式碼硬攔截計數為 0，但仍作為切換較小本機模型時的防死迴圈底線。

---

## 五、作業二基準紀錄：執行追蹤與失敗案例分析

### Execution Trace（Podman 容器實測）

```text
You> 我是 112 學年入學，已經修完資結跟演算法，請問還差幾學分畢業？我想修電腦圖學，符合先修資格嗎？

[Agent Decision] Step 1: 需要呼叫外部工具
[Tool Call] audit_credits({"completed_courses":["資料結構","演算法"],"admission_year":"112","target_course":"電腦圖學"})
[Observation] {"status": "success", "admission_year": "112", "earned_credits": {"required": 6, "elective": 0, "total": 6}, "remaining_credits": {"required": 0, "elective": 6, "total": 6}, "unrecognized_courses": [], "prerequisite_check": {"target_course": "CS305 電腦圖學", "eligible": true, "missing_prerequisites": []}}
[Agent Decision] Step 2: 資訊已足夠，生成最終回答
[Final Output]
目前已取得 6 學分，還差 6 學分（選修）畢業；「電腦圖學」符合先修資格。
```

### 原始失敗案例（Failure Cases，已於作業三針對性強化）
1. **查無課程導致多餘重試**：查詢資料庫未收錄的「量子計算」時，Baseline 收到 `not_found` 後於 Step 2 主動縮短關鍵字為「量子」再次查詢 → 作業三透過 `retryable: false` 與 Loop Control 解決。
2. **未收錄入學年度（109 學年）**：`audit_credits` 攔截未建檔年度並回傳 `status: "error"` 防止模型亂套其他屆標準 → 作業三補充年度格式清洗與結構化支援年度提示。