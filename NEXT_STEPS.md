# Remaining work

## Finish Job A

- [ ] **Confirm the input worksheet rule.** Visure accepts `.xlsx` workbooks and currently reads and writes the tab named exactly **Verifica particelle**, following Classamento. Confirm whether other worksheet names or a worksheet picker are needed. The current filter is **Esito** equal to **Corrispondenza numerica preliminare**.
- [ ] **Verify the parcel on the preview page.** Inspect the visible Comune, Foglio, and Particella text at `/Visure/vimm/RicercaIMM.do` and replace the always-true check in `visure/sister_request.py`. Stop before **Inoltra** if any value differs from the queued parcel.
- [ ] **Verify Sintetica and Inoltra live.** Check that the **Sintetica** radio stays selected, the optional PDF-format alert is accepted, and **Inoltra** leads to `/Visure/CheckRichiesta` with a numeric request ID. Confirm the manual continuation when Sister asks for a security code. Visure currently stops on that page.
- [ ] **Implement file-only PDF saving.** Inspect the **Salva** control and record the request URL, method, and required form fields when Playwright is available. Save the verified PDF as `VISURE_PDF/DOC_<request-id>.pdf` without opening it in Chrome or a PDF viewer. Visure currently stops before clicking **Salva**.
- [ ] **Validate PDF extraction against Sister output.** Use a real **Sintetica** PDF to verify the parcel header, Classamento table, and Excel values. The local sample PDFs were historical reports. Offline tests cover the expected layout and the separate Excel copy.
- [ ] **Run the complete queue live.** With at least two unique parcels and a duplicate eligible row, check that each unique parcel is submitted once, every matching row receives the result, and the next job returns to the Salerno form. Test resuming a confirmed request after an interrupted download.

## Check the Sister error seen after Applica

- [ ] If the unrecognized post-**Applica** error reappears, identify it from the saved HTML in `logs/browser-failures/`. Confirm whether that specific page should use the existing one-attempt **Esci** and **Verify Log In** recovery.
