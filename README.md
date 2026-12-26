# 臺北大學資工系智慧課程諮詢 Agent（`course-agent`）

本專案為 AI Agent 課程期末專案（作業四定稿版），實作一套部署於 **Podman** 容器環境、並串接本地端 **Ollama** 大語言模型的課程諮詢與畢業學分檢核系統。系統透過 **ReAct** 推理迴圈與確定性外部工具，協助學生以自然語言查詢課程資訊、檢核先修資格，並計算畢業學分缺口。

- **開發者**：張皓宇（學號：411285024，資訊工程學系）
- **Repository**：`https://github.com/haoyu6407-droid/course-agent`
- **當前版本**：`v3.0-hw4`

---

## 一、核心特色與架構選擇

- **語言推理與確定性運算分離**：將語意理解交由本地端 LLM，課程查詢、先修檢核、重複修課去重與學分加減全數由 Python 工具函式執行，降低模型幻覺與算術錯誤。
- **多階段輸入正規化與模糊比對（Enhanced 模式）**：支援課號連字號清洗（`CS-305` → `CS305`）、民國年度前綴擷取、英文課名別名對應（`Computer Graphics`）及同音錯字／後綴變體修正（如 `資料結購`、`電腦圖學概論`、`資料庫系通`）。
- **歧義防護與迴圈控制（Guardrails & Loop Control）**：透過相似度門檻降低相似課名誤配風險；查無資料或不支援學年度時回傳 `retryable: false` 與現有課程清單，並搭配 Agent 層重複呼叫攔截與最大步數限制。
- **全本地端容器化部署**：除本機 Ollama Server 外，執行環境完整封裝於 Podman，免除雲端 API 費用與資料外流風險。

### 技術選擇摘要（對齊期末定稿）

| 技術項目 | 是否使用 | 說明 |
| :--- | :---: | :--- |
| LLM | Yes | 本地端 Ollama（主力 `qwen2.5:3b`；對照 `qwen2.5:7b`） |
| Memory | Yes | 單一工作階段短期記憶（In-Memory Message List） |
| Tool | Yes | `query_course_db` 與 `audit_credits` 確定性工具 |
| ReAct | Yes | 支援多步查詢、觀察與迴圈控制（較作業一初版新增） |
| Guardrails | Yes | 輸入清洗、相似度門檻、`retryable: false` 與 Loop Control |
| RAG | No | 課程與門檻屬高度結構化 JSON 與數值規則，確定性工具比對更精準低延遲（較作業一初版調整） |
| Self-Reflection | No | 確定性查詢無需多輪自我反思，避免拉高本地 3B 模型延遲與漂移風險 |
| Multi-Agent | No | 單一 ReAct Agent 與兩項工具已可覆蓋核心需求 |

---

## 二、專案目錄結構

```text
course-agent/
├── Containerfile                        # Podman 容器建置檔
├── requirements.txt                     # Python 相依套件清單
├── .env.example                         # 環境變數範本（不含敏感憑證）
├── .gitignore                           # Git 忽略清單（排除 .env 等本機檔）
├── README.md                            # 專案說明與重現指南
├── data/
│   └── courses.json                     # 課程目錄、英文別名與 112/113 畢業門檻規則
├── src/
│   ├── agent.py                         # CourseAgent 核心與 CLI 互動進入點（ReAct、Memory、Loop Control）
│   └── tools.py                         # 確定性工具實作（支援 baseline / enhanced 模式）
├── tests/
│   ├── test_dataset.json                # 18 題自動化評測資料集（含 6 題歧義反例）
│   ├── run_eval.py                      # Before (Baseline) vs. After (Enhanced) 自動化評測腳本（預熱 + Tukey IQR 統計）
│   ├── eval_results.json                # 先前階段評測紀錄輸出
│   ├── eval_results_hw4_7b.json         # qwen2.5:7b 對照評測紀錄
│   └── eval_results_hw4_qwen2.5_3b.json # qwen2.5:3b 最終評測紀錄
└── documents/
    ├── 專案規劃文件_411285024_張皓宇.pdf  # 文件 A：專案規劃文件（正式版）
    └── 技術報告文件_411285024_張皓宇.pdf  # 文件 B：技術報告文件（正式版）
```

