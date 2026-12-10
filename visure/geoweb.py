import logging
import re
from enum import Enum
from time import monotonic
from typing import Protocol
from urllib.parse import urlsplit

logger = logging.getLogger(__name__)

SERVICES_URL = "https://www.geoweb.it/PortaleGeoweb/Private/serviziPage.aspx?v=3"
OPEN_SISTER_URL = "https://www.geoweb.it/PortaleGeoweb/Private/apriServizio.aspx?idServizio=1"
HOME_URL = "https://www.geoweb.it/"
SERVICES_PATH = urlsplit(SERVICES_URL).path.casefold()
PUBLIC_PATH = "/portalegeoweb/public/index.aspx"
SISTER_HOST = "sister3.agenziaentrate.gov.it"
SISTER_PATH = "/servizi"
EXPIRED_TEXT = re.compile(r"\bsessione?\s+scaduta\b", re.IGNORECASE)
AUTHENTICATED_SELECTOR = 'a[href*="apriServizio.aspx?idServizio=1"]'
LOGIN_BUTTON = "#accedi"
LOGIN_DIALOG = "#Modal-accesso"


class Browser(Protocol):
    async def navigate(self, url: str) -> str: ...

    async def current_url(self) -> str: ...

    async def visible_text(self, pattern: re.Pattern[str]) -> bool: ...

    async def has_selector(self, selector: str) -> bool: ...

    async def visible_selector(self, selector: str) -> bool: ...

    async def visible_control(self, label: str) -> bool: ...

    async def click(self, selector: str) -> None: ...


class LoginState(Enum):
    SIGNED_IN = "signed_in"
    MANUAL_LOGIN = "manual_login"


class GeowebCheckError(RuntimeError):
    """A step could not confirm the expected Geoweb page state."""


def _is_geoweb(url: str) -> bool:
    destination = urlsplit(url)
    hostname = destination.hostname or ""
    return destination.scheme == "https" and (
        hostname == "geoweb.it" or hostname.endswith(".geoweb.it")
    )


def _log_destination(url: str) -> str:
    parts = urlsplit(url)
    known_paths = {
        "/", SERVICES_PATH, PUBLIC_PATH, urlsplit(OPEN_SISTER_URL).path.casefold(),
        "/portalegeoweb/oops/oopspage.aspx",
    }
    if _is_geoweb(url) and parts.path.casefold() in known_paths:
        return f"{parts.hostname}{parts.path}"
    if parts.hostname == SISTER_HOST and parts.path.casefold().rstrip("/") == SISTER_PATH:
        return f"{parts.hostname}{parts.path}"
    return parts.hostname or "<unknown>"


async def _navigate(browser: Browser, url: str, phase: str, step: int = 1) -> str:
    logger.info("step=%d phase=%s action=navigate target=%s", step, phase, _log_destination(url))
    result = await browser.navigate(url)
    logger.info(
        "step=%d phase=%s check=destination host_and_path=%s redirected=%s",
        step, phase, _log_destination(result), result != url,
    )
    if not _is_geoweb(result):
        raise GeowebCheckError("Geoweb redirected to an unexpected site.")
    return result


