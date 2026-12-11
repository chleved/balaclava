# Visure

Visure is a PySide6 desktop app that verifies a Geoweb login and submits a cadastral search in Sister. The current workflow submits one placeholder entry. The file picker checks readability. The input format, entry counting, and result collection are still pending. The status bar shows browser progress and OCR model availability.

## Set up and run on Windows

Use 64-bit Windows, Chrome with the Playwright extension in your Geoweb profile, and a Geoweb account. From the project directory, run the setup script once, then start Visure. Setup installs Python 3.12.10, the Microsoft Visual C++ runtime, and Node.js when needed. It prepares Playwright MCP and installs the Python dependencies in `.venv`. Windows may prompt for permission to install the Visual C++ runtime.

```powershell
powershell -NoProfile -ExecutionPolicy Bypass -File .\scripts\setup-windows.ps1
.\.venv\Scripts\python.exe -m visure
```

If the Windows prerequisites and virtual environment are already in place, refresh the Python dependencies from the project directory with `.\.venv\Scripts\python.exe -m pip install -r requirements.txt`. The requirements file installs the project using the runtime dependencies declared in `pyproject.toml`, which are PySide6, ONNX Runtime, and the MCP Python SDK.

## OCR models

Visure loads **SVTRv2** on startup using ONNX Runtime on the CPU. The model picker also offers PARSeq with autoregressive decoding on or off. Switching models releases the active session before loading the new one in the background. Visure verifies each model's SHA-256 checksum before loading and stores downloads in its local Windows app-data cache.

SVTRv2 downloads from the OAR OCR release when a verified local copy is missing. Both verified PARSeq exports can be placed in the project's `artifacts/` folder for local use. To enable automatic PARSeq downloads on fresh installations, provide HTTPS URLs for those files in the corresponding environment variables. [OAR OCR release](https://github.com/GreatV/oar-ocr/releases/tag/v0.3.0)

| Model | Local file | Download setting |
|---|---|---|
| SVTRv2 (default) | `artifacts/ch_svtrv2_rec.onnx` | Downloads automatically |
| PARSeq (non-autoregressive) | `artifacts/parseq-nar.onnx` | `VISURE_PARSEQ_NAR_URL` |
| PARSeq (autoregressive) | `artifacts/parseq-ar.onnx` | `VISURE_PARSEQ_AR_URL` |

Both PARSeq files use the official `parseq-bb5792a6.pt` weights with one refinement pass. The export and parity check in `scripts/export_parseq.py` use upstream commit `1902db043c029a7e03a3818c616c06600af574be` and require NumPy, PyTorch, timm, PyYAML, ONNX, and ONNX Runtime.

In a standalone CPU test, all three models read the local sample image `testimg.jpg` as `ropidite`. Inference took 100 ms for SVTRv2, 33 ms for non-autoregressive PARSeq, and 56 ms for autoregressive PARSeq. These measurements exclude preprocessing and model loading. OCR inference is separate from the current browser workflow.

## Browser checkpoints

