import json
import logging
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from tempfile import NamedTemporaryFile
from urllib.parse import urlsplit

from .geoweb import HOME_URL, SERVICES_URL
from .sister import (
    ACTIVE_SESSION_LINK_URL, ACTIVE_SESSION_URL,
    OPEN_SISTER_URL, PRIVACY_URL, REQUEST_DATA_URL, SALERNO_RETURN_URL, SISTER_SERVICES_URL,
    VISURE_ENTRY_URL, VISURE_URL,
)

logger = logging.getLogger(__name__)

_KNOWN_PAGES = {
    (page.hostname, page.path.casefold())
    for url in (
        HOME_URL, SERVICES_URL, OPEN_SISTER_URL, PRIVACY_URL, REQUEST_DATA_URL, SISTER_SERVICES_URL,
        VISURE_URL, SALERNO_RETURN_URL, "https://www.geoweb.it/PortaleGeoweb/oops/oopsPage.aspx",
        "https://www.geoweb.it/PortaleGeoweb/public/index.aspx",
        ACTIVE_SESSION_URL, ACTIVE_SESSION_LINK_URL, VISURE_ENTRY_URL,
    )
    if (page := urlsplit(url)).hostname
}
_BOOLEAN_CHECKS = {"session_expired", "login_dialog", "accedi", "conferma", "applica"}
_COUNT_CHECKS = {"visible_dropdowns", "visible_dialogs"}
_SISTER_HOST = urlsplit(SISTER_SERVICES_URL).hostname


def _safe_page(url: str) -> str | None:
    try:
        page = urlsplit(url)
        hostname = page.hostname
    except ValueError:
        return None
    if page.scheme not in {"http", "https"} or not hostname:
        return None
    if (hostname, page.path.casefold()) in _KNOWN_PAGES:
        return f"{page.scheme}://{hostname}{page.path}"
    return f"{page.scheme}://{hostname}"


@dataclass
class BrowserTrace:
    phase: str = "connect"
    last_action: str | None = None
    action_outcome: str | None = None
    navigation_target: str | None = None
    last_observed_page: str | None = None
    page_checks: dict[str, bool | int] = field(default_factory=dict)
    reconnect_on_request: bool = False

    def observe_page(self, url: str, checks: dict[str, object] | None = None) -> None:
        observed_page = _safe_page(url)
        if observed_page != self.last_observed_page:
            self.page_checks.clear()
        self.last_observed_page = observed_page
        if checks is not None:
            self.page_checks = {
                key: value for key, value in checks.items()
                if (key in _BOOLEAN_CHECKS and type(value) is bool)
                or (key in _COUNT_CHECKS and type(value) is int)
            }

    def action_started(self, action: str) -> None:
        self.last_action = action
        self.action_outcome = "started"
        if action in {"browser_navigate", "browser_click", "browser_select_option"}:
            self.page_checks.clear()

    def set_navigation_target(self, url: str) -> None:
        self.navigation_target = _safe_page(url)

    def sister_session_expired(self) -> bool:
        page = urlsplit(self.last_observed_page or "")
        return (
            not self.reconnect_on_request
            and page.scheme == "https"
            and page.hostname == _SISTER_HOST
            and self.page_checks.get("session_expired") is True
        )


def save_browser_failure(root: Path, trace: BrowserTrace, reason: str) -> None:
    path = root / "logs" / "browser-failure.json"
    report = {
        "recorded_at": datetime.now(UTC).isoformat(),
        "reason": reason,
        "phase": trace.phase,
        "last_action": trace.last_action,
        "action_outcome": trace.action_outcome,
        "last_navigation_target": trace.navigation_target,
        "last_observed_page": trace.last_observed_page,
        "last_observed_checks": trace.page_checks,
    }
    temporary_path = None
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        with NamedTemporaryFile(mode="w", encoding="utf-8", dir=path.parent, delete=False) as file:
            temporary_path = Path(file.name)
            json.dump(report, file, indent=2)
            file.write("\n")
        temporary_path.replace(path)
    except OSError as error:
        logger.warning("phase=diagnostics outcome=write_failed error_type=%s", type(error).__name__)
    else:
        logger.info("phase=diagnostics outcome=report_saved file=logs/browser-failure.json")
    finally:
        if temporary_path is not None:
            try:
                temporary_path.unlink(missing_ok=True)
            except OSError as error:
                logger.warning("phase=diagnostics outcome=cleanup_failed error_type=%s", type(error).__name__)
