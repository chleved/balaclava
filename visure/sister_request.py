import asyncio
import logging
import re
from pathlib import Path
from typing import Protocol
from urllib.parse import parse_qs, urlsplit

from .classamento_workbook import Parcel
from .sister import (
    VISURA_PREVIEW_URL,
    VISURA_READY_URL,
    VISURA_SUBMIT_URL,
    SisterBrowser,
    SisterCheckError,
    _log_destination,
    _matches_page,
)

logger = logging.getLogger(__name__)
_SECURITY_CODE = re.compile(r"\bcodice\s+di\s+sicurezza\b", re.IGNORECASE)
_DOCUMENT_READY = re.compile(r"\bdocumento\s+(?:\w+\s+)*richiesto\s+(?:è|e[’']?)\s+pronto\b", re.IGNORECASE)


class SisterRequestBrowser(SisterBrowser, Protocol):
    async def select_synthetic_pdf(self) -> None: ...

    async def save_sister_pdf(self, request_id: str, destination: Path) -> None: ...


class InoltraUnavailable(SisterCheckError):
    """The request was not sent because the submission control was missing."""


def _preview_matches_parcel(_parcel: Parcel) -> bool:
    # TODO: Compare the visible Comune, Foglio and Particella once the preview text is verified.
    return True


def ready_request_id(url: str) -> str | None:
    if not _matches_page(url, VISURA_READY_URL):
        return None
    ids = parse_qs(urlsplit(url).query, keep_blank_values=True).get("idRichiesta", [])
    return ids[0] if len(ids) == 1 and re.fullmatch(r"[0-9]+", ids[0]) else None


async def prepare_visura_preview(browser: SisterRequestBrowser, parcel: Parcel) -> None:
    destination = await browser.current_url()
    matched = _matches_page(destination, VISURA_PREVIEW_URL)
    logger.info(
        "step=8 phase=visura_preview check=landing matched=%s destination=%s",
        matched, _log_destination(destination),
    )
    if not matched:
        raise SisterCheckError("Visura did not open the expected Sister preview page.")

    matched = _preview_matches_parcel(parcel)
    logger.info("step=8 phase=visura_preview check=parcel_identity placeholder=true matched=%s", matched)
    if not matched:
        raise SisterCheckError("Sister's preview does not match the selected parcel.")

    logger.info("step=8 phase=visura_preview action=select_sintetica")
    await browser.select_synthetic_pdf()
    security_code = await browser.visible_text(_SECURITY_CODE)
    logger.info("step=8 phase=visura_preview check=security_code matched=%s", security_code)
    if security_code:
        raise SisterCheckError("Sister requires a security code. Check the preview in Chrome before continuing.")


async def submit_visura_request(browser: SisterRequestBrowser) -> str:
    logger.info("step=8 phase=visura_preview action=click_inoltra")
    if not await browser.click_control_if_visible("Inoltra"):
        raise InoltraUnavailable("Sister's Inoltra button was missing.")

    destination = await browser.current_url()
    # Sister may show the submission endpoint while preparing the document.
    for _ in range(20):
        if not any(_matches_page(destination, url) for url in (VISURA_PREVIEW_URL, VISURA_SUBMIT_URL)):
            break
        await asyncio.sleep(0.5)
        destination = await browser.current_url()
    request_id = ready_request_id(destination)
    logger.info(
        "step=9 phase=visura_pdf check=request_page matched=%s destination=%s",
        request_id is not None, _log_destination(destination),
    )
    if request_id is None:
        raise SisterCheckError("Sister did not confirm the submitted request. Check Richieste before retrying.")
    return request_id


async def download_visura_pdf(browser: SisterRequestBrowser, request_id: str, destination: Path) -> None:
    same_request = ready_request_id(await browser.current_url()) == request_id
    ready = same_request and await browser.visible_text(_DOCUMENT_READY)
    logger.info("step=9 phase=visura_pdf check=document_ready requested_page=%s matched=%s", same_request, ready)
    if not ready:
        raise SisterCheckError("Sister has not shown the expected PDF as ready. Check the request in Chrome.")
    logger.info("step=9 phase=visura_pdf action=save_pdf")
    await browser.save_sister_pdf(request_id, destination)
