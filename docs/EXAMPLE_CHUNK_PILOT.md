# 例句句塊原錄音時間試做

2026-12-22。只做 30 句，負責人試聽同意後才擴大。既有錄音、句塊來源與 content-ko 不修改，試聽 HTML 只留本機。

## 用法

`tools/example_chunk_pilot.py <sentence-bank/core.json> <buddy release> <ko/buddy/v1> <韓文 wav2vec2 模型目錄> <candidates.json>`

使用既有 release 索引與網站版錄音比對 SHA-256，在來源句塊數至少 2 的例句中按韓文字數等距抽 30 句。WhisperX 對齊韓文 wav2vec2，保留來源 atom 順序與文字。無法對齊或詞分數低於 0.5 的句塊不收。

`tools/check_example_chunks.py <candidates.json> <ko/buddy/v1> <faster-whisper-large-v3-turbo 模型目錄> <checked.json>`

對每段聲音獨立辨識，不提供參考文字。比較韓文字，且含其他語文或數字就不通過。狀態 `machine-pass` 只是機器檢查合格，仍要聽原音是否切到前後字。無法確認的為 `rejected` 或 `unaligned`，保持靜音。

`tools/example_chunk_listen.py <checked.json> <ko/buddy/v1> <private-listen.html>`

自含 HTML，開檔即可聽 30 句及機器檢查通過的片段，不需要網路。輸出先驗證每個原錄音的 SHA-256。禁止把 HTML 放進 GitHub Pages 或發布到外部。

## 網站索引

網站從錄音包 `ko/buddy/v1/example-chunks.json` 讀取 schema 1。單句包括 `id`、`text`、`clip`、`sha256`、`chunks`。`chunks` 按原句塊順序儲存 `text`、`startChar`、`endChar`（原句 UTF-16 起訖）、`startMs`、`endMs`、`status`。網站只播 `approved` 的句塊，在播放前再次驗證錄音內容雜湊。機器檢查的 JSON 留本機，等聽感確認及明示擴大授權後才提供核准資料。
