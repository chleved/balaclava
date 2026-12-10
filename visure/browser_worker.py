import asyncio
import logging
import os
from pathlib import Path

from PySide6.QtCore import QThread, Signal

from .browser_diagnostics import BrowserTrace, save_browser_failure
from .geoweb import (
    AUTHENTICATED_SELECTOR,
    GeowebCheckError,
    LoginState,
    check_login,
    confirm_geoweb_session,
)
from .playwright_mcp import PlaywrightBrowser, PlaywrightConnectionError, connect_browser
from .sister import SisterCheckError, SisterState, apply_provincial_office, reach_visure

logger = logging.getLogger(__name__)

_MANUAL_VISURE = "Resolve the prompt or sign in again in Chrome, then click Verify Log In"


class BrowserWorker(QThread):
    status = Signal(str)
    completed = Signal(str)

    def __init__(self, project_root: Path) -> None:
        super().__init__()
        self.project_root = project_root
        self.loop: asyncio.AbstractEventLoop | None = None
        self.pending: asyncio.Event | None = None
        self.task: asyncio.Task | None = None

    def request_check(self) -> None:
        loop, pending = self.loop, self.pending
        if loop is not None and pending is not None:
            loop.call_soon_threadsafe(pending.set)

    def stop(self) -> None:
        self.requestInterruption()
        loop, task = self.loop, self.task
        if loop is not None and task is not None:
            loop.call_soon_threadsafe(task.cancel)
        self.wait()

    def run(self) -> None:
        asyncio.run(self._serve())

    async def _verify_login(self, browser: PlaywrightBrowser, trace: BrowserTrace) -> str:
        trace.phase = "geoweb_step_1"
        self.status.emit("Checking the Geoweb session")
        selector = os.environ.get("VISURE_GEOWEB_AUTHENTICATED_SELECTOR", AUTHENTICATED_SELECTOR)
        state = await check_login(browser, selector)
        if state is LoginState.SIGNED_IN:
            trace.phase = "geoweb_step_2"
            self.status.emit("Confirming the authenticated Geoweb page")
            state = await confirm_geoweb_session(browser, selector)
        if state is LoginState.MANUAL_LOGIN:
            return "Sign in to Geoweb in Chrome, then click Verify Log In again"

        trace.phase = "sister_steps_3_to_4"
        self.status.emit("Opening the Sister Visure service")
        sister_state = await reach_visure(browser)
        if sister_state is SisterState.MANUAL_ACTION:
            trace.phase = "sister_step_4_1"
            save_browser_failure(self.project_root, trace, "ManualSisterAction")
            return _MANUAL_VISURE

        trace.phase = "sister_step_5"
        self.status.emit("Selecting the Salerno provincial office in Sister")
        await apply_provincial_office(browser)
        return "Sister request page is ready"

    async def _serve(self) -> None:
        self.pending = asyncio.Event()
        self.task = asyncio.current_task()
        self.loop = asyncio.get_running_loop()
        self.pending.set()
        try:
            while not self.isInterruptionRequested():
                await self.pending.wait()
                trace = BrowserTrace()
                self.status.emit("Connecting to Chrome. Approve Playwright if prompted.")
                try:
                    async with connect_browser(self.project_root) as browser:
                        while True:
                            await self.pending.wait()
                            if trace.reconnect_on_request:
                                # Discard the failed transport only on an explicit new request.
                                break
                            self.pending.clear()
                            trace = BrowserTrace()
                            browser.trace = trace
                            try:
                                message = await self._verify_login(browser, trace)
                            except Exception as error:
                                reason = type(error).__name__
                                logger.warning("phase=%s outcome=failed error_type=%s", trace.phase, reason)
                                save_browser_failure(self.project_root, trace, reason)
                                message = (
                                    str(error)
                                    if isinstance(error, (GeowebCheckError, SisterCheckError, PlaywrightConnectionError))
                                    else "Browser check stopped. Inspect the current Chrome page."
                                )
                            self.completed.emit(message)
                except Exception as error:
                    self.pending.clear()
                    logger.warning("phase=browser_session outcome=failed error_type=%s", type(error).__name__)
                    save_browser_failure(self.project_root, trace, type(error).__name__)
                    message = (
                        str(error) if isinstance(error, PlaywrightConnectionError)
                        else "Could not connect to Playwright in Chrome. Check the extension and retry."
                    )
                    self.completed.emit(message)
        except asyncio.CancelledError:
            logger.info("phase=browser_session outcome=closed")
        finally:
            self.loop = None
