# Third-Party Notices & Upstream Attribution

`BetterSP` is built upon and extends the open-source `MaaMCP` and `MaaFramework` ecosystem.

## 1. MaaMCP (`MaaXYZ/MaaMCP` / `MistEO/MaaMCP`, v1.3.0)
- **Author**: MistEO (`misteo@outlook.com`) & MaaXYZ Contributors
- **Upstream Repository**: https://github.com/MaaXYZ/MaaMCP
- **License**: GNU Affero General Public License v3.0 or later (`AGPL-3.0-or-later`)
- **Usage in BetterSP**: The `maa_mcp/` package directory is vendored from the official `maa-mcp` `1.3.0` source distribution to preserve 100% compatibility with standard MaaMCP tools (`find_window_list`, `connect_window`, `screencap`, `ocr`, `click`, `scroll`, `run_pipeline`, `save_pipeline`, etc.), while `bettersp/` extends the server with Dual-Brain Silver Palace capabilities, Streamable-HTTP elevated bridging, Set-of-Mark grounding, closed-loop input verification, self-healing unstuck recovery, and account-safety guardrails.

## 2. MaaFramework (`MaaXYZ/MaaFramework`)
- **Author**: MaaXYZ Organization
- **Upstream Repository**: https://github.com/MaaXYZ/MaaFramework
- **License**: GNU Lesser General Public License v3.0 (`LGPL-3.0-only`)
- **OCR Assets**: `MaaCommonAssets` / `ppocr_v5` Chinese OCR model weights (Apache-2.0 / PaddleOCR)
## 3. Training reference data

The character, item and dungeon associations in `bettersp/materials.py` are an offline factual lookup derived from the SilverWiki index distributed with [ok-sp](https://github.com/Els00Qan/ok-sp) v0.2.15 (`silver_index.json`, attributed there to [SilverWiki](https://silverwiki.pages.dev/)). The lookup contains no player inventory, images, model weights or upstream executable code. See [research notes](docs/GAMEPLAY.md) for additional references.
