import logging
from asyncio import sleep
from collections.abc import Collection
from dataclasses import dataclass
from functools import partial
from typing import Protocol

from .job_workflow import follow_job_route
from .sister import (
    SisterBrowser,
    SisterCheckError,
    SisterCheckpoint,
    SisterState,
    apply_provincial_office,
    identify_job_checkpoint,
    open_salerno_return_page,
    open_visure_service,
    verify_provincial_office,
)
from .sister_request import ready_request_id

logger = logging.getLogger(__name__)
SALERNO_PROVINCE = "SALERNO"


class SalernoBrowser(SisterBrowser, Protocol):
    async def fill_labeled_input(self, label: str, value: str) -> bool: ...


@dataclass(frozen=True)
class SalernoEntry:
    comune: str
    foglio: str
    particella: str


PLACEHOLDER_ENTRY = SalernoEntry(comune="BUCCINO", foglio="3", particella="24")


async def prepare_salerno_job(
    browser: SisterBrowser, saved_requests: Collection[str] = ()
) -> SisterState:
    """Reach the entry checkpoint, selecting the provincial office only when needed."""
    checkpoint = await identify_job_checkpoint(browser)
    if checkpoint is SisterCheckpoint.REQUEST_READY and saved_requests:
        if ready_request_id(await browser.current_url()) in saved_requests:
            await open_salerno_return_page(browser)
            return SisterState.READY
    return await follow_job_route(checkpoint, {
        SisterCheckpoint.PRIVACY: partial(_prepare_from_privacy, browser),
        SisterCheckpoint.SERVICE_SELECTION: partial(_prepare_from_service_selection, browser),
        SisterCheckpoint.SALERNO_RETURN: _reuse_return_page,
    })


async def _prepare_from_privacy(browser: SisterBrowser) -> SisterState:
    logger.info("step=4 phase=visure action=wait_after_privacy delay_seconds=2")
    await sleep(2)
    state = await open_visure_service(browser)
    if state is SisterState.READY:
        return await _prepare_from_service_selection(browser)
    return state


async def _prepare_from_service_selection(browser: SisterBrowser) -> SisterState:
    await apply_provincial_office(browser, SALERNO_PROVINCE)
    await open_salerno_return_page(browser)
    return SisterState.READY


async def _reuse_return_page() -> SisterState:
    return SisterState.READY


async def submit_salerno_entry(browser: SalernoBrowser, entry: SalernoEntry) -> None:
    checkpoint = await identify_job_checkpoint(browser)
    if checkpoint is not SisterCheckpoint.SALERNO_RETURN:
        raise SisterCheckError("Sister is not on the property links page.")
    await verify_provincial_office(browser, SALERNO_PROVINCE)

    logger.info("phase=salerno_entry action=select_comune")
    selected = await browser.select_labeled_option("Comune", entry.comune)
    logger.info("phase=salerno_entry check=comune_exact_match matched=%s", selected)
    if not selected:
        raise SisterCheckError(
            f"No exact Comune match for {entry.comune!r}. Check the spelling and dropdown in Chrome."
        )

    for label, value in (("Foglio", entry.foglio), ("Particella", entry.particella)):
        logger.info("phase=salerno_entry action=fill field=%s", label)
        filled = await browser.fill_labeled_input(label, value)
        logger.info("phase=salerno_entry check=field_filled field=%s matched=%s", label, filled)
        if not filled:
            raise SisterCheckError(f"Could not verify the {label} field in Sister.")

    logger.info("phase=salerno_entry action=click_visura")
    clicked = await browser.click_control_if_visible("Visura")
    logger.info("phase=salerno_entry check=visura_clicked matched=%s", clicked)
    if not clicked:
        raise SisterCheckError("Sister's Visura button was missing.")