> **資料說明**：`data/courses.json` 目前採用精簡模擬資料（收錄 4 門代表性課程 `CS201`–`CS310` 與 112、113 學年度簡化畢業學分門檻），用於原型驗證與可預測之對照實驗；因資料層與程式邏輯解耦，後續可直接擴充匯入完整系所課表與歷年畢業規則。

---

## 三、Tool 定義與錯誤處理

系統於 `src/tools.py` 實作兩項外部工具，預設啟用 `mode="enhanced"` 強化邏輯（可透過環境變數 `AGENT_MODE=baseline` 切換回原版對照邏輯）：

| Tool 名稱 | 目的 | 輸入參數（Input） | 輸出格式（Output） | 錯誤處理與容錯機制（Error Handling） |
| :--- | :--- | :--- | :--- | :--- |
| `query_course_db` | 查詢系所課程資料庫，取得課程代碼、學分數、授課教師、開課時段與先修要求。 | `keyword`（string，選填）：課名、英文課名或代碼<br>`category`（string，選填）：`required` / `elective` | JSON 字串；成功時回傳 `status: "success"`、`courses`、`match_method` 與選填之 `auto_corrected`。 | 1. 內建五階段解析（課號清洗、英文對照、正式課名與俗稱、雙向子字串、`difflib` 模糊比對）。<br>2. 確定查無資料時回傳 `status: "not_found"`、`retryable: false` 與現有課程清單，防止重複重試。 |
| `audit_credits` | 依據入學年度與已修課程清單，進行確定性學分缺口計算與先修資格比對。 | `admission_year`（string，必填）：入學年度<br>`completed_courses`（array[string]，必填）：已修課程清單<br>`target_course`（string，選填）：欲檢核先修之課程 | JSON 字串；包含 `earned_credits`、`remaining_credits`、`unrecognized_courses`、`auto_corrected` 與 `prerequisite_check`。 | 1. 正規表達式自動清洗入學年度（如 `民國112學年度` → `112`）與課號（`CS-201` → `CS201`）。<br>2. 資料庫未收錄該年度時回傳 `status: "error"`、`retryable: false` 與支援年度清單。<br>3. 無法辨識課程歸入 `unrecognized_courses` 並視相似度提供 `suggestion`。 |

---

## 四、系統需求與環境設定（Installation & Configuration）

### 1. 系統需求（System Requirements）

- **作業系統**：Windows 10 / 11（PowerShell）、Linux 或 macOS
- **容器環境**：Podman 4.x 以上（Windows / macOS 請先執行 `podman machine start`）
- **本地模型服務**：Ollama 最新版（需預留約 2.5 GB 磁碟空間供 `qwen2.5:3b` 使用）
- **硬體建議**：8 GB 以上系統記憶體；具備 4 GB 以上 VRAM 之獨立顯示卡（入門級 4 GB VRAM 本地環境即可將 `qwen2.5:3b` 載入 GPU 加速推論）

### 2. 下載專案原始碼

```powershell
git clone [https://github.com/haoyu6407-droid/course-agent.git](https://github.com/haoyu6407-droid/course-agent.git)
cd course-agent
```

### 3. 安裝 Ollama 並拉取本地模型

```powershell
winget install Ollama.Ollama
```

*(若無法使用 `winget`，請至 Ollama 官網下載 Windows 安裝檔。安裝完成後請**重新開啟 PowerShell**。)*

```powershell
ollama --version
ollama pull qwen2.5:3b
ollama list
```

### 4. 設定 Ollama 接受 Podman 容器連線（Windows 必做）

