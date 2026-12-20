# 全語音量產系統（tools/voice_catalog.py）

負責人 2026-12-19 核准做系統與小批；**全量生音尚未核准**，開跑前要另請負責人同意。計畫另存內部文件。

## 一張圖
需求清單（add／lesson-manifest）→ 增量判斷 → 待錄工作（run）→ 自動檢查 → 人工審聽（mark）→ 發布版本（release）→ 切換／回退（activate）

- 工作資料庫 `<work>/catalog.sqlite`（`--work` 或環境變數 `VOICE_WORK`；本機固定一處，不放可刪的 worktree）。表結構是計畫的 voice.sql 草案加 demand.text/file、take.checks、release.complete（`tools/voice_catalog.sql`）。**不進 git、不發布。**
- 寫入：一般寫入命令搶 `<work>/catalog.lock`；`run` 改搶各機器自己的 `run-<worker>.lock`（2026-12-19），所以甲機、乙機可以各開一個 `run` 同時領件，同一台不能開兩個。所有寫入用立即交易＋等候 60 秒，兩邊不會領到同一筆；開跑時只收拾自己上次中斷的工作和自己的 `tmp-run/<worker>/` 暫存子目錄（只清這一個目錄，名稱相近的別台不受影響）。正在錄（running）的工作不能核准、退回、`mark --redo` 或 `rerecord`，要等那台做完；run 寫錄音和工作結果前，在同一筆交易核對自己仍持有那筆 lease，不再持有就放棄這次錄音，不覆蓋新狀態。
- 兩台一起錄：甲機 `run --worker w1`（drama3-up，本機 18080）；乙機先跑 內部的啟動工具（本機 18081，經 gpu-share 跟 DeepSeek 輪流，DeepSeek 一要用就讓開），再 `run --worker w2 --url http://127.0.0.1:18081/v1/tts --desc`（從清單尾端往前領）。乙機被 DeepSeek 叫走時那台的 run 會因連不上而停，未完成的那筆下次開跑自動退回待錄。
- 命名沿用 `docs/NAMING_AND_DESIGN.md`；`add` 吃的清單每行要有 `file`（用 voice_audio 的 sentence_file／word_file 算）。`lesson-manifest <課> --content --core` 直接輸出整課清單。

## 1. 增量：什麼會重錄
重用鍵 `render_key` ＝ sha256(聲線版本、朗讀文字 NFC、讀法、風格、配方)；角色經 `voices.json` 的 `roles` 對到聲線。配方含模型、參考錄音摘要、參考稿、處理方式，換參考錄音或後製就是新配方。
- 同鍵已有核准錄音 → 「重用」，不排工作；換快照、改翻譯、多張卡引用同一句都不新增。
- 換角色／聲線、換讀法 → 新鍵 → 新增。
- 同一需求編號、同一快照出現不同原文或不同鍵 → 直接報錯，不覆蓋（同號異文由人判定；39／13／85 筆差異資料核對完後用 `add` 加入，例外寫 `exception`，不錄音）。

## 2. 工作紀錄與續跑
job 記狀態（pending→running→review→accepted／failed）、機器、重試次數、錯誤。`run` 開始時把上次中斷的 running 退回 pending，再依序做；成品先寫檔再入庫，已入庫的錄音不會重做。連續 3 筆同一原因失敗就停（不盲試）。`run --synth fake` 只空跑流程，假錄音不能核准、不能發布。

## 3. 審聽與退修
自動檢查：解碼、靜音、截尾、爆音（削波，以及開頭或結尾隔一段安靜後冒出的短促一聲）、音量（−16 LUFS±3、峰值）、字數與長度、轉錄比對朗讀稿。轉錄字不同但照標準發音必定同音（例：쌓다→싸타）算相符，`checks.homophone` 記 true；平音／緊音／送氣音不同、含外文或數字的不套用，仍算沒過。沒過的錄音存成 rejected 並記原因，自動重試最多 3 次，仍不過標 failed。自動全過只進 review，**要人工核准**：
- `list --state review` 看待聽清單（含轉錄結果）
- `mark <render_key 前綴> --take N --accept|--reject --by 人 --reason 理由 [--redo]`
- `rerecord <render_key 前綴> --reason 理由`：另存新檔（take_no 遞增），舊錄音和已發布版本不動；新錄音核准前，新版本仍用舊的已核准檔。

## 4. 發布與回退
`release <版本> --snapshot a,b [--activate] [--partial]` 產生 `<out>/<版本>/`：只有核准音檔（沿用既有檔名路徑）、`index.json`（id、角色、原文、檔、摘要、長度、缺漏與例外）和手機可開的 `listen.html`。版本目錄建立後不可覆寫（同名報錯）；缺核准錄音預設拒絕，要 `--partial` 才發並標 `complete:false`。`activate <版本>` 改寫 `current.json`，舊版保留，回退就是再 activate 舊版。`verify <版本>` 檢查摘要、可解碼、無多餘檔案。預設輸出在 `<work>/releases/`；要上 Pages 另走部署流程，這個工具不推送。

## 5. 匯入既有
- `import-audio ko/lesson/<課>/audio.json --snapshot S`、`import-audio ko/word/audio.json …`：Whisper 相符或人工驗收的視為已核准。
- `import-pilot <pilot100 目錄> --snapshot S`：C 款 100 筆，已選用錄音記 負責人 2026-12-19 驗收，其餘 6 份候選記為未選用。

## 全量預估（來自 PLAN 盤點，尚未開跑）
基準：句 16.7 秒、詞 7.4 秒（含自動重試），冷啟約 6 分鐘；不含人工聽審、等待與備份。

| 範圍 | 件數 | 甲機等效時間 | MP3 |
|---|---:|---:|---:|
| 學伴單一聲線：4,309 種句子＋7,225 種字面 | 11,534 | 約 34.8 小時 | 約 117 MB |
| 再加課程不同角色與台詞 967 組 | 12,501 | 累計約 39.3 小時 | 約 133 MB |
| 再加影片多出的 28,573 種字幕文字 | 41,074 | 累計約 171.9 小時 | 約 610 MB |

已完成可重用：C 款 100 筆、第 1 課 81 筆（用舊角色聲線，不屬於學伴單一聲線的件數）。建議先做第一檔，第二檔視實得吞吐重算，第三檔評估後再決定。
