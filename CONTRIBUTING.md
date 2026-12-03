# 參與貢獻指南 (Contributing)

感謝你對 **Music Tool Box** 的興趣！歡迎透過 Issue 回報問題、提出改善建議或提交 Pull Request。

## 開發環境需求

- Windows 10 / 11（音訊試聽與 Windows 可攜打包依賴 Windows 原生環境）
- Python **3.12**（見 [.python-version](.python-version)）
- [uv](https://docs.astral.sh/uv/) 套件管理工具

## 本機開發與測試流程

```powershell
# 1. 安裝執行與測試相依套件
uv sync --group dev

# 2. 啟動視窗介面（或直接雙擊 run.bat）
uv run music-toolbox

# 3. 執行完整測試套件（需全數通過，包含無頭 GUI 煙霧測試）
uv run --no-sync pytest -v
```

### 驗證可攜式打包（若變動了依賴或 `packaging/` 設定）

```powershell
uv sync --group dev --group build
uv run --no-sync python packaging/build_portable.py
.\dist\MusicToolBox\MusicToolBox.exe --smoke-test
```

## 提交 Pull Request 前的檢查清單

- **程式碼品質與結構**：新增或修改邏輯應附帶對應的 `pytest` 單元測試，並確保 `uv run --no-sync pytest -v` 全數通過且無新增警告。
- **維持輕量依賴**：GUI 請維持使用 `PySide6-Essentials`，勿改為引入完整 `PySide6` 或非必要的大型外部執行環境（如 FFmpeg）。
- **勿提交本機私人與執行產物**：請勿將 `.venv/`、`dist/`、`build/`、`output/` 或 `settings.json` 納入版控（[.gitignore](.gitignore) 已預設排除）。
- **切勿觸碰或內嵌個人資料與未經授權的音檔**：測試資料請一律使用合成樣本（如 `tests/` 內的最小 FLAC/MP3 緩衝）。

## 授權條款

依本專案所引用之核心元件條款，所有貢獻內容均以 **GNU General Public License v3.0 (GPL-3.0)** 授權釋出（詳見 [LICENSE](LICENSE)）。
