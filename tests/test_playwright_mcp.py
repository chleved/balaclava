import json
import re
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import AsyncMock, patch

from mcp.types import CallToolResult, TextContent

from visure.playwright_mcp import (
    TOKEN_VARIABLE,
    PlaywrightBrowser,
    PlaywrightConnectionError,
    server_parameters,
)
from visure.sister import ACTIVE_SESSION_URL, OPEN_SISTER_URL


class ParametersTests(unittest.TestCase):
    def test_token_is_optional_and_stays_out_of_arguments_and_logs(self) -> None:
        fake_token = "unit-test-token"
        with TemporaryDirectory() as folder, patch(
            "visure.playwright_mcp._node_executable", return_value=Path(folder) / "node.exe"
        ):
            root = Path(folder)
            prompt = server_parameters(root)
            self.assertIn("--extension", prompt.args)
            self.assertNotIn(TOKEN_VARIABLE, prompt.env)
            self.assertNotIn("--resume-session", prompt.args)

            (root / ".playwright-token").write_text(f"{fake_token}\n", encoding="utf-8")
            with self.assertLogs("visure.playwright_mcp") as captured:
                configured = server_parameters(root)
            self.assertEqual(configured.env[TOKEN_VARIABLE], fake_token)
            self.assertIn("--resume-session", configured.args)
            self.assertNotIn(fake_token, " ".join(configured.args + captured.output))


