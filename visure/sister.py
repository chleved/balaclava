import logging
import re
from enum import Enum, StrEnum
from typing import Protocol
from urllib.parse import parse_qs, urlsplit

logger = logging.getLogger(__name__)

OPEN_SISTER_URL = "https://www.geoweb.it/PortaleGeoweb/Private/apriServizio.aspx?idServizio=1"
SISTER_SERVICES_URL = "https://sister3.agenziaentrate.gov.it/Servizi/"
ACTIVE_SESSION_URL = "https://sister3.agenziaentrate.gov.it/Servizi/segnalazione_winid.jsp"
ACTIVE_SESSION_LINK_URL = "https://sister3.agenziaentrate.gov.it/Servizi/AccessoNewWindow"
_ACTIVE_SESSION_TEXT = re.compile(r"\bsessione?\s+gi[aà]\s+attiva\b", re.IGNORECASE)
PRIVACY_URL = "https://sister3.agenziaentrate.gov.it/Servizi/InformativaPrivacy.do"
VISURE_ENTRY_URL = "https://sister3.agenziaentrate.gov.it/Visure/Informativa.do?tipo=/T/TM/VCVC_"
VISURE_URL = "https://sister3.agenziaentrate.gov.it/Visure/SceltaServizio.do?tipo=/T/TM/VCVC_"
REQUEST_DATA_URL = "https://sister3.agenziaentrate.gov.it/Visure/DataRichiesta.do"
SALERNO_RETURN_URL = "https://sister3.agenziaentrate.gov.it/Visure/SceltaLink.do?lista=IMM&codUfficio=FE"
VISURA_PREVIEW_URL = "https://sister3.agenziaentrate.gov.it/Visure/vimm/RicercaIMM.do"
VISURA_SUBMIT_URL = "https://sister3.agenziaentrate.gov.it/Visure/vpart/InoltraRichiestaVis.do"
VISURA_READY_URL = "https://sister3.agenziaentrate.gov.it/Visure/CheckRichiesta"
PROVINCE_LABEL = "Ufficio provinciale di:"
PROVINCE_SELECTOR = 'select[name="listacom"]'
_KNOWN_ROUTES = {
    urlsplit(url).path.casefold().rstrip("/")
    for url in (
        OPEN_SISTER_URL, SISTER_SERVICES_URL, PRIVACY_URL, VISURE_URL, REQUEST_DATA_URL, SALERNO_RETURN_URL,
        ACTIVE_SESSION_URL, ACTIVE_SESSION_LINK_URL, VISURE_ENTRY_URL,
        VISURA_PREVIEW_URL, VISURA_SUBMIT_URL, VISURA_READY_URL,
    )
}


class SisterBrowser(Protocol):
    async def navigate(self, url: str, *, wait_for_redirect: bool = False) -> str: ...

    async def current_url(self) -> str: ...

    async def click_control_if_visible(self, label: str) -> bool: ...

    async def visible_text(self, pattern: re.Pattern[str], *, selector: str = "body") -> bool: ...

    async def visible_selector(self, selector: str) -> bool: ...

    async def click_link_if_visible(self, label: str, url: str) -> bool: ...

    async def select_labeled_option(self, label: str, option: str) -> bool: ...


class SisterState(Enum):
    READY = "ready"
    MANUAL_ACTION = "manual_action"


class SisterCheckpoint(StrEnum):
    PRIVACY = "sister_privacy"
    SERVICE_SELECTION = "sister_service_selection"
    SALERNO_RETURN = "sister_salerno_return"
    REQUEST_READY = "sister_request_ready"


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


def _is_visure_selection(url: str) -> bool:
    return _matches_page(url, VISURE_ENTRY_URL) or _matches_page(url, VISURE_URL)


async def recover_active_session(browser: SisterBrowser, destination: str) -> str:
    if not _matches_page(destination, ACTIVE_SESSION_URL):
        return destination

    warning_visible = await browser.visible_text(_ACTIVE_SESSION_TEXT)
    logger.info("step=3 phase=sister_active_session check=warning_visible matched=%s", warning_visible)
    if not warning_visible:
        raise SisterCheckError("Could not verify Sister's active-session warning.")

    logger.info("step=3 phase=sister_active_session action=click_accedi")
    clicked = await browser.click_link_if_visible("Accedi", ACTIVE_SESSION_LINK_URL)
    logger.info("step=3 phase=sister_active_session check=accedi_clicked matched=%s", clicked)
    if not clicked:
        raise SisterCheckError("Could not find Sister's active-session Accedi link.")

    destination = await browser.current_url()
    logger.info("step=3 phase=sister_active_session check=landing destination=%s", _log_destination(destination))
    if _matches_page(destination, ACTIVE_SESSION_URL):
        raise SisterCheckError("Sister still shows the active-session warning after clicking Accedi.")
    return destination


