# 全語音（單字＋例句）命名與產生設計（Max 2026-12-16 定稿）

## 目錄與檔名
- 檔名字元只用小寫 `a-z`、`0-9`、`-`。韓文只放在 `audio.json`（避免 NFC/NFD 變成兩個檔、逐位元比對的伺服器 404）。
- 句子：`ko/lesson/<課>/s<6 位序號>-<6 位十六進位>.mp3`，序號取自句子編號（`ex.ko.s.ko-a1-l001.000002` → `s000002`）。
- 單字：`ko/word/<詞類>-<10 位十六進位>.mp3`，詞類取自 atomId（`ko:n:이름` → `n`）。
- 代碼 ＝ `sha256( NFC( 內容編號 \n 念的字 \n 聲音 id ) )` 的前 6 位（句子）／10 位（單字）。先轉 NFC 再算；`plan` 會檢查撞號，撞了直接報錯。
- 編號、念的字、聲音 id 任一改變，檔名就變，不會被 Pages／瀏覽器／app 離線快取播到舊音。重錄後 `make` 會刪被取代的舊檔。
- 換了聲音的參考錄音但沿用同一個聲音 id，檔名不會變；要換就改聲音 id（`voices.json`，例 `yuna-2`）。
- 詞綴（`ko:affix:-님`）與單獨字母語尾（`ko:e:ㄴ`）不做單字音檔。日文、中文以後的單字照讀音分檔，不照字典原形（今日、多音字）。
- 單字編號用字典 atomId；現有 `ko/word_themes/` 不動。

## 對照清單 `audio.json`
- 每課 `ko/lesson/<課>/audio.json`、單字共用 `ko/word/audio.json`。
- 每筆：`id`（編號）、`text`（念的字）、`file`、`voice`（聲音 id）、`duration`（秒，量得到才有）、`bytes`、`verified`（Whisper 回聽是否對上；沒對上另記 `heard`）。句子另有 `role`。同一句可由不同角色或旁白念，依「編號＋角色」對應各自的音檔。
- 播放規則（之後網頁卡接）：audio.json 的 `text` 和目前課文一字不差才播音檔，否則退回瀏覽器語音。

## 聲音
- 課文句子沿用課程影片的韓素拉（`sora`）、陳怡君（`ijwin`，影片的 Annie 參考音）和佐藤由紀（`yuki`）。單字、課內教學例句及未分派角色的完整句子用 `narrator`（韓素拉參考音）。填空和選項片段不產生句子音檔。
- 引擎：Fish Audio Drama 3（ASUS 本機），與課程影片、t01 音檔同一套；回聽用 Whisper large-v3-turbo；音量兩段式 loudnorm 到 −16 LUFS，輸出 mono 24 kHz 64 kbps mp3。
- 參考錄音在 Mac `~/Dev/ops/video-input/lingourmet-v2/voices`，不進這個 repo。

## 腳本 `tools/voice_audio.py`
- `plan <課>`：逐筆列出缺檔、過期和 Whisper 未通過的項目，並檢查新計畫與現有清單是否撞號。
- `make <課>`：處理上述項目。通過的版本可沿用，全部通過後重跑做 0 筆。每做一筆就更新清單並記錄結果，中斷可續。需要 voice-stack 的 Python 和 `drama3-up`（用 `D3_LEASE` 登記，ASUS 被別的影音工作占用就排隊）。用 `--only <編號>` 重試指定項目，可用 `--seed` 換一組重試種子。仍有回聽失敗時回傳非零。
- `page <課>`：產生 `listen/<課>.html`（手機可開的試聽頁）。
- 三個命令都要明確提供來源。 `--content` 指向 `lingo-web-lite` 主分支的 `public/content/ko` 匯出，包含 `lessons/<課>.json` 和 `dictionary.json`。 `--core` 指向 `content-ko` 主分支的 `content_v2/review/lessons/<課>/core`，程式會逐句核對原文與每個話輪的角色，來源有差異會停止。字典已有的詞用 lemma，課程標記的專有姓名沿用原 atomId。
- 驗證：`uv run --no-project --with pytest pytest -q`。