Ollama 預設僅監聽 `127.0.0.1`，須將監聽位址設為 `0.0.0.0` 讓 Podman 容器可透過 `host.containers.internal` 存取：

```powershell
[System.Environment]::SetEnvironmentVariable("OLLAMA_HOST", "0.0.0.0", "User")
```

設定後，請於右下角系統匣對 **Ollama 圖示按右鍵 → Quit Ollama**，再從開始功能表重新啟動 Ollama。

*(若於 Linux 環境使用，可改加 `--network=host` 並將 `LLM_BASE_URL` 設為 `http://127.0.0.1:11434/v1`。)*

### 5. 建立 `.env` 環境變數檔

複製 `.env.example` 為 `.env`：

```powershell
Copy-Item .env.example .env
```

確認 `.env` 內容如下（請勿將 `.env` 提交至 Git）：

```env
LLM_API_KEY=ollama
LLM_BASE_URL=[http://host.containers.internal:11434/v1](http://host.containers.internal:11434/v1)
LLM_MODEL=qwen2.5:3b
LLM_TIMEOUT=180
AGENT_MODE=enhanced
```

### 6. 套件相依性（Dependencies）

本機端無須另外安裝 Python 環境；所有相依套件均於建置容器時依據 `requirements.txt` 自動安裝：

- `openai>=1.50.0`（呼叫本地 Ollama OpenAI-Compatible Endpoint）
- `python-dotenv>=1.0.1`（讀取 `.env` 設定檔）

---

## 五、建置、執行與測試（Build / Run / Test）

### 1. 建置容器映像檔（Build）

```powershell
podman build -t course-agent:hw4 -f Containerfile .
```

### 2. 啟動互動式課程諮詢 CLI（Run）

```powershell
podman run -it --rm --env-file .env course-agent:hw4
```

### 3. 執行 18 題自動化對照評測（Test）

掛載本機 `tests/` 目錄，依序執行 `baseline` 與 `enhanced` 模式（計時前自動執行 1 次冷啟動預熱，並採統一 Tukey IQR 口徑偵測離群值）：

```powershell
podman run -it --rm --env-file .env -v "${PWD}\tests:/app/tests" course-agent:hw4 python tests/run_eval.py
```

評測完成後，完整逐題結果會持久化寫入 `tests/eval_results_hw4_qwen2.5_3b.json`。

---

## 六、預期輸出與實測評估結果（Expected Output）

### `qwen2.5:3b`（18 題自動化評測總表）

| 指標（Metric） | Before（Baseline） | After（Enhanced） | 變化 |
| :--- | :---: | :---: | :---: |
| 準確性（Accuracy） | 12/18（66.7%） | **15/18（83.3%）** | **+16.6%** |
| 有效查詢 Tool 成功率\* | 76.9% | **92.3%** | **+15.4%** |
| 平均 LLM 呼叫次數（全 18 題） | 2.0 | 2.0 | +0.00 |
| 邊界錯誤平均 LLM 次數（T10–T12） | 2.0 | 2.0 | +0.00 |
| Loop Control 攔截次數 | 0 | 0 | +0 |
| 延遲 Raw Mean（未剔除） | 1.31s | 1.61s | +0.30s |
| 延遲 Median（P50） | 1.17s | 1.56s | +0.39s |
| 延遲 P95 / Max | 1.99s / 2.39s | 2.21s / 2.21s | - |
| 延遲 IQR 剔除後平均 | 1.31s | 1.54s | +0.23s |

- **IQR 離群值明細（上限 Q3 + 1.5 × IQR）**：
  - Baseline（上限 `3.24s`）：無
  - Enhanced（上限 `2.18s`）：`['T03(2.21s)', 'T05(2.21s)']`
- \*有效查詢 Tool 成功率分母為預期應成功查詢（`expect_tool_success=true`）之實際工具呼叫總次數。

### Enhanced 模式 3 題未通過簡析

