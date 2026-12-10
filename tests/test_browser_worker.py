import asyncio
import unittest
from contextlib import asynccontextmanager, suppress
from pathlib import Path
from unittest.mock import patch

from visure.browser_worker import BrowserWorker
from visure.geoweb import HOME_URL, LOGIN_BUTTON, LOGIN_DIALOG, OPEN_SISTER_URL, SERVICES_URL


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

    async def test_signed_in_flow_stops_at_sister_confirmation(self) -> None:
        calls = []

        class Browser:
            async def navigate(self, url):
                calls.append(url)
                if url == OPEN_SISTER_URL:
                    return "https://sister3.agenziaentrate.gov.it/Servizi/"
                return url

            async def current_url(self):
                return SERVICES_URL

            async def visible_text(self, pattern):
                return False

            async def has_selector(self, selector):
                return True

            async def visible_control(self, label):
                calls.append(label)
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
                status = await asyncio.wait_for(results.get(), 2)
            finally:
                task.cancel()
                with suppress(asyncio.CancelledError):
                    await task

        self.assertIn("Conferma is visible", status)
        self.assertEqual(calls, [SERVICES_URL, OPEN_SISTER_URL, "Conferma"])