async def open_sister_session(browser: SisterBrowser) -> None:
    logger.info("step=3 phase=open_sister action=navigate target=%s", _log_destination(OPEN_SISTER_URL))
    destination = await browser.navigate(OPEN_SISTER_URL, wait_for_redirect=True)
    destination = await recover_active_session(browser, destination)
    at_services = _matches_page(destination, SISTER_SERVICES_URL)
    expected = at_services or _matches_page(destination, PRIVACY_URL) or _is_visure_selection(destination)
    logger.info(
        "step=3 phase=open_sister check=sister_destination matched=%s destination=%s",
        expected, _log_destination(destination),
    )
    if not expected:
        raise SisterCheckError("Geoweb did not open the expected Sister page.")
    if not at_services:
        return

    logger.info("step=3.1 phase=optional_conferma action=check_control")
    clicked = await browser.click_control_if_visible("Conferma")
    logger.info("step=3.1 phase=optional_conferma outcome=%s", "clicked" if clicked else "skipped")
    if clicked:
        destination = await browser.current_url()
    else:
        logger.info("step=3.1 phase=optional_conferma action=navigate_privacy")
        destination = await browser.navigate(PRIVACY_URL)
    at_privacy = _matches_page(destination, PRIVACY_URL)
    past_privacy = _is_visure_selection(destination)
    logger.info(
        "step=3.1 phase=optional_conferma check=privacy_destination matched=%s destination=%s",
        at_privacy or past_privacy, _log_destination(destination),
    )
    if not (at_privacy or past_privacy):
        raise SisterCheckError("Sister did not open the expected page after Conferma.")


async def identify_job_checkpoint(browser: SisterBrowser) -> SisterCheckpoint | None:
    destination = await browser.current_url()
    checkpoint = None
    if _matches_page(destination, PRIVACY_URL):
        checkpoint = SisterCheckpoint.PRIVACY
    elif _is_visure_selection(destination):
        checkpoint = SisterCheckpoint.SERVICE_SELECTION
    elif _matches_page(destination, SALERNO_RETURN_URL):
        checkpoint = SisterCheckpoint.SALERNO_RETURN
    elif _matches_page(destination, VISURA_READY_URL):
        checkpoint = SisterCheckpoint.REQUEST_READY
    logger.info(
        "phase=job_route check=sister_checkpoint destination=%s checkpoint=%s",
        _log_destination(destination), checkpoint,
    )
    return checkpoint


async def open_visure_service(browser: SisterBrowser) -> SisterState:
    logger.info("step=4 phase=visure action=navigate target=%s", _log_destination(VISURE_ENTRY_URL))
    try:
        destination = await browser.navigate(VISURE_ENTRY_URL)
    except ConnectionError as error:
        logger.warning(
            "step=4.1 phase=visure_access outcome=manual_action_required error_type=%s",
            type(error).__name__,
        )
        return SisterState.MANUAL_ACTION

    ready = _is_visure_selection(destination)
    logger.info(
        "step=4 phase=visure check=destination matched=%s destination=%s",
        ready, _log_destination(destination),
    )
    if ready:
        return SisterState.READY

    logger.warning("step=4.1 phase=visure_access outcome=manual_action_required")
    return SisterState.MANUAL_ACTION


async def confirm_visure_reading(browser: SisterBrowser, destination: str) -> str:
    if not _matches_page(destination, VISURE_ENTRY_URL):
        return destination

    logger.info("step=4.1 phase=visure_access action=check_conferma_lettura")
    clicked = await browser.click_link_if_visible("Conferma Lettura", VISURE_URL)
    if clicked:
        destination = await browser.current_url()
    dropdown_visible = _is_visure_selection(destination) and await browser.visible_selector(PROVINCE_SELECTOR)
    logger.info(
        "step=4.1 phase=visure_access check=provincial_dropdown clicked=%s matched=%s destination=%s",
        clicked, dropdown_visible, _log_destination(destination),
    )
    if not dropdown_visible:
        raise SisterCheckError("Sister did not show the provincial dropdown. Check the Visure prompt in Chrome.")
    return destination


async def apply_provincial_office(browser: SisterBrowser, province: str) -> None:
    phase = "provincial_office"
    destination = await browser.current_url()
    destination = await confirm_visure_reading(browser, destination)
    at_visure = _is_visure_selection(destination)
    logger.info(
        "step=5 phase=%s check=visure_destination matched=%s destination=%s",
        phase, at_visure, _log_destination(destination),
    )
    if not at_visure:
        raise SisterCheckError("Sister is not on the Visure service selection page.")

    option = f"{province} Territorio"
    logger.info("step=5 phase=%s action=select_office option=%s", phase, option)
    selected = await browser.select_labeled_option(PROVINCE_LABEL, option)
    if not selected:
        logger.info("step=5 phase=%s action=select_office option=%s", phase, province)
        selected = await browser.select_labeled_option(PROVINCE_LABEL, province)
    logger.info("step=5 phase=%s check=office_selected matched=%s", phase, selected)
    if not selected:
        raise SisterCheckError(f"Could not verify {province} in the provincial office dropdown.")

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


async def open_salerno_return_page(browser: SisterBrowser) -> None:
    logger.info(
        "step=6 phase=salerno_return action=navigate target=%s", _log_destination(SALERNO_RETURN_URL)
    )
    destination = await browser.navigate(SALERNO_RETURN_URL)
    matched = _matches_page(destination, SALERNO_RETURN_URL)
    logger.info(
        "step=6 phase=salerno_return check=destination matched=%s destination=%s",
        matched, _log_destination(destination),
    )
    if not matched:
        raise SisterCheckError("Sister did not open the expected property links page.")


async def verify_provincial_office(browser: SisterBrowser, province: str) -> None:
    office_heading = re.compile(
        rf"^\s*Ufficio\s+provinciale\s+di:\s*{re.escape(province)}(?:\s+Territorio)?\s*$", re.IGNORECASE
    )
    matched = await browser.visible_text(office_heading, selector="h1")
    logger.info("phase=salerno_entry check=provincial_office_heading office=%s matched=%s", province, matched)
    if not matched:
        raise SisterCheckError(f"Sister's provincial office heading does not match {province}. Check Chrome.")
