# lingo-audio

新對話先讀 [docs/REPO_MAP.md](docs/REPO_MAP.md)。

Lingourmet 的音檔由 [GitHub Pages](https://stasischen.github.io/lingo-audio/) 提供。

- 單字主題音檔在 `ko/word_themes/<主題>/`，每個主題的 `audio.json` 記錄完整網址。
- 課文音檔在 `ko/lesson/<課>/`，單字音檔在 `ko/word/`。兩者的 `audio.json` 記錄原文、聲音和相對於儲存庫根目錄的檔案路徑。
- 學伴聲音（單字、例句）在 `ko/buddy/v1/`，共 11,067 段。檔名由文字算出，`index.json` 列出有哪些，由 `tools/text_pack.py` 從發布版本產生。

學伴聲音是 AI 合成語音，聲線由文字描述生成，未使用真人錄音。Built with Fish Audio（Drama 3，Fish Audio Community License）。

全語音的 [命名規則與操作](docs/NAMING_AND_DESIGN.md)、[第 1 課試做報告](docs/L001_TRIAL_REPORT.md) 和 [試聽頁](listen/ko-a1-l001.html)。

量產系統（版本、增量、續跑、審聽、匯出）見 [BATCH_SYSTEM](docs/BATCH_SYSTEM.md)。
