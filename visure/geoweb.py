import logging
import re
from enum import Enum
from time import monotonic
from typing import Protocol
from urllib.parse import urlsplit

logger = logging.getLogger(__name__)

SERVICES_URL = "https://www.geoweb.it/PortaleGeoweb/Private/serviziPage.aspx?v=3"
HOME_URL = "https://www.geoweb.it/"
SERVICES_PATH = urlsplit(SERVICES_URL).path.casefold()
PUBLIC_PATH = "/portalegeoweb/public/index.aspx"
PRIVATE_PATH = "/portalegeoweb/private/"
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
        "/", SERVICES_PATH, PUBLIC_PATH, f"{PRIVATE_PATH}index.aspx",
        "/portalegeoweb/oops/oopspage.aspx",
    }
    if _is_geoweb(url) and parts.path.casefold() in known_paths:
        return f"{parts.hostname}{parts.path}"
    return parts.hostname or "<unknown>"


async def _navigate(browser: Browser, url: str, phase: str) -> str:
    logger.info("step=1 phase=%s action=navigate target=%s", phase, _log_destination(url))
    result = await browser.navigate(url)
    logger.info(
        "step=1 phase=%s check=destination host_and_path=%s redirected=%s",
        phase, _log_destination(result), result != url,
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


async def confirm_geoweb_session(browser: Browser, authenticated_selector: str) -> None:
    logger.info("step=2 phase=confirm_geoweb status=started")
    destination = await browser.current_url()
    on_geoweb = _is_geoweb(destination)
    logger.info(
        "step=2 phase=confirm_geoweb check=geoweb_host matched=%s destination=%s",
        on_geoweb, _log_destination(destination),
    )
    if not on_geoweb:
        raise GeowebCheckError("The current tab is outside Geoweb.")
    private_page = urlsplit(destination).path.casefold().startswith(PRIVATE_PATH)
    marker = private_page and await browser.has_selector(authenticated_selector)
    logger.info(
        "step=2 phase=confirm_geoweb check=authenticated_page private_page=%s marker=%s outcome=%s",
        private_page, marker, "verified" if marker else "failed",
    )
    if not marker:
        raise GeowebCheckError("The current Geoweb page could not confirm an authenticated session.")
