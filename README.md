# Visure

Visure is a PySide6 desktop scaffold for the Geoweb and Sister workflow. It accepts a file selection and checks whether the file is readable. Accepted formats, validation rules, and entry counting are pending. The bottom status bar shows scraping progress and OCR availability. Diagnostics are written to `logs/visure.log` in the working directory.

## Set up and run on Windows

From the project directory, run the setup script once, then start the app. Setup installs Python 3.12.10, the Microsoft Visual C++ runtime, and Node.js when needed. It prepares Playwright MCP and installs the Python dependencies in `.venv`. Windows may prompt for permission to install the Visual C++ runtime.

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

Install Chrome and the [Playwright extension](https://github.com/microsoft/playwright/blob/main/packages/extension/README.md#install-the-extension) in the profile you use for Geoweb. Visure starts Playwright MCP with `--extension` and uses the existing Chrome session when Chrome is open. An optional gitignored `.playwright-token` file at the project root contains only the raw extension token. With an absent or empty file, Chrome prompts for connection approval.

**Verify Log In** starts at the Geoweb services URL every time. The button is disabled while the check runs. If the session has expired, complete the manual login in Chrome, then click **Verify Log In** again. The same Playwright connection is reused while Visure remains open. **Start Scraping** reports that the subsequent checkpoints are pending.

1. Open `https://www.geoweb.it/PortaleGeoweb/Private/serviziPage.aspx?v=3`. The protected services page contains a link to `apriServizio.aspx?idServizio=1`. The live signed-out page redirects to `/PortaleGeoweb/oops/oopsPage.aspx` and displays “SESSIONE SCADUTA”.
   1. If the session has expired, open `https://www.geoweb.it/`. The usual redirect is to `https://www.geoweb.it/PortaleGeoweb/public/index.aspx`. Use the landing page regardless of whether that redirect occurs.
   2. Click the visible “Accedi” button (`#accedi`). Geoweb opens `#Modal-accesso` in the same tab for manual login.
2. Confirm that the current HTTPS hostname is `geoweb.it` or a subdomain of it and that the private page contains the Sister service link. Geoweb lands at `/PortaleGeoweb/private/index.aspx` after manual sign-in.
3. Open `https://www.geoweb.it/PortaleGeoweb/Private/apriServizio.aspx?idServizio=1`. On success, expect `https://sister3.agenziaentrate.gov.it/Servizi/` with “Conferma” visible. If the destination or control is unexpected, report the failure for the user to resolve. Automated recovery for login failures and unexpected redirects is deferred.
4. Click “Conferma” using `<CONFERMA_SELECTOR>`.

Checkpoints 3–4 are documented for future implementation. Checkpoints 5–8 are pending research. The activity log records Playwright calls, destinations, checked markers, elapsed times, and outcomes. It excludes URL queries, browser responses, extension tokens, and form contents.

Run the offline step 1 and Playwright adapter tests with `python -m unittest discover -s tests -v`.
