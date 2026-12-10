# Visure

Visure is a PySide6 desktop scaffold for the Geoweb and Sister workflow. It accepts a file selection and checks whether the file is readable. Accepted formats, validation rules, and entry counting are pending. The bottom status bar shows scraping progress and OCR availability. Diagnostics are written to `logs/visure.log` in the working directory.

## Set up and run on Windows

From the project directory, run the setup script once, then start the app. Setup installs Python 3.12.10 and the Microsoft Visual C++ runtime when needed and installs the app dependencies in `.venv`. Windows may prompt for permission to install the Visual C++ runtime.

```powershell
powershell -NoProfile -ExecutionPolicy Bypass -File .\scripts\setup-windows.ps1
.\.venv\Scripts\python.exe -m visure
```

## OCR models

Visure loads **SVTRv2** on startup using ONNX Runtime on the CPU. The model picker also offers PARSeq with autoregressive decoding on or off. Each model loads in the background when selected, and missing models download from their configured HTTPS source. Visure verifies the SHA-256 checksum before loading and keeps downloaded files in its local Windows app-data cache.

The SVTRv2 ONNX file comes from the [OAR OCR release](https://github.com/GreatV/oar-ocr/releases/tag/v0.3.0). Both verified PARSeq exports can be placed in the project's `artifacts/` folder for local use. To enable automatic PARSeq downloads on fresh installations, provide HTTPS URLs for those same files in the corresponding environment variables.

| Model | Local file | Download setting |
|---|---|---|
| PARSeq (non-autoregressive) | `artifacts/parseq-nar.onnx` | `VISURE_PARSEQ_NAR_URL` |
| PARSeq (autoregressive) | `artifacts/parseq-ar.onnx` | `VISURE_PARSEQ_AR_URL` |

Both PARSeq files use the official `parseq-bb5792a6.pt` weights, with one refinement pass. The export and parity check are in `scripts/export_parseq.py`; they use upstream commit `1902db043c029a7e03a3818c616c06600af574be` and require PyTorch, timm, PyYAML, ONNX, and ONNX Runtime. The OCR selector loads the models for future use by the scraping workflow.

## Browser checkpoints

Visure's desktop connection to Playwright is pending. The intended setup uses Chrome with Playwright's browser extension and starts the MCP server with `--extension`. The app should use the existing Chrome session when Chrome is open. An optional `.playwright-token` file contains the raw extension token. Without the file, Chrome prompts for connection approval.

1. Open `https://www.geoweb.it/PortaleGeoweb/Private/serviziPage.aspx?v=3`. Check for the authenticated page using `<AUTHENTICATED_PAGE_SELECTOR>`. The live signed-out page redirects to `/PortaleGeoweb/oops/oopsPage.aspx` and displays “SESSIONE SCADUTA”.
   1. If the session has expired, open `https://www.geoweb.it/`. The usual redirect is to `https://www.geoweb.it/PortaleGeoweb/public/index.aspx`. Use the landing page regardless of whether that redirect occurs.
   2. Click the visible “Accedi” button (`#accedi`). Geoweb opens `#Modal-accesso` in the same tab for manual login.
2. Confirm that the current hostname is `geoweb.it` or a subdomain of it, and verify the authenticated page.
3. Open `https://www.geoweb.it/PortaleGeoweb/Private/apriServizio.aspx?idServizio=1`. On success, expect `https://sister3.agenziaentrate.gov.it/Servizi/` with “Conferma” visible. If the destination or control is unexpected, report the failure for the user to resolve. Automated recovery for login failures and unexpected redirects is deferred.
4. Click “Conferma” using `<CONFERMA_SELECTOR>`.

Checkpoints 5–8 are pending research. Step 1 logs navigation, destinations, page checks, action outcomes, and errors without recording URL queries or form contents.

Run the offline step 1 tests with `python -m unittest discover -s tests -v`.
