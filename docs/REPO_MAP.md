# Repo 地圖

> 先讀這頁，再只開需要的檔。核對版本 `38a0996`（2026-12-24）。跟程式不符時以程式為準，並改這頁。
> 這是公開 repo，內容直接由 GitHub Pages 提供：不要寫入任何私人資訊。

## 這個 repo 做什麼

存放並提供 Lingourmet 的語音檔，附產生與檢查語音的工具。repo 裡的路徑就是網址路徑，沒有建置步驟，所以改名或刪檔會直接弄壞網站上的連結。

| 路徑 | 內容 | 誰在用 |
|---|---|---|
| `ko/buddy/v1/` | 單字、例句錄音 約 1.3 萬段＋`index.json` | **線上**：網站 `src/data/voiceClips.ts` |
| `ko/word_themes/t01/` | 主題 1 錄音；`audio.json` 是「文字 → 完整網址」 | **線上**：網站 `scripts/sync_korean_word_theme.py` 把網址寫進主題資料 |
| `ko/lesson/`、`ko/word/` | 第 1 課試做 | 試聽頁 `listen/`、網站的教材盤點工具；播放程式沒用到 |

「網站」指 lingo-web-lite。

## 要做什麼 → 看哪裡

| 任務 | 先開 |
|---|---|
| 網站某句沒有錄音 | `ko/buddy/v1/index.json` 的 `codes`；算法 `tools/text_pack.py` 的 `code()` |
| 從發布版本產生新的錄音包 | `tools/text_pack.py <發布目錄> <輸出目錄>` |
| 大量錄音：續跑、審聽、重錄、發布 | `tools/voice_catalog.py`；說明 `docs/BATCH_SYSTEM.md` |
| 單課錄音、試聽頁 | `tools/voice_audio.py plan｜make｜page` |
| 檔名規則、聲音代號 | `docs/NAMING_AND_DESIGN.md`、`voices.json` |

## 怎麼驗

`uv run --no-project --with pytest pytest -q`（約一分鐘；不需要錄音模型）。

## 容易踩的坑

- 學伴錄音的檔名由文字算出，算法必須與網站 `src/data/voiceCode.mjs` 一致；改一邊就會全部找不到檔。查不到錄音時網站改用裝置語音，不會報錯。
- 同一段文字有兩個以上錄音時，`text_pack.py` 會跳過那段。
- `text_pack.py` 不覆寫已存在的輸出目錄，要給新目錄。
- 換了聲音的參考錄音卻沿用同一個聲音代號，檔名不會變；要換新代號（`docs/NAMING_AND_DESIGN.md`）。

## 不用讀

`ko/buddy/v1/`（178MB，別列目錄，用 `index.json` 查）、`logs/`、`docs/L001_TRIAL_REPORT.md`（試做紀錄）、`tools/voice_catalog.py` 整份（41KB，先 `--help`）。
