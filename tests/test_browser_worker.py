import asyncio
import unittest
from contextlib import asynccontextmanager, suppress
from pathlib import Path
from unittest.mock import patch

from visure.browser_worker import BrowserWorker
from visure.geoweb import HOME_URL, LOGIN_BUTTON, LOGIN_DIALOG, SERVICES_URL
from visure.sister import OPEN_SISTER_URL, PRIVACY_URL, REQUEST_DATA_URL, SISTER_SERVICES_URL, VISURE_URL


class UsingTheSameChromeTest(unittest.IsolatedAsyncioTestCase):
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

        worker = BrowserWorker(Path("."))
        results = asyncio.Queue()
        worker.completed.connect(results.put_nowait)
        with patch("visure.browser_worker.connect_browser", open_browser):
            task = asyncio.create_task(worker._serve())
            try:
                first = await asyncio.wait_for(results.get(), 2)
                worker.request_check()
                second = await asyncio.wait_for(results.get(), 2)
            finally:
                task.cancel()
                with suppress(asyncio.CancelledError):
                    await task

        self.assertIn("Sign in to Geoweb in Chrome", first)
        self.assertEqual(second, first)
        self.assertEqual(calls, [
            "connect", SERVICES_URL, HOME_URL, LOGIN_BUTTON, SERVICES_URL, HOME_URL, LOGIN_BUTTON,
        ])

    async def test_signed_in_flow_rechecks_from_geoweb_after_a_sister_prompt(self) -> None:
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
                    "Conferma": PRIVACY_URL, VISURE_URL: VISURE_URL, "Applica": REQUEST_DATA_URL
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

        @asynccontextmanager
        async def open_browser(_):
            yield Browser()

        worker = BrowserWorker(Path("."))
        results = asyncio.Queue()
        worker.completed.connect(results.put_nowait)
        with patch("visure.browser_worker.connect_browser", open_browser):
            task = asyncio.create_task(worker._serve())
            try:
                manual = await asyncio.wait_for(results.get(), 2)
                worker.request_check()
                ready = await asyncio.wait_for(results.get(), 2)
            finally:
                task.cancel()
                with suppress(asyncio.CancelledError):
                    await task

        self.assertIn("then click Verify Log In", manual)
        self.assertIn("Sister request page is ready", ready)
        self.assertEqual(calls, [
            SERVICES_URL, OPEN_SISTER_URL, "Conferma", VISURE_URL,
            SERVICES_URL, OPEN_SISTER_URL, "Conferma", VISURE_URL,
            ("Ufficio provinciale di:", "SALERNO"), "Applica",
        ])
