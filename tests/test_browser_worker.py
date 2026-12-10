import asyncio
import json
import unittest
from contextlib import asynccontextmanager, suppress
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from visure.browser_worker import BrowserAction, BrowserWorker
from visure.geoweb import HOME_URL, LOGIN_BUTTON, LOGIN_DIALOG, SERVICES_URL
from visure.playwright_mcp import PlaywrightConnectionError
from visure.sister import (
    OPEN_SISTER_URL, PRIVACY_URL, REQUEST_DATA_URL, SALERNO_RETURN_URL, SISTER_SERVICES_URL, VISURE_URL,
)


class UsingTheSameChromeTest(unittest.IsolatedAsyncioTestCase):
    def create_worker(self) -> BrowserWorker:
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        return BrowserWorker(Path(folder.name))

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
            async def navigate(self, url):
                calls.append(url)
                if url == OPEN_SISTER_URL:
                    return SISTER_SERVICES_URL
                if url == VISURE_URL and calls.count(VISURE_URL) == 1:
                    return SISTER_SERVICES_URL
                return url

            async def current_url(self):
                return {
                    "Conferma": PRIVACY_URL, VISURE_URL: VISURE_URL, "Applica": REQUEST_DATA_URL,
                    SALERNO_RETURN_URL: SALERNO_RETURN_URL,
                }.get(calls[-1], SERVICES_URL)

            async def visible_text(self, pattern):
                return False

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

        @asynccontextmanager
        async def open_browser(_):
            yield Browser()

        worker = self.create_worker()
        results = asyncio.Queue()
        worker.completed.connect(lambda message, ready: results.put_nowait((message, ready)))
        with patch("visure.browser_worker.connect_browser", open_browser):
            task = asyncio.create_task(worker._serve())
            try:
                ready = await asyncio.wait_for(results.get(), 2)
                self.assertEqual(calls, [
                    SERVICES_URL, OPEN_SISTER_URL, "Conferma",
                ])
                worker.request(BrowserAction.START_JOB)
                manual = await asyncio.wait_for(results.get(), 2)
                worker.request(BrowserAction.VERIFY_LOGIN)
                reverified = await asyncio.wait_for(results.get(), 2)
                self.assertTrue(reverified[1])
                worker.request(BrowserAction.START_JOB)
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
        self.assertIn("Visura submitted", prepared[0])
        self.assertFalse(prepared[1])
        self.assertIn("Verify Log In before starting a job", duplicate[0])
        self.assertEqual(calls, [
            SERVICES_URL, OPEN_SISTER_URL, "Conferma", VISURE_URL,
            SERVICES_URL, OPEN_SISTER_URL, "Conferma", VISURE_URL,
            ("Ufficio provinciale di:", "SALERNO"), "Applica", SALERNO_RETURN_URL,
            ("Comune", "BUCCINO"), ("Foglio", "3"), ("Particella", "24"), "Visura",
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
                        self.assertEqual(actions, ["connect", ("navigate", SERVICES_URL)])
                        report = json.loads(
                            (worker.project_root / "logs" / "browser-failure.json").read_text(encoding="utf-8")
                        )
                        self.assertEqual(report["phase"], "geoweb_step_1")
                        self.assertEqual(report["last_action"], "browser_navigate")
                    finally:
                        task.cancel()
                        with suppress(asyncio.CancelledError):
                            await task
