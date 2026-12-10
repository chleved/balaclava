# Visure

Visure is a PySide6 desktop scaffold for the Geoweb and Sister workflow. It accepts a file selection and checks whether the file is readable. Accepted formats, validation rules, and entry counting are pending. The browser buttons show the pending integration status. Diagnostics are written to `logs/visure.log` in the working directory.

## Run locally

```powershell
python -m pip install -e .
python -m visure
```

## Browser checkpoints

The browser integration is pending access to Playwright. The intended setup uses Chrome with Playwright's browser extension and `--extension`.

1. Open `https://www.geoweb.it/PortaleGeoweb/Private/serviziPage.aspx?v=3`. Check for the authenticated page using `<AUTHENTICATED_PAGE_SELECTOR>` and for “Session scaduta” using `<EXPIRED_SESSION_SELECTOR>`.
   1. If the session has expired, open `https://www.geoweb.it/`. The usual redirect is to `https://www.geoweb.it/PortaleGeoweb/public/index.aspx`. Use the landing page regardless of whether that redirect occurs.
   2. Click “Accedi” using `<ACCEDI_SELECTOR>`. Wait for the user to finish logging in. Automated login is deferred.
2. Confirm that the current hostname is `geoweb.it` or a subdomain of it, and verify the authenticated page.
3. Open `https://www.geoweb.it/PortaleGeoweb/Private/apriServizio.aspx?idServizio=1`. On success, expect `https://sister3.agenziaentrate.gov.it/Servizi/` with “Conferma” visible. If the destination or control is unexpected, report the failure for the user to resolve. Automated recovery for login failures and unexpected redirects is deferred.
4. Click “Conferma” using `<CONFERMA_SELECTOR>`.

Checkpoints 5–8 are pending research. When browser integration is available, log navigation attempts, destination checks, manual login handoffs, selector timeouts, action outcomes, and failures. Keep credentials, cookies, tokens, and input file contents out of the log.