async def check_login(browser: Browser, authenticated_selector: str | None) -> LoginState:
    """Run step 1 and leave Chrome at the manual login dialog when needed."""
    started = monotonic()
    phase = "services"
    logger.info("step=1 phase=%s status=started", phase)
    try:
        destination = await _navigate(browser, SERVICES_URL, phase)
        expired = await browser.visible_text(EXPIRED_TEXT)
        logger.info("step=1 phase=%s check=session_expired matched=%s", phase, expired)
        if not expired:
            path = urlsplit(destination).path.casefold()
            signed_in = bool(
                path == SERVICES_PATH
                and authenticated_selector
                and await browser.has_selector(authenticated_selector)
            )
            logger.info(
                "step=1 phase=%s check=authenticated_page matched=%s marker_configured=%s",
                phase, signed_in, bool(authenticated_selector),
            )
            if not signed_in and path not in {"/", PUBLIC_PATH}:
                raise GeowebCheckError("Could not verify the Geoweb session on the page returned.")
            if signed_in:
                logger.info("step=1 outcome=signed_in elapsed_ms=%d", (monotonic() - started) * 1000)
                return LoginState.SIGNED_IN

        phase = "public_home"
        await _navigate(browser, HOME_URL, phase)
        button_visible = await browser.visible_selector(LOGIN_BUTTON)
        logger.info("step=1 phase=%s check=accedi_visible matched=%s", phase, button_visible)
        if not button_visible:
            raise GeowebCheckError("The Accedi button was missing from the Geoweb page.")

        phase = "manual_login"
        logger.info("step=1 phase=%s action=click target=accedi", phase)
        await browser.click(LOGIN_BUTTON)
        dialog_visible = await browser.visible_selector(LOGIN_DIALOG)
        logger.info("step=1 phase=%s check=login_dialog_visible matched=%s", phase, dialog_visible)
        if not dialog_visible:
            raise GeowebCheckError("Accedi was clicked, but the login dialog could not be verified.")
        logger.info("step=1 outcome=manual_login elapsed_ms=%d", (monotonic() - started) * 1000)
        return LoginState.MANUAL_LOGIN
    except Exception as error:
        logger.warning(
            "step=1 phase=%s outcome=failed error_type=%s elapsed_ms=%d",
            phase, type(error).__name__, (monotonic() - started) * 1000,
        )
        raise


async def confirm_geoweb_session(browser: Browser, authenticated_selector: str) -> LoginState:
    phase = "confirm_geoweb"
    logger.info("step=2 phase=%s status=started", phase)
    destination = await browser.current_url()
    already_at_services = _is_geoweb(destination) and urlsplit(destination).path.casefold() == SERVICES_PATH
    logger.info(
        "step=2 phase=%s check=already_at_services matched=%s destination=%s",
        phase, already_at_services, _log_destination(destination),
    )
    if not already_at_services:
        destination = await _navigate(browser, SERVICES_URL, phase, step=2)

    expired = await browser.visible_text(EXPIRED_TEXT)
    logger.info("step=2 phase=%s check=session_expired matched=%s", phase, expired)
    if expired:
        logger.info("step=2 phase=%s outcome=restart_step_1", phase)
        return await check_login(browser, authenticated_selector)

    on_services = urlsplit(destination).path.casefold() == SERVICES_PATH
    marker = on_services and await browser.has_selector(authenticated_selector)
    logger.info(
        "step=2 phase=%s check=authenticated_page services_page=%s marker=%s outcome=%s",
        phase, on_services, marker, "verified" if marker else "failed",
    )
    if not marker:
        raise GeowebCheckError("The Geoweb services page could not confirm an authenticated session.")
    return LoginState.SIGNED_IN


async def open_sister_service(browser: Browser) -> None:
    phase = "open_sister"
    logger.info("step=3 phase=%s action=navigate target=%s", phase, _log_destination(OPEN_SISTER_URL))
    try:
        destination = await browser.navigate(OPEN_SISTER_URL)
    except Exception as error:
        logger.warning("step=3 phase=%s action=navigate outcome=failed error_type=%s", phase, type(error).__name__)
        raise
    page = urlsplit(destination)
    expected = (
        page.scheme == "https"
        and page.hostname == SISTER_HOST
        and page.path.casefold().rstrip("/") == SISTER_PATH
    )
    logger.info(
        "step=3 phase=%s check=sister_destination matched=%s destination=%s",
        phase, expected, _log_destination(destination),
    )
    if not expected:
        raise GeowebCheckError("Geoweb did not open the expected Sister services page.")
    confirm_visible = await browser.visible_control("Conferma")
    logger.info(
        "step=3 phase=%s check=conferma_visible matched=%s outcome=%s",
        phase, confirm_visible, "ready" if confirm_visible else "failed",
    )
    if not confirm_visible:
        raise GeowebCheckError("Sister opened, but its Conferma control was missing.")
