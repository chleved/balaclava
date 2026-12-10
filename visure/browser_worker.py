import asyncio
import logging
import os
from pathlib import Path

from PySide6.QtCore import QThread, Signal

from .geoweb import (
    AUTHENTICATED_SELECTOR,
    GeowebCheckError,
    LoginState,
    check_login,
    confirm_geoweb_session,
)
from .playwright_mcp import PlaywrightConnectionError, connect_browser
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

    async def _serve(self) -> None:
        self.pending = asyncio.Event()
        self.task = asyncio.current_task()
        self.loop = asyncio.get_running_loop()
        self.pending.set()
        try:
            while not self.isInterruptionRequested():
                await self.pending.wait()
                self.status.emit("Connecting to Chrome. Approve Playwright if prompted.")
                try:
                    async with connect_browser(self.project_root) as browser:
                        while True:
                            await self.pending.wait()
                            self.pending.clear()
                            self.status.emit("Checking the Geoweb session")
                            sister_state = None
                            try:
                                selector = os.environ.get(
                                    "VISURE_GEOWEB_AUTHENTICATED_SELECTOR", AUTHENTICATED_SELECTOR
                                )
                                state = await check_login(browser, selector)
                                if state is LoginState.SIGNED_IN:
                                    self.status.emit("Confirming the authenticated Geoweb page")
                                    state = await confirm_geoweb_session(browser, selector)
                                if state is LoginState.SIGNED_IN:
                                    self.status.emit("Opening the Sister Visure service")
                                    sister_state = await reach_visure(browser)
                                if sister_state is SisterState.READY:
                                    self.status.emit("Selecting the Salerno provincial office in Sister")
                                    await apply_provincial_office(browser)
                            except (GeowebCheckError, SisterCheckError) as error:
                                self.completed.emit(str(error))
                                continue
                            except PlaywrightConnectionError as error:
                                self.completed.emit(str(error))
                                break
                            if state is LoginState.MANUAL_LOGIN:
                                self.completed.emit("Sign in to Geoweb in Chrome, then click Verify Log In again")
                            elif sister_state is SisterState.MANUAL_ACTION:
                                self.completed.emit(_MANUAL_VISURE)
                            else:
                                self.completed.emit("Sister request page is ready")
                except Exception as error:
                    self.pending.clear()
                    logger.warning("phase=browser_session outcome=failed error_type=%s", type(error).__name__)
                    message = (
                        str(error) if isinstance(error, PlaywrightConnectionError)
                        else "Could not connect to Playwright in Chrome. Check the extension and retry."
                    )
                    self.completed.emit(message)
        except asyncio.CancelledError:
            logger.info("phase=browser_session outcome=closed")
        finally:
            self.loop = None
