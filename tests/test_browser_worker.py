import asyncio
import unittest
from contextlib import asynccontextmanager, suppress
from pathlib import Path
from unittest.mock import patch

from visure.browser_worker import BrowserWorker
from visure.geoweb import HOME_URL, LOGIN_BUTTON, LOGIN_DIALOG, SERVICES_URL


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
