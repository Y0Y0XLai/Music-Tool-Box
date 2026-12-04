<div align="center">

<img src="docs/images/icon.png" width="96" height="96" alt="Music Toolbox">

# Music Toolbox

Windows 桌面音樂下載與全標籤內嵌工具 — 一次輸出單一完整音訊檔案，直接內嵌 **歌名、歌手、專輯、曲號／年份、高解析封面與原文歌詞**（支援純單檔無側載，亦可選擇同步產生 `.lrc`）。

[![CI](https://github.com/Y0Y0XLai/Music-Tool-Box/actions/workflows/ci.yml/badge.svg)](https://github.com/Y0Y0XLai/Music-Tool-Box/actions/workflows/ci.yml)
[![Release](https://img.shields.io/github/v/release/Y0Y0XLai/Music-Tool-Box?style=flat-square&label=Release)](https://github.com/Y0Y0XLai/Music-Tool-Box/releases/latest)
![Platform](https://img.shields.io/badge/Platform-Windows%2010%20%2F%2011%20x64-0078D4?style=flat-square&logo=windows)
![Python](https://img.shields.io/badge/Python-3.12-3776AB?style=flat-square&logo=python&logoColor=white)
![UI](https://img.shields.io/badge/UI-PySide6--Essentials-41CD52?style=flat-square&logo=qt&logoColor=white)
![License](https://img.shields.io/badge/License-GPL--3.0-blue?style=flat-square)

</div>

---

## 介面預覽

| 淺色主題 · 線上搜尋與封面動態點綴色 | OLED 純黑主題 · 本地補全與寫入前後標籤差異 |
| :---: | :---: |
| ![淺色主題預覽](docs/images/preview-light.png) | ![OLED 深色主題預覽](docs/images/preview-dark.png) |

---

## 核心功能

1. **線上搜尋下載、自訂 GD 音源與 5 檔音質選擇**
   - 預設同時查詢 GD 音樂台（`music.gdstudio.xyz`）公開 API 的 `joox` 與 `netease` 音源，亦支援「自訂...」多選 B 站（`bilibili`）、QQ 音樂、酷我、Tidal、Qobuz、Apple Music、YouTube Music、Spotify 或任意 GD 來源代碼；搭配固定位置搜尋欄、搜尋載入閃動骨架、動態來源／原版／Live 改編篩選膠囊與最近搜尋紀錄彈出層（可點選帶入、逐筆移除或捲動檢視）。
   - 支援 GD API 全 **5 檔音質**（`24-bit 無損 999` / `16-bit 無損 740` / `320 kbps 高品質` / `192 kbps 較高音質` / `128 kbps 標準音質`），可於主工具列與「設定 → 下載與音質」雙向即時切換，並與「24-bit 鎖定」自動連動。
   - 依核心歌名、歌手、CJK 繁簡正規化與版本詞比對，自動降權未被搜尋的 `Remix` / `Live` / `Cover` / `伴奏` 等版本；選擇無損檔位時透過 HTTP Range 實測 `fLaC` STREAMINFO 檔頭自動擇優，探測到多音源時可直接點擊音質列下拉切換音源版本。
2. **本地音檔、資料夾批次補全與持久化下載佇列**
   - **本地補全**：與線上搜尋各自維護獨立工作區狀態；拖放或選取本地音訊檔，自動解析檔名搜尋匹配資料、高解析封面與歌詞，並顯示寫入前後欄位差異（Before → After）與進階標籤（曲號、年份、專輯藝人）。
   - **批次補全**：載入或拖放資料夾（切換「含子資料夾」亦保留已匹配進度），單首失敗不影響其餘曲目；中途取消會完整保留資料夾與已備妥項目、自動取消勾選未完成曲目並於輸出按鈕即時顯示待輸出數量，隨時可點擊「繼續匹配」接續剩餘項目，亦支援「重試失敗」與右鍵「自訂關鍵字重搜」。
   - **下載佇列中心**：多選歌曲加入下載佇列，即時顯示下載進度與速率，自動持久化至同層 `tasks.json`（異常中斷或取消後自動重整狀態）。
   - **彈性輸出規則**：支援自訂檔名與子資料夾範本（如 `{artist}/{album}/{track} - {title}`）、同名檔案處理策略（覆寫／跳過／自動編號）、選用外掛 `.lrc` 同步輸出，以及全面原子化寫檔與原檔進階標籤保留保護。
3. **逐字原文歌詞、`*` 髒話還原與獨立下載**
   - 並行查詢 QQ 音樂（QRC）、酷狗（KRC）、網易雲（YRC）與 LRCLIB，嚴格**僅保留原文歌詞**（不混入翻譯與羅馬音）。
   - 偵測到 `*` 遮蔽字元時自動對齊乾淨參考源（優先 LRCLIB）還原原字並保留逐字毫秒時間軸；皆查無時自動以 GD 原文歌詞備援。
   - 支援 4 種歌詞格式免聯網即時切換（皆附播放器相容度標示）、±0.1s 單一歌詞延遲微調器（支援上下鍵與手動輸入秒數）、點擊歌詞行跳轉試聽，以及「獨立下載封面 / 獨立下載歌詞」與全尺寸封面燈箱檢視。
4. **Windows 原生超輕量試聽與同步歌詞對拍**
   - 直接呼叫 Windows 內建 `mfplay.dll`（無須額外 FFmpeg 依賴）試聽線上串流或本地音檔，支援播放／暫停、進度跳轉、靜音與音量調整；試聽時右側歌詞同步高亮捲動，GD 模式亦可一鍵「複製連結」。
5. **現代化雙欄介面、多款主題與內建自動更新**
   - 採用全高可收合左側導覽欄（收合後自動切換為圖示＋文字迷你導覽條）、跨分頁固定位置搜尋列、不換行且右緣自動吸附的可調寬表格，以及可收合右側檢視抽屜。
   - 內建 **System / Light / Dark / OLED / Nord** 5 款主題、自訂點綴色票與封面主色動態點綴、原生 Windows 10/11 標題列深淺色同步。
   - 支援單一實例防重複開啟（重複啟動自動喚醒主視窗）、系統匣最小化與完成通知、分類式可搜尋「設定」視窗（外觀即時預覽），以及內建 **GitHub Releases 自動更新檢查、SHA-256 校驗與自動套用重啟**。

---

## 免安裝版下載與使用（Windows）

1. 前往本專案的 [**GitHub Releases**](https://github.com/Y0Y0XLai/Music-Tool-Box/releases/latest) 頁面，下載最新的 `MusicToolbox-v*-win64-portable.zip`（壓縮包約 **31 MiB**，解壓後約 **74 MiB**）。
2. 將 `.zip` **完整解壓縮**至任意可寫入的資料夾（請勿直接在壓縮檔預覽內啟動，且搬移時請整個 `MusicToolbox\` 資料夾一起搬移）。
3. 雙擊 `MusicToolbox\MusicToolbox.exe` 即可使用，**無需安裝** Python、Git 或 `uv`，也不會寫入系統登錄檔。
4. 設定檔 `settings.json`、任務佇列 `tasks.json` 與預設輸出目錄 `output\` 皆儲存在 `MusicToolbox.exe` 同層資料夾；若維持預設輸出目錄，日後整個資料夾搬移至其他磁碟或路徑仍可正常啟動並自動對應至新位置下的 `output\`。

> [!NOTE]
> - **架構相容性**：發行包為 Windows 64-bit（`win64 / x64`）單一版本；Windows 11 ARM64 裝置可透過系統內建 x64 模擬器直接執行。
> - **Windows SmartScreen 提示**：本開源可攜執行檔尚未經過商業憑證數位簽章，首次啟動若出現「Windows 已保護您的電腦」，點選 **「其他資訊」→「仍要執行」** 即可。
> - **SHA-256 校驗（選用）**：每個釋出版本皆附帶 `.sha256` 校驗檔，可在 PowerShell 執行 `(Get-FileHash .\MusicToolbox-v*-win64-portable.zip -Algorithm SHA256).Hash` 比對完整性。
> - **軟體自動更新**：在可攜執行檔模式下，透過「設定 → 關於 → 檢查更新」或指令面板（`Ctrl+K`）即可檢查最新 Release、下載並驗證 SHA-256 後自動替換檔案並重新啟動（保留 `settings.json`、`tasks.json` 與 `output\`）。
> - **完整移除**：無需反安裝程式，直接刪除 `MusicToolbox` 資料夾即可；若需一併清除系統暫存與外部歌詞快取，移除前可於「設定 → 關於 → 清理快取」一鍵清除。

---

## 快捷鍵與操作技巧

| 操作 / 快捷鍵 | 說明 |
| --- | --- |
| `Ctrl + K` | 開啟快速指令面板（Command Palette） |
| `Ctrl + F` | 快速聚焦目前頁面的搜尋框 |
| `Ctrl + B` | 展開／收合左側導覽側邊欄 |
| `Ctrl + 1 / 2 / 3 / 4` | 切換「線上搜尋／本地補全／批次補全／下載佇列」 |
| `Ctrl + ,` | 開啟設定視窗 |
| `Ctrl + Enter` | 執行目前頁面的主要輸出／下載動作 |
| `Space` | 在非文字輸入焦點下快速切換試聽播放或暫停 |
| **拖放至視窗** | 拖放單一音檔切換「本地補全」、拖放資料夾切換「批次補全」、拖放圖片更換目前封面 |
| **封面與歌詞互動** | 點擊專輯封面開啟大圖燈箱；點選同步歌詞任意時間行可直接跳轉試聽進度 |

---

## 歌詞格式相容度與常見問題（FAQ）

### 1. 4 種輸出歌詞格式差異

| 介面顯示選項 | 輸出格式範例 | 相容度標示 | 適用播放器 |
| --- | --- | --- | --- |
| **增強型逐字** | `[00:01.200]<00:01.200>詞<00:01.600>彙` | 相容度：中 | 支援 Enhanced LRC 的逐字歌詞播放器 |
| **方括弧逐字** | `[00:01.200]詞[00:01.600]彙[00:02.000]` | 相容度：低 | 少數專吃連續方括弧逐字標籤的播放器 |
| **逐行 LRC** | `[00:01.200]整行歌詞` | 相容度：高 | 絕大多數支援同步歌詞的音樂播放器 |
| **純文字（無時間戳）** | `整行歌詞` | 相容度：最高 | 三星音樂、Apple Music 等僅支援純文字／內建極簡播放器 |

### 2. 支援哪些音訊與封面格式？

- **音訊格式**：`.flac`、`.mp3`、`.m4a`、`.wav`、`.ogg`、`.opus`（MP3／WAV 採用高相容 **ID3v2.3** 與標準 `APIC` 封裝，確保 Windows 檔案總管與內建媒體播放器正常顯示封面）。
- **封面壓縮保護**：高解析圖片若超過 `2048px` 或 `1.5 MB`（或使 FLAC Metadata 區塊接近 `3.8 MB`），預設會等比縮放並最佳化轉為 Baseline RGB JPEG 後寫入，避免 Windows 內建媒體播放器或硬體播放器無法播放或拒載封面。若需完整保留原始解析度，可於 **「設定 → 歌詞與封面 → 保留封面原圖不壓縮」** 開啟（原圖為 JPEG／PNG 時位元保留，WEBP／GIF 則無損轉為 PNG 維持相容性）。

### 3. 為什麼有時沒有拿到 24-bit 無損 FLAC？

- JOOX / 網易雲等音源部分曲目本身僅提供 16-bit CD FLAC 或 MP3；在目標音質設為 `24-bit 無損 (999)` 時，程式會先實測候選音檔檔頭確認真實位元深度，優先選擇 24-bit，若無則退而選擇目前最高規格。若不需要無損大檔，也可直接在工具列或設定切換至 `16-bit 無損` / `320K` / `192K` / `128K`；開啟 **「24-bit 鎖定」** 時會自動切回 `24-bit 無損` 並阻擋未達 24-bit 的下載。

---

## 從原始碼執行、測試與打包

### 直接啟動（免黑框視窗）

```bat
run.bat
```

首次執行會自動透過 `uv` 建立 `.venv` 並以背景無黑框方式啟動視窗介面。

### 使用 `uv` 指令

```powershell
uv sync --group dev
uv run music-toolbox
uv run pytest -v
```

### 本地建置免安裝 Portable Zip

```powershell
uv sync --group dev --group build
uv run --no-sync python packaging/build_portable.py
```

建置完成後會自動清理 `build/` 暫存目錄，並於 `dist\` 產生：
- `dist\MusicToolbox\`（免安裝可攜目錄，含 `MusicToolbox.exe` 與 `_internal\`）
- `dist\MusicToolbox-v<版號>-win64-portable.zip` 與對應 `.sha256` 校驗檔

### GitHub Actions 自動建置與發布

- [ci.yml](.github/workflows/ci.yml)：每次 Push / Pull Request 至 `main` / `master` 時，自動於 `windows-latest` 執行完整 `pytest` 測試套件。
- [release.yml](.github/workflows/release.yml)：推送 `v*` 標籤（例如 `git tag v0.1.0 && git push origin v0.1.0`）或在 Actions 分頁手動觸發 **Release Portable Zip** 時，自動跑完 `pytest`、打包免安裝 `.zip` + `.sha256`、啟動 `.exe --smoke-test` 驗證可用性，並於標籤觸發時自動建立 GitHub Release。

---

## 聲明、第三方致謝與授權

- 音訊串流、部分封面與備援歌詞來自 **GD音樂台 (`music.gdstudio.xyz`)**（CC BY-NC 4.0，僅限個人學習研究使用，請勿商用或高頻大量爬站）。
- 逐字歌詞搜尋、加密格式解密與時間軸轉換引擎採用 **[LDDC](https://github.com/chenmozhijin/LDDC)**（GPL-3.0）。
- 標籤寫入與封面控制參考 **[MusicTag](https://github.com/zsxink/MusicTag)** 之工程實作慣例。
- 本專案依 `LDDC` 授權條款採用 **GNU General Public License v3.0 (GPL-3.0)** 釋出，詳細說明與更新記錄請參閱：
  - [LICENSE](LICENSE)
  - [THIRD-PARTY-NOTICES.md](THIRD-PARTY-NOTICES.md)
  - [CHANGELOG.md](CHANGELOG.md)
  - [CONTRIBUTING.md](CONTRIBUTING.md)
