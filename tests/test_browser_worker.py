import asyncio
import json
import unittest
from contextlib import asynccontextmanager, suppress
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import AsyncMock, call, patch

from visure.browser_diagnostics import BrowserTrace
from visure.browser_worker import BrowserAction, BrowserWorker
from visure.classamento_workbook import ClassamentoWorkbook, Parcel
from visure.geoweb import HOME_URL, LOGIN_BUTTON, LOGIN_DIALOG, SERVICES_URL
from visure.playwright_mcp import PlaywrightConnectionError
from visure.salerno_batch import SalernoBatch
from visure.sister import (
    OPEN_SISTER_URL, PRIVACY_URL, REQUEST_DATA_URL, SALERNO_RETURN_URL, SISTER_SERVICES_URL, VISURE_URL,
    VISURA_PREVIEW_URL, VISURA_READY_URL, VISURE_ENTRY_URL, SisterCheckError, SisterState,
)


class UsingTheSameChromeTest(unittest.IsolatedAsyncioTestCase):
    def create_worker(self) -> BrowserWorker:
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        root = Path(folder.name)
        parcel = Parcel("BUCCINO", "B242", 3, 24)
        workbook = ClassamentoWorkbook(root / "input.xlsx", "Parcels", (parcel,), 1, ((2, parcel),))
        worker = BrowserWorker(root)
        worker.batch = SalernoBatch(workbook, root / "output.xlsx")
        return worker

    async def test_sister_expiry_restarts_login_without_replaying_the_job(self) -> None:
        for raises in (False, True):
            with self.subTest(raises=raises):
                worker = self.create_worker()
                worker.action = BrowserAction.START_JOB
                trace = BrowserTrace()
                browser = AsyncMock()
                browser.capture_page_html.return_value = "<html><body>Sessione scaduta</body></html>"
                browser.click_control_if_visible.return_value = True

                async def expired(*_):
                    trace.observe_page(SISTER_SERVICES_URL, {"session_expired": True})
                    if raises:
                        raise SisterCheckError("The selection page did not open")
                    return SisterState.MANUAL_ACTION

                with (
                    patch("visure.salerno_batch.prepare_salerno_job", side_effect=expired) as prepare,
                    patch.object(worker, "_verify_login", return_value=("Login verified", True)) as verify,
                    patch("visure.salerno_batch.submit_salerno_entry") as submit,
                ):
                    self.assertEqual(await worker._run_action(browser, trace, True), ("Login verified", True))
                prepare.assert_awaited_once()
                verify.assert_awaited_once_with(browser, trace)
                submit.assert_not_awaited()
                report = json.loads(
                    (worker.project_root / "logs" / "browser-failure.json").read_text(encoding="utf-8")
                )
                self.assertEqual(report["reason"], "SisterSessionExpired")
                self.assertEqual(
                    (worker.project_root / report["html_file"]).read_text(encoding="utf-8"),
                    browser.capture_page_html.return_value,
                )
                self.assertEqual(browser.mock_calls[:3], [
                    call.capture_page_html(), call.current_url(), call.click_control_if_visible("Esci"),
                ])

    async def test_sister_expiry_restarts_verification_at_most_once(self) -> None:
        worker = self.create_worker()
        trace = BrowserTrace()

        async def expired(*_):
            trace.observe_page(SISTER_SERVICES_URL, {"session_expired": True})
            raise SisterCheckError("Sister still reports expiry")

        with patch.object(worker, "_verify_login", side_effect=expired) as verify:
            with self.assertRaisesRegex(SisterCheckError, "still reports expiry"):
                await worker._run_action(AsyncMock(), trace, False)
        self.assertEqual(verify.await_count, 2)

    async def test_sister_expiry_after_recovery_requires_explicit_verification(self) -> None:
        worker = self.create_worker()
        browser = AsyncMock()
        worker.action = BrowserAction.START_JOB

        async def expired(*_):
            browser.trace.observe_page(SISTER_SERVICES_URL, {"session_expired": True})
            return SisterState.MANUAL_ACTION

        async def run_action(job_ready=True):
            browser.trace = BrowserTrace()
            return await worker._run_action(browser, browser.trace, job_ready)

        with (
            patch("visure.salerno_batch.prepare_salerno_job", side_effect=expired),
            patch.object(worker, "_verify_login", return_value=("Login verified", True)) as verify,
        ):
            self.assertEqual(await run_action(), ("Login verified", True))
            message, ready = await run_action()
            self.assertIn("expired again", message)
            self.assertFalse(ready)
            self.assertTrue(browser.trace.sister_session_expired())
            verify.assert_awaited_once()
            browser.click_control_if_visible.assert_awaited_once_with("Esci")

            worker.action = BrowserAction.VERIFY_LOGIN
            self.assertEqual(await run_action(job_ready=False), ("Login verified", True))
            worker.action = BrowserAction.START_JOB
            self.assertEqual(await run_action(), ("Login verified", True))
            self.assertEqual(verify.await_count, 3)

    async def test_sister_expiry_without_esci_stops_before_verification(self) -> None:
        worker = self.create_worker()
        worker.action = BrowserAction.START_JOB
        trace = BrowserTrace()
        browser = AsyncMock()
        browser.click_control_if_visible.return_value = False

        async def expired(*_):
            trace.observe_page(SISTER_SERVICES_URL, {"session_expired": True})
            return SisterState.MANUAL_ACTION

        with (
            patch("visure.salerno_batch.prepare_salerno_job", side_effect=expired),
            patch.object(worker, "_verify_login") as verify,
        ):
            message, ready = await worker._run_action(browser, trace, True)

        self.assertIn("Esci is unavailable", message)
        self.assertFalse(ready)
        verify.assert_not_awaited()

    async def test_each_request_starts_at_services_on_one_connection(self) -> None:
        calls = []

        class Browser:
            async def navigate(self, url):
                calls.append(url)
                return url

            async def visible_text(self, pattern):
                return True

            async def visible_selector(self, selector):
                return selector in (LOGIN_BUTTON, LOGIN_DIALOG)

            async def click(self, selector):
                calls.append(selector)

        @asynccontextmanager
        async def open_browser(_):
            calls.append("connect")
            yield Browser()

        worker = self.create_worker()
        results = asyncio.Queue()
        worker.completed.connect(lambda message, ready: results.put_nowait((message, ready)))
        with patch("visure.browser_worker.connect_browser", open_browser):
            task = asyncio.create_task(worker._serve())
            try:
                first = await asyncio.wait_for(results.get(), 2)
                worker.request(BrowserAction.VERIFY_LOGIN)
                second = await asyncio.wait_for(results.get(), 2)
            finally:
                task.cancel()
                with suppress(asyncio.CancelledError):
                    await task

        self.assertIn("Sign in to Geoweb in Chrome", first[0])
        self.assertFalse(first[1])
        self.assertEqual(second, first)
        self.assertEqual(calls, [
            "connect", SERVICES_URL, HOME_URL, LOGIN_BUTTON, SERVICES_URL, HOME_URL, LOGIN_BUTTON,
        ])

    async def test_job_setup_waits_until_requested_after_successful_login(self) -> None:
        calls = []

        class Browser:
            async def navigate(self, url, *, wait_for_redirect=False):
                calls.append(url)
                if url == OPEN_SISTER_URL:
                    return SISTER_SERVICES_URL
                if url == VISURE_ENTRY_URL:
                    return SISTER_SERVICES_URL if calls.count(VISURE_ENTRY_URL) == 1 else VISURE_URL
                return url

            async def current_url(self):
                return {
                    "Conferma": PRIVACY_URL, VISURE_ENTRY_URL: VISURE_URL, "Applica": REQUEST_DATA_URL,
                    SALERNO_RETURN_URL: SALERNO_RETURN_URL, "Visura": VISURA_PREVIEW_URL,
                    "Sintetica": VISURA_PREVIEW_URL, "Inoltra": f"{VISURA_READY_URL}?idRichiesta=81",
                }.get(calls[-1], SERVICES_URL)

            async def visible_text(self, pattern, *, selector="body"):
                text = (
                    "Ufficio provinciale di: SALERNO Territorio" if selector == "h1"
                    else "Il documento richiesto è pronto" if calls[-1] == "Inoltra" else ""
                )
                return bool(pattern.search(text))

            async def has_selector(self, selector):
                return True

            async def click_control_if_visible(self, label):
                calls.append(label)
                return True

            async def select_labeled_option(self, label, option):
                calls.append((label, option))
                return True

            async def fill_labeled_input(self, label, value):
                calls.append((label, value))
                return True

            async def capture_page_html(self):
                return "<html><body>Visure prompt</body></html>"

            async def select_synthetic_pdf(self):
                calls.append("Sintetica")

            async def save_sister_pdf(self, request_id, destination):
                calls.append(("Salva", request_id, destination.name))

        @asynccontextmanager
        async def open_browser(_):
            yield Browser()

        worker = self.create_worker()
        results = asyncio.Queue()
        worker.completed.connect(lambda message, ready: results.put_nowait((message, ready)))
        batch = worker.batch
        with (
            patch("visure.browser_worker.connect_browser", open_browser),
            patch("visure.salerno_batch.read_classamento_pdf", return_value=object()),
            patch("visure.salerno_batch.write_classamento_workbook") as write,
        ):
            task = asyncio.create_task(worker._serve())
            try:
                ready = await asyncio.wait_for(results.get(), 2)
                self.assertEqual(calls, [
                    SERVICES_URL, OPEN_SISTER_URL, "Conferma",
                ])
                worker.request(BrowserAction.START_JOB, batch)
                with patch("visure.salerno_job.sleep"):
                    manual = await asyncio.wait_for(results.get(), 2)
                worker.request(BrowserAction.VERIFY_LOGIN)
                reverified = await asyncio.wait_for(results.get(), 2)
                self.assertTrue(reverified[1])
                worker.request(BrowserAction.START_JOB, batch)
                with patch("visure.salerno_job.sleep"):
                    prepared = await asyncio.wait_for(results.get(), 2)
                worker.request(BrowserAction.START_JOB)
                duplicate = await asyncio.wait_for(results.get(), 2)
            finally:
                task.cancel()
                with suppress(asyncio.CancelledError):
                    await task

        self.assertIn("then click Verify Log In", manual[0])
        self.assertFalse(manual[1])
        self.assertIn("Login verified", ready[0])
        self.assertTrue(ready[1])
        self.assertIn("Saved Classamento results (1)", prepared[0])
        write.assert_called_once()
        self.assertFalse(prepared[1])
        self.assertIn("Verify Log In before starting a job", duplicate[0])
        self.assertEqual(calls, [
            SERVICES_URL, OPEN_SISTER_URL, "Conferma", VISURE_ENTRY_URL,
            SERVICES_URL, OPEN_SISTER_URL, "Conferma", VISURE_ENTRY_URL,
            ("Ufficio provinciale di:", "SALERNO Territorio"), "Applica", SALERNO_RETURN_URL,
            ("Comune", "BUCCINO"), ("Foglio", "3"), ("Particella", "24"), "Visura",
            "Sintetica", "Inoltra", ("Salva", "81", "DOC_81.pdf"),
        ])

    async def test_browser_failure_leaves_the_tab_and_connection_untouched(self) -> None:
        for transport_error in (False, True):
            with self.subTest(transport_error=transport_error):
                actions = []

                class Browser:
                    async def navigate(self, url):
                        actions.append(("navigate", url))
                        self.trace.set_navigation_target(url)
                        self.trace.action_started("browser_navigate")
                        self.trace.action_outcome = "failed"
                        self.trace.reconnect_on_request = transport_error
                        raise PlaywrightConnectionError("The page failed to load")

                    async def capture_page_html(self):
                        actions.append("capture_html")
                        return "<html><body>The page failed to load</body></html>"

                @asynccontextmanager
                async def open_browser(_):
                    actions.append("connect")
                    try:
                        yield Browser()
                    finally:
                        actions.append("release_connection")

                worker = self.create_worker()
                results = asyncio.Queue()
                worker.completed.connect(lambda message, ready: results.put_nowait((message, ready)))
                with patch("visure.browser_worker.connect_browser", open_browser):
                    task = asyncio.create_task(worker._serve())
                    try:
                        status = await asyncio.wait_for(results.get(), 2)
                        self.assertEqual(status, ("The page failed to load", False))
                        await asyncio.sleep(0)
                        expected_actions = ["connect", ("navigate", SERVICES_URL)]
                        if not transport_error:
                            expected_actions.append("capture_html")
                        self.assertEqual(actions, expected_actions)
                        report = json.loads(
                            (worker.project_root / "logs" / "browser-failure.json").read_text(encoding="utf-8")
                        )
                        self.assertEqual(report["phase"], "geoweb_step_1")
                        self.assertEqual(report["last_action"], "browser_navigate")
                        self.assertEqual("html_file" in report, not transport_error)
                    finally:
                        task.cancel()
                        with suppress(asyncio.CancelledError):
                            await task
