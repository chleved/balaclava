import logging
from enum import Enum
from typing import Protocol
from urllib.parse import parse_qs, urlsplit

logger = logging.getLogger(__name__)

OPEN_SISTER_URL = "https://www.geoweb.it/PortaleGeoweb/Private/apriServizio.aspx?idServizio=1"
SISTER_SERVICES_URL = "https://sister3.agenziaentrate.gov.it/Servizi/"
PRIVACY_URL = "https://sister3.agenziaentrate.gov.it/Servizi/InformativaPrivacy.do"
VISURE_URL = "https://sister3.agenziaentrate.gov.it/Visure/SceltaServizio.do?tipo=/T/TM/VCVC_"
REQUEST_DATA_URL = "https://sister3.agenziaentrate.gov.it/Visure/DataRichiesta.do"
PROVINCE_LABEL = "Ufficio provinciale di:"
PROVINCE = "SALERNO"
_KNOWN_ROUTES = {
    urlsplit(url).path.casefold().rstrip("/")
    for url in (OPEN_SISTER_URL, SISTER_SERVICES_URL, PRIVACY_URL, VISURE_URL, REQUEST_DATA_URL)
}


class SisterBrowser(Protocol):
    async def navigate(self, url: str) -> str: ...

    async def current_url(self) -> str: ...

    async def click_control_if_visible(self, label: str) -> bool: ...

    async def select_labeled_option(self, label: str, option: str) -> bool: ...


class SisterState(Enum):
    READY = "ready"
    MANUAL_ACTION = "manual_action"


class SisterCheckError(RuntimeError):
    """The Sister handoff reached an unexpected page."""


def _matches_page(actual: str, expected: str) -> bool:
    page, target = urlsplit(actual), urlsplit(expected)
    if (
        page.scheme != target.scheme
        or page.hostname != target.hostname
        or page.path.casefold().rstrip("/") != target.path.casefold().rstrip("/")
    ):
        return False
    expected_query = parse_qs(target.query)
    actual_query = parse_qs(page.query)
    return all(actual_query.get(key) == value for key, value in expected_query.items())


def _log_destination(url: str) -> str:
    page = urlsplit(url)
    if page.hostname in {"www.geoweb.it", "sister3.agenziaentrate.gov.it"}:
        if page.path.casefold().rstrip("/") in _KNOWN_ROUTES:
            return f"{page.hostname}{page.path}"
    return page.hostname or "<unknown>"


async def _open_sister(browser: SisterBrowser) -> str:
    logger.info("step=3 phase=open_sister action=navigate target=%s", _log_destination(OPEN_SISTER_URL))
    destination = await browser.navigate(OPEN_SISTER_URL)
    at_services = _matches_page(destination, SISTER_SERVICES_URL)
    expected = at_services or _matches_page(destination, PRIVACY_URL) or _matches_page(destination, VISURE_URL)
    logger.info(
        "step=3 phase=open_sister check=sister_destination matched=%s destination=%s",
        expected, _log_destination(destination),
    )
    if not expected:
        raise SisterCheckError("Geoweb did not open the expected Sister page.")
    if not at_services:
        return destination

    logger.info("step=3.1 phase=optional_conferma action=check_control")
    clicked = await browser.click_control_if_visible("Conferma")
    logger.info("step=3.1 phase=optional_conferma outcome=%s", "clicked" if clicked else "skipped")
    if not clicked:
        return destination

    destination = await browser.current_url()
    at_privacy = _matches_page(destination, PRIVACY_URL)
    logger.info(
        "step=3.1 phase=optional_conferma check=privacy_destination matched=%s destination=%s",
        at_privacy, _log_destination(destination),
    )
    if not at_privacy:
        raise SisterCheckError("Conferma opened an unexpected page in Sister.")
    return destination


async def reach_visure(browser: SisterBrowser) -> SisterState:
    destination = await _open_sister(browser)
    if not _matches_page(destination, VISURE_URL):
        logger.info("step=4 phase=visure action=navigate target=%s", _log_destination(VISURE_URL))
        try:
            destination = await browser.navigate(VISURE_URL)
        except ConnectionError as error:
            logger.warning(
                "step=4.1 phase=visure_access outcome=manual_action_required error_type=%s",
                type(error).__name__,
            )
            return SisterState.MANUAL_ACTION

    ready = _matches_page(destination, VISURE_URL)
    logger.info(
        "step=4 phase=visure check=destination matched=%s destination=%s",
        ready, _log_destination(destination),
    )
    if ready:
        return SisterState.READY

    logger.warning("step=4.1 phase=visure_access outcome=manual_action_required")
    return SisterState.MANUAL_ACTION


async def apply_provincial_office(browser: SisterBrowser) -> None:
    phase = "provincial_office"
    destination = await browser.current_url()
    at_visure = _matches_page(destination, VISURE_URL)
    logger.info(
        "step=5 phase=%s check=visure_destination matched=%s destination=%s",
        phase, at_visure, _log_destination(destination),
    )
    if not at_visure:
        raise SisterCheckError("Sister is not on the Visure service selection page.")

    logger.info("step=5 phase=%s action=select_office office=%s", phase, PROVINCE)
    selected = await browser.select_labeled_option(PROVINCE_LABEL, PROVINCE)
    logger.info("step=5 phase=%s check=office_selected matched=%s", phase, selected)
    if not selected:
        raise SisterCheckError("Could not verify SALERNO in the provincial office dropdown.")

    logger.info("step=5 phase=%s action=click_applica", phase)
    clicked = await browser.click_control_if_visible("Applica")
    logger.info("step=5 phase=%s check=applica_clicked matched=%s", phase, clicked)
    if not clicked:
        raise SisterCheckError("Sister's Applica button was missing.")

    destination = await browser.current_url()
    at_request = _matches_page(destination, REQUEST_DATA_URL)
    logger.info(
        "step=5 phase=%s check=request_data_destination matched=%s destination=%s outcome=%s",
        phase, at_request, _log_destination(destination), "ready" if at_request else "failed",
    )
    if not at_request:
        raise SisterCheckError("Applica did not open the expected Sister request page.")
