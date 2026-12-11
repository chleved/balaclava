import asyncio
import logging
import os
from enum import Enum
from pathlib import Path

from PySide6.QtCore import QThread, Signal

from .browser_diagnostics import BrowserTrace, capture_browser_failure, save_browser_failure
from .geoweb import (
    AUTHENTICATED_SELECTOR,
    GeowebCheckError,
    LoginState,
    check_login,
    confirm_geoweb_session,
)
from .job_workflow import JobRouteError
from .playwright_mcp import PlaywrightBrowser, PlaywrightConnectionError, connect_browser
from .salerno_job import PLACEHOLDER_ENTRY, prepare_salerno_job, submit_salerno_entry
from .sister import SisterCheckError, SisterState, open_sister_session

logger = logging.getLogger(__name__)

_MANUAL_VISURE = "Resolve the prompt or sign in again in Chrome, then click Verify Log In"


class BrowserAction(Enum):
    VERIFY_LOGIN = "verify_login"
    START_JOB = "start_job"


class BrowserWorker(QThread):
    status = Signal(str)
    completed = Signal(str, bool)

    def __init__(self, project_root: Path) -> None:
        super().__init__()
        self.project_root = project_root
        self.loop: asyncio.AbstractEventLoop | None = None
        self.pending: asyncio.Event | None = None
        self.task: asyncio.Task | None = None
        self.action = BrowserAction.VERIFY_LOGIN
        self._sister_expiry_recovery_used = False

    def request(self, action: BrowserAction) -> None:
        loop, pending = self.loop, self.pending
        if loop is not None and pending is not None:
            loop.call_soon_threadsafe(self._set_pending_action, action, pending)

    def _set_pending_action(self, action: BrowserAction, pending: asyncio.Event) -> None:
        self.action = action
        pending.set()

    def stop(self) -> None:
        self.requestInterruption()
        loop, task = self.loop, self.task
        if loop is not None and task is not None:
            loop.call_soon_threadsafe(task.cancel)
        self.wait()

    def run(self) -> None:
        asyncio.run(self._serve())

    async def _verify_login(self, browser: PlaywrightBrowser, trace: BrowserTrace) -> tuple[str, bool]:
        trace.phase = "geoweb_step_1"
        self.status.emit("Checking the Geoweb session")
        selector = os.environ.get("VISURE_GEOWEB_AUTHENTICATED_SELECTOR", AUTHENTICATED_SELECTOR)
        state = await check_login(browser, selector)
        if state is LoginState.SIGNED_IN:
            trace.phase = "geoweb_step_2"
            self.status.emit("Confirming the authenticated Geoweb page")
            state = await confirm_geoweb_session(browser, selector)
        if state is LoginState.MANUAL_LOGIN:
            return "Sign in to Geoweb in Chrome, then click Verify Log In again", False

        trace.phase = "sister_step_3"
        self.status.emit("Opening Sister and checking Conferma")
        await open_sister_session(browser)
        return "Login verified. Start Scraping when ready.", True

    async def _perform_action(
        self, browser: PlaywrightBrowser, trace: BrowserTrace, job_ready: bool
    ) -> tuple[str, bool]:
        if self.action is BrowserAction.VERIFY_LOGIN:
            return await self._verify_login(browser, trace)
        if not job_ready:
            return "Verify Log In before starting a job.", False

        trace.phase = "salerno_job_setup"
        self.status.emit("Preparing the Salerno job in Sister")
        state = await prepare_salerno_job(browser)
        if state is SisterState.MANUAL_ACTION:
            trace.phase = "sister_step_4_1"
            if not trace.sister_session_expired():
                await capture_browser_failure(self.project_root, trace, "ManualSisterAction", browser)
            return _MANUAL_VISURE, False

        trace.phase = "salerno_entry"
        self.status.emit("Filling the Sister entry and clicking Visura")
        await submit_salerno_entry(browser, PLACEHOLDER_ENTRY)
        return "Visura submitted. Review the current page in Chrome.", False

    async def _run_action(
        self, browser: PlaywrightBrowser, trace: BrowserTrace, job_ready: bool
    ) -> tuple[str, bool]:
        try:
            result = await self._perform_action(browser, trace, job_ready)
        except (SisterCheckError, JobRouteError):
            if not trace.sister_session_expired():
                raise
        else:
            if not trace.sister_session_expired():
                if self.action is BrowserAction.VERIFY_LOGIN and result[1]:
                    self._sister_expiry_recovery_used = False
                return result

        await capture_browser_failure(self.project_root, trace, "SisterSessionExpired", browser)
        if self._sister_expiry_recovery_used:
            logger.warning("phase=%s check=sister_session_expired outcome=recovery_limit_reached", trace.phase)
            return "Sister session expired again. Check Chrome, then click Verify Log In to continue.", False

        self._sister_expiry_recovery_used = True
        await browser.current_url()
        if not trace.sister_session_expired():
            return "The Sister page changed. Check Chrome, then click Verify Log In to continue.", False
        logger.info("phase=%s check=sister_session_expired action=click_esci", trace.phase)
        clicked = await browser.click_control_if_visible("Esci")
        logger.info("phase=%s check=sister_esci matched=%s", trace.phase, clicked)
        if not clicked:
            return "Sister session expired and Esci is unavailable. Check Chrome, then click Verify Log In.", False

        logger.info("phase=%s check=sister_session_expired action=verify_login_again", trace.phase)
        self.status.emit("Sister session expired. Running Verify Log In again")
        return await self._verify_login(browser, trace)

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
                        job_ready = False
                        while True:
                            await self.pending.wait()
                            if trace.reconnect_on_request:
                                # Discard the failed transport only on an explicit new request.
                                break
                            self.pending.clear()
                            trace = BrowserTrace()
                            browser.trace = trace
                            try:
                                message, job_ready = await self._run_action(browser, trace, job_ready)
                            except Exception as error:
                                job_ready = False
                                reason = type(error).__name__
                                logger.warning("phase=%s outcome=failed error_type=%s", trace.phase, reason)
                                await capture_browser_failure(self.project_root, trace, reason, browser)
                                message = (
                                    str(error)
                                    if isinstance(error, (
                                        GeowebCheckError, JobRouteError, SisterCheckError, PlaywrightConnectionError
                                    ))
                                    else "Browser check stopped. Inspect the current Chrome page."
                                )
                            self.completed.emit(message, job_ready)
                except Exception as error:
                    self.pending.clear()
                    logger.warning("phase=browser_session outcome=failed error_type=%s", type(error).__name__)
                    save_browser_failure(self.project_root, trace, type(error).__name__)
                    message = (
                        str(error) if isinstance(error, PlaywrightConnectionError)
                        else "Could not connect to Playwright in Chrome. Check the extension and retry."
                    )
                    self.completed.emit(message, False)
        except asyncio.CancelledError:
            logger.info("phase=browser_session outcome=closed")
        finally:
            self.loop = None