Install the extension in the Chrome profile you use for Geoweb. Visure starts Playwright MCP with `--extension` and uses the existing Chrome session when Chrome is open. An optional gitignored `.playwright-token` file at the project root contains only the raw extension token. When the file is missing or empty, Chrome prompts for connection approval. [Playwright extension setup](https://github.com/microsoft/playwright/blob/main/packages/extension/README.md#install-the-extension)

Use one Playwright connection for **Verify Log In** and **Start Scraping** during live tests. Opening `SceltaServizio.do` directly after the privacy page produced **Sessione scaduta** even on the same connection. The verified route enters through `Informativa.do` and follows **Conferma Lettura** when Sister shows it.

**Verify Log In** runs checkpoints 1–3, starting at the Geoweb services URL and stopping at Sister's privacy page or a verified service selection page. Complete Geoweb sign-in in Chrome if prompted, then click **Verify Log In** again. **Start Scraping** is enabled after verification and runs the Salerno setup and one placeholder entry. Both buttons are disabled while a browser action runs.

1. Open `https://www.geoweb.it/PortaleGeoweb/Private/serviziPage.aspx?v=3`. The protected services page contains a link to `apriServizio.aspx?idServizio=1`. The live signed-out page redirects to `/PortaleGeoweb/oops/oopsPage.aspx` and displays “SESSIONE SCADUTA”.
   1. If the session has expired, open `https://www.geoweb.it/`. The usual redirect is to `https://www.geoweb.it/PortaleGeoweb/public/index.aspx`. Use the landing page regardless of whether that redirect occurs.
   2. Click the visible “Accedi” button (`#accedi`). Geoweb opens `#Modal-accesso` in the same tab for manual login.
2. Verify the protected services URL directly. If Chrome is already on that page, check it in place. Otherwise navigate to it from the current page. If Geoweb displays “Sessione scaduta”, return to step 1.
3. Open `https://www.geoweb.it/PortaleGeoweb/Private/apriServizio.aspx?idServizio=1` and check the Sister destination.
   1. If “Conferma” is visible, click it and verify that Sister opens `https://sister3.agenziaentrate.gov.it/Servizi/InformativaPrivacy.do`. If the control is absent and Sister stays on the services page, try the privacy URL. A direct landing on the privacy or Visure service selection page also completes verification.
   2. If Sister opens `/Servizi/segnalazione_winid.jsp` and displays **Sessione già attiva**, click the **Accedi** link once and verify the resulting page. Sister warns that this invalidates the previous Sister session.
4. Open `https://sister3.agenziaentrate.gov.it/Visure/Informativa.do?tipo=/T/TM/VCVC_` to reach the provincial office dropdown. Sister can serve the dropdown on this URL directly.
   1. If the page shows **Conferma Lettura**, click that link and verify that the provincial office dropdown appears. When the dropdown is already visible, continue directly. Handle any other prompt manually in Chrome, then click **Verify Log In** again.

5. Select **SALERNO Territorio** in the dropdown next to “Ufficio provinciale di:”, then click **Applica**. Verify that Sister opens `https://sister3.agenziaentrate.gov.it/Visure/DataRichiesta.do`. The current job selects the province during setup, once per job.
6. Open `https://sister3.agenziaentrate.gov.it/Visure/SceltaLink.do?lista=IMM&codUfficio=FE` and verify the host, path, list, and office. This is the earliest return point for another job of the same type. If the browser is already there, reuse the page without selecting the province again.
7. Verify that the “Ufficio provinciale di:” heading names **SALERNO** or **SALERNO Territorio**. Then select **BUCCINO** in **Comune**, fill **Foglio** with `3` and **Particella** with `24`, and click **Visura**. These values are placeholders until the input format is defined. The Comune option must match the name exactly apart from case. If the office, option, or fields cannot be verified, stop on the current page and report the failed step.

The live submission for the placeholder entry landed on `/Visure/vimm/RicercaIMM.do`. Result collection is pending research. The activity log at `logs/visure.log` records Playwright calls, destinations, checked markers, elapsed times, and outcomes. It excludes URL queries, browser responses, extension tokens, and form contents.

Job workflows choose a route from the page they verify in Chrome. They can distinguish forms that share a URL by checking their controls or selected service. The ordered job runner supports saving each result before starting the next job. The GUI currently uses the route dispatcher for the Salerno placeholder and recognizes the same-job return point.

### Browser failures and recovery

For each new navigation, define the expected destination and any control that confirms the page is usable. Log the phase, intended destination, last observed page, and which check failed. A wrong destination or missing control alone leaves the cause unknown. Keep the recovery manual until the page marker and recovery steps have been confirmed.

| Phase | Evidence | Current handling |
|---|---|---|
| Geoweb login | The signed-out page displays **SESSIONE SCADUTA** at `/PortaleGeoweb/oops/oopsPage.aspx`. | Reopen Geoweb's login dialog and let the user sign in. |
| 3, open Sister | Playwright can fail to read the page during the Geoweb-to-Sister redirect. | Retry the page read up to twice. If the final read or destination check fails, leave Chrome at the failed page for inspection. |
| 4.1, open the Visure service | `Informativa.do` sometimes shows a **Conferma Lettura** link to `SceltaServizio.do` instead of displaying the provincial dropdown. | Follow the known link and verify the dropdown. For an unrecognized page or prompt, stop with Chrome open. |
| 5, apply the provincial office | Sister has shown **Sessione scaduta** after **Applica**. A separate run reached an unrecognized Sister error after **Applica** with no expiry marker. | For confirmed expiry, capture the page, click **Esci**, and run **Verify Log In** once. The other error still needs an identifying page marker before it can use the same recovery. |
| 7, verify the office and Comune | The live Salerno setup showed **SALERNO Territorio** in the heading and **BUCCINO** in the Comune dropdown. | Stop before filling the cadastral fields or clicking **Visura** if the heading or exact Comune option is missing. |

If a browser check fails, Visure saves `logs/browser-failure.json` with the failed phase, last Playwright action, and most recent page and control checks. When the tab is accessible, the report links to its full HTML in the gitignored `logs/browser-failures/` directory. The capture can contain private page contents.

When Sister explicitly shows **Sessione scaduta**, Visure captures the page, clicks **Esci**, and runs **Verify Log In** once. If **Esci** is missing or Sister expires again, Visure leaves Chrome on the current page and waits for the user to click **Verify Log In**. A successful explicit verification allows one new automatic recovery. For other failures, Visure stops at the current page and leaves it open in the **Visure** Chrome tab group.

## Tests

Run the offline test suite from the project directory.

```powershell
.\.venv\Scripts\python.exe -m unittest discover -s tests -v
```