class PlaywrightBrowserTests(unittest.IsolatedAsyncioTestCase):
    async def test_sintetica_accepts_only_the_expected_pdf_alert(self) -> None:
        pdf_notice = (
            '### Modal state\n'
            '- ["alert" dialog with message "Attenzione: La visura Sintetica è disponibile solo nel formato PDF."]'
            ': can be handled by browser_handle_dialog'
        )
        for notice in ("", pdf_notice):
            with self.subTest(with_dialog=bool(notice)):
                session = AsyncMock()
                before = CallToolResult(content=[TextContent(
                    type="text", text='### Result\n{"checked": false, "pdfFormat": false}',
                )])
                clicked = CallToolResult(content=[TextContent(type="text", text=notice)])
                after = CallToolResult(content=[TextContent(
                    type="text", text='### Result\n{"checked": true, "pdfFormat": true}',
                )])
                session.call_tool.side_effect = (
                    [before, clicked, CallToolResult(content=[]), after] if notice else [before, clicked, after]
                )

                await PlaywrightBrowser(session).select_synthetic_pdf()

                calls = [call.args for call in session.call_tool.await_args_list]
                self.assertEqual(calls[1], ("browser_click", {
                    "target": 'input[type="radio"][name="tipoVisura"][value="4"]:visible',
                }))
                self.assertEqual(calls[2:-1], [("browser_handle_dialog", {"accept": True})] if notice else [])
                self.assertIn("formato documento: pdf", calls[-1][1]["function"])

    async def test_sintetica_leaves_unexpected_dialog_open(self) -> None:
        session = AsyncMock()
        session.call_tool.side_effect = [
            CallToolResult(content=[TextContent(type="text", text='### Result\n{"checked": false}')]),
            CallToolResult(content=[TextContent(
                type="text", text='### Modal state\n- ["confirm" dialog with message "Request approval"]: '
                "can be handled by browser_handle_dialog",
            )]),
        ]
        with self.assertRaisesRegex(PlaywrightConnectionError, "unexpected browser dialog"):
            await PlaywrightBrowser(session).select_synthetic_pdf()

        self.assertEqual([call.args[0] for call in session.call_tool.await_args_list], [
            "browser_evaluate", "browser_click",
        ])

    async def test_sintetica_requires_pdf_format_even_if_radio_is_already_selected(self) -> None:
        session = AsyncMock()
        session.call_tool.return_value = CallToolResult(content=[TextContent(
            type="text", text='### Result\n{"checked": true, "pdfFormat": false}',
        )])
        with self.assertRaisesRegex(PlaywrightConnectionError, "PDF format"):
            await PlaywrightBrowser(session).select_synthetic_pdf()
        self.assertEqual(session.call_tool.await_count, 1)

    async def test_unverified_pdf_download_does_not_click_save(self) -> None:
        session = AsyncMock()
        with self.assertRaisesRegex(PlaywrightConnectionError, "file-only PDF download is pending"):
            await PlaywrightBrowser(session).save_sister_pdf("123", Path("DOC_123.pdf"))
        session.call_tool.assert_not_awaited()

    async def test_capturing_page_html_preserves_original_failure_trace(self) -> None:
        html = "<!DOCTYPE html>\n<html><body>" + "x" * 150_000 + "</body></html>"
        session = AsyncMock()
        session.call_tool.return_value = CallToolResult(content=[TextContent(
            type="text", text=f"### Result\n{json.dumps(html)}",
        )])
        browser = PlaywrightBrowser(session)
        browser.trace.last_action = "browser_click"
        browser.trace.action_outcome = "failed"

        self.assertEqual(await browser.capture_page_html(), html)
        self.assertEqual(browser.trace.last_action, "browser_click")
        self.assertEqual(browser.trace.action_outcome, "failed")
        self.assertIn("document.documentElement.outerHTML", session.call_tool.await_args.args[1]["function"])

    async def test_dropdown_requires_full_label_matching_ignoring_case(self) -> None:
        session = AsyncMock()
        session.call_tool.side_effect = [
            CallToolResult(content=[TextContent(
                type="text", text='### Result\n{"target":"#comune","value":"B242"}'
            )]),
            CallToolResult(content=[]),
            CallToolResult(content=[TextContent(type="text", text="### Result\ntrue")]),
        ]
        self.assertTrue(await PlaywrightBrowser(session).select_labeled_option("Comune", "bUcCiNo"))
        match_script = session.call_tool.await_args_list[0].args[1]["function"]
        self.assertIn("toLowerCase()", match_script)
        self.assertIn('const expectedOption = "buccino"', match_script)
        self.assertIn("normalize(option.label) === expectedOption", match_script)

    async def test_fill_input_types_without_submitting_and_checks_the_value(self) -> None:
        session = AsyncMock()
        session.call_tool.side_effect = [
            CallToolResult(content=[TextContent(type="text", text='### Result\n{"target":"#foglio"}')]),
            CallToolResult(content=[]),
            CallToolResult(content=[TextContent(type="text", text="### Result\nfalse")]),
        ]
        result = await PlaywrightBrowser(session).fill_labeled_input("Foglio", "03")
        self.assertFalse(result)
        self.assertEqual(session.call_tool.await_args_list[1].args, (
            "browser_type", {"target": "#foglio", "text": "03", "submit": False},
        ))

    async def test_fill_input_uses_the_preceding_for_label_to_disambiguate_fields(self) -> None:
        target = 'input[name="particella1"]'
        session = AsyncMock()
        session.call_tool.side_effect = [
            CallToolResult(content=[TextContent(
                type="text", text="### Result\n" + json.dumps({"target": target}),
            )]),
            CallToolResult(content=[]),
            CallToolResult(content=[TextContent(type="text", text="### Result\ntrue")]),
        ]
        self.assertTrue(await PlaywrightBrowser(session).fill_labeled_input("Particella", "24"))
        match_script = session.call_tool.await_args_list[0].args[1]["function"]
        self.assertIn("previous.querySelectorAll('label[for]')", match_script)
        self.assertIn("label.htmlFor === control.name", match_script)
        self.assertEqual(session.call_tool.await_args_list[1].args, (
            "browser_type", {"target": target, "text": "24", "submit": False},
        ))

    async def test_select_option_uses_the_value_for_the_matching_label(self) -> None:
        session = AsyncMock()
        session.call_tool.side_effect = [
            CallToolResult(content=[TextContent(
                type="text", text='### Result\n{"target":"#province","value":"SA"}'
            )]),
            CallToolResult(content=[]),
            CallToolResult(content=[TextContent(type="text", text="### Result\ntrue")]),
        ]
        result = await PlaywrightBrowser(session).select_labeled_option("Ufficio provinciale di:", "SALERNO")
        self.assertTrue(result)
        self.assertEqual(session.call_tool.await_args_list[1].args, (
            "browser_select_option", {"target": "#province", "values": ["SA"]},
        ))

    async def test_select_option_leaves_unidentified_dropdown_untouched(self) -> None:
        session = AsyncMock()
        session.call_tool.return_value = CallToolResult(
            content=[TextContent(type="text", text="### Result\nnull")]
        )
        self.assertFalse(await PlaywrightBrowser(session).select_labeled_option("Ufficio provinciale di:", "SALERNO"))
        self.assertEqual(session.call_tool.await_count, 1)

    async def test_optional_click_skips_an_absent_control(self) -> None:
        session = AsyncMock()
        session.call_tool.return_value = CallToolResult(
            content=[TextContent(type="text", text="### Result\n[]")]
        )
        self.assertFalse(await PlaywrightBrowser(session).click_control_if_visible("Conferma"))
        self.assertEqual(session.call_tool.await_count, 1)

    async def test_optional_click_uses_the_matching_accessible_control(self) -> None:
        session = AsyncMock()
        session.call_tool.side_effect = [
            CallToolResult(content=[TextContent(type="text", text='### Result\n["button"]')]),
            CallToolResult(content=[]),
        ]
        self.assertTrue(await PlaywrightBrowser(session).click_control_if_visible("Conferma"))
        session.call_tool.assert_awaited_with("browser_click", {
            "target": 'internal:role=button[name="Conferma"i]',
        })

    async def test_link_click_checks_visible_label_and_full_destination(self) -> None:
        url = "https://sister3.agenziaentrate.gov.it/Servizi/AccessoNewWindow"
        session = AsyncMock()
        session.call_tool.side_effect = [
            CallToolResult(content=[TextContent(type="text", text='### Result\n["AccessoNewWindow"]')]),
            CallToolResult(content=[]),
        ]
        self.assertTrue(await PlaywrightBrowser(session).click_link_if_visible("Accedi", url))
        lookup = session.call_tool.await_args_list[0].args[1]["function"]
        self.assertIn("querySelectorAll('a[href]')", lookup)
        self.assertIn('link.innerText.trim().toLowerCase() === "accedi"', lookup)
        self.assertIn(f'link.href === "{url}"', lookup)
        session.call_tool.assert_awaited_with("browser_click", {
            "target": 'a[href="AccessoNewWindow"]:visible >> internal:text="Accedi"i',
        })

    async def test_link_click_skips_missing_or_ambiguous_matches(self) -> None:
        for result in ('[]', '["AccessoNewWindow","AccessoNewWindow"]'):
            with self.subTest(result=result):
                session = AsyncMock()
                session.call_tool.return_value = CallToolResult(
                    content=[TextContent(type="text", text=f"### Result\n{result}")]
                )
                browser = PlaywrightBrowser(session)
                url = "https://sister3.agenziaentrate.gov.it/Servizi/AccessoNewWindow"
                if result == '[]':
                    self.assertFalse(await browser.click_link_if_visible("Accedi", url))
                else:
                    with self.assertRaisesRegex(PlaywrightConnectionError, "unique Accedi link"):
                        await browser.click_link_if_visible("Accedi", url)
                self.assertEqual(session.call_tool.await_count, 1)

    async def test_navigation_and_checks_use_the_browser_page(self) -> None:
        destination = "https://www.geoweb.it/PortaleGeoweb/oops/oopsPage.aspx"
        session = AsyncMock()
        session.call_tool.side_effect = [
            CallToolResult(content=[]),
            CallToolResult(content=[TextContent(
                type="text", text=f'### Result\n{{"url":"{destination}"}}\n### Page'
            )]),
            CallToolResult(content=[TextContent(type="text", text="### Result\ntrue\n### Page")]),
        ]
        browser = PlaywrightBrowser(session)
        self.assertEqual(await browser.navigate("https://www.geoweb.it/"), destination)
        self.assertTrue(await browser.visible_text(re.compile("Sessione scaduta", re.IGNORECASE)))
        self.assertEqual(
            [call.args[0] for call in session.call_tool.await_args_list],
            ["browser_navigate", "browser_evaluate", "browser_evaluate"],
        )

    async def test_sister_redirect_retries_only_the_page_read(self) -> None:
        def page(url: str) -> CallToolResult:
            return CallToolResult(content=[TextContent(
                type="text", text="### Result\n" + json.dumps({"url": url}),
            )])

        session = AsyncMock()
        session.call_tool.side_effect = [
            CallToolResult(content=[]),
            CallToolResult(isError=True, content=[]),
            page(OPEN_SISTER_URL),
            page(ACTIVE_SESSION_URL),
        ]
        with patch("visure.playwright_mcp.asyncio.sleep", new_callable=AsyncMock) as pause:
            result = await PlaywrightBrowser(session).navigate(OPEN_SISTER_URL, wait_for_redirect=True)

        self.assertEqual(result, ACTIVE_SESSION_URL)
        self.assertEqual(pause.await_count, 2)
        self.assertEqual(
            [call.args[0] for call in session.call_tool.await_args_list],
            ["browser_navigate", "browser_evaluate", "browser_evaluate", "browser_evaluate"],
        )

    async def test_sister_redirect_stops_after_repeated_page_read_failures(self) -> None:
        session = AsyncMock()
        failure = CallToolResult(isError=True, content=[])
        session.call_tool.side_effect = [CallToolResult(content=[]), failure, failure, failure]
        with patch("visure.playwright_mcp.asyncio.sleep", new_callable=AsyncMock) as pause:
            with self.assertRaisesRegex(PlaywrightConnectionError, "browser_evaluate"):
                await PlaywrightBrowser(session).navigate(OPEN_SISTER_URL, wait_for_redirect=True)

        self.assertEqual(pause.await_count, 2)
        self.assertEqual(session.call_tool.await_count, 4)

    async def test_failure_logs_the_action_without_the_tool_response(self) -> None:
        session = AsyncMock()
        session.call_tool.return_value = CallToolResult(
            isError=True, content=[TextContent(type="text", text="secret-in-browser-response")]
        )
        with self.assertLogs("visure.playwright_mcp") as captured:
            with self.assertRaisesRegex(PlaywrightConnectionError, "browser_click"):
                await PlaywrightBrowser(session).click("#accedi")
        self.assertIn("action=browser_click outcome=failed", "\n".join(captured.output))
        self.assertNotIn("secret-in-browser-response", "\n".join(captured.output))