- **T03（參數翻譯漂移）**：模型自行將中文課名改寫為 `DATASTRUCTURE` 與 `COMPUTERIMAGERY` 傳入工具，導致無法匹配並誤算剩餘 15 學分（正確應為 12 學分）。
- **T13（措辭未命中關鍵字）**：工具層已正確回傳 `status: "not_found"`（無偽陽性誤配），僅因回覆採用「尚未開設」而非評測腳本預設關鍵字組而被判 Fail。
- **T17（輸出解讀幻覺）**：工具層正確算得剩餘 9 學分並將「量子力學」列於 `unrecognized_courses`，但模型在最終文字中誤稱其為「選修課」。

*(註：T03 工具層回傳 `status: "success"`；有效查詢 Tool 成功率為 `92.3%`（12/13），主因係 T14 模型多帶了 `category: "required"`（`CS310` 屬選修）導致工具回傳 `not_found`，惟回覆中附帶的開設清單仍涵蓋 `CS310`，故判定通過。)*

### 跨規模硬體效能對照（入門級 4 GB VRAM 環境）

在相同 18 題測試集下，先期對照測試 `qwen2.5:7b`（Enhanced）之 `ollama ps` 顯示 `55% CPU / 45% GPU` 混合推論，有效查詢 Tool 成功率達 `100.0%`，但單題延遲 Raw Mean 為 `23.50s`（Median `24.01s`，P95 `34.15s` / Max `35.83s`，IQR 剔除 `T03(35.83s)` 後平均 `22.77s`）。考量 4 GB VRAM 限制與即時互動體驗，正式版採用 `qwen2.5:3b`（Raw Mean `1.61s`，速度約為 7B 混合推論的 **14.6 倍**）。

---

## 七、除錯建議（Troubleshooting）

| 常見問題 | 可能原因 | 排除方式 |
| :--- | :--- | :--- |
| **`Connection refused` 或無法連上 `11434` 埠** | Ollama 僅監聽 `127.0.0.1`，或 Windows 防火牆阻擋容器連線。 | 確認已設定 `OLLAMA_HOST=0.0.0.0` 並**完全退出再重啟 Ollama**；檢查防火牆是否允許 `11434` 埠。 |
| **`model 'qwen2.5:3b' not found`** | 本機尚未下載模型或 `.env` 名稱拼錯。 | 執行 `ollama pull qwen2.5:3b`，並用 `ollama list` 核對名稱與 `.env` 一致。 |
| **推論異常緩慢（單題 > 20 秒）** | 使用過大模型（如 7B）超出 VRAM，觸發 CPU 卸載運算。 | 另開視窗執行 `ollama ps` 檢查 `PROCESSOR` 比例；若吃重 CPU，執行 `ollama stop qwen2.5:7b` 並改用 `qwen2.5:3b`。 |
| **Podman 指令報無法連線至 daemon / machine** | Windows / macOS 的 Podman 虛擬機尚未啟動。 | 執行 `podman machine start` 後再重跑建置或執行指令。 |
| **PowerShell 掛載目錄 `-v` 報錯** | 路徑含空白或中文未加引號。 | 確認使用雙引號包覆：`-v "${PWD}\tests:/app/tests"`。 |
| **無法寫入 `eval_results_hw4_qwen2.5_3b.json`** | 檔案正被編輯器或程式鎖定。 | 關閉開啟中的 JSON 檔案後重新執行評測指令。 |

---

## 八、版本演進標籤（Git Tags）

- `v1.0-hw2`：作業二初版 ReAct Agent + 基礎工具與 Podman 容器化
- `v2.0-hw3`：作業三輸入清洗、模糊比對、Loop Control 與 12 題雲端 API 評測
- `v3.0-hw4`：作業四期末定稿（本地端 Ollama `qwen2.5:3b`、18 題含歧義反例、Tukey IQR 統一延遲口徑與兩份正式文件）