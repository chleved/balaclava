import re
import unittest
from dataclasses import dataclass, field

from visure.geoweb import (
    HOME_URL,
    LOGIN_BUTTON,
    LOGIN_DIALOG,
    SERVICES_URL,
    GeowebCheckError,
    LoginState,
    check_login,
)

PUBLIC_URL = "https://www.geoweb.it/PortaleGeoweb/public/index.aspx"
EXPIRED_URL = "https://www.geoweb.it/PortaleGeoweb/oops/oopsPage.aspx?token=private-test-value"


@dataclass
class FakeBrowser:
    services_destination: str
    page_text: str = ""
    visible: set[str] = field(default_factory=set)
    actions: list[tuple[str, str]] = field(default_factory=list)

    def navigate(self, url: str) -> str:
        self.actions.append(("navigate", url))
        return self.services_destination if url == SERVICES_URL else PUBLIC_URL

    def visible_text(self, pattern: re.Pattern[str]) -> bool:
        return bool(pattern.search(self.page_text))

    def visible_selector(self, selector: str) -> bool:
        return selector in self.visible

    def click(self, selector: str) -> None:
        self.actions.append(("click", selector))


class StepOneTests(unittest.TestCase):
    def test_signed_in_requires_the_protected_page_and_marker(self) -> None:
        browser = FakeBrowser(SERVICES_URL, visible={"#signed-in"})
        self.assertIs(check_login(browser, "#signed-in"), LoginState.SIGNED_IN)
        self.assertEqual(browser.actions, [("navigate", SERVICES_URL)])

    def test_expired_session_opens_manual_login_and_sanitizes_log(self) -> None:
        for text in ("SESSIONE SCADUTA", "Session scaduta"):
            with self.subTest(text=text):
                browser = FakeBrowser(EXPIRED_URL, text, {LOGIN_BUTTON, LOGIN_DIALOG})
                with self.assertLogs("visure.geoweb") as captured:
                    self.assertIs(check_login(browser, None), LoginState.MANUAL_LOGIN)
                self.assertEqual(browser.actions, [
                    ("navigate", SERVICES_URL), ("navigate", HOME_URL), ("click", LOGIN_BUTTON),
                ])
                log = "\n".join(captured.output)
                self.assertIn("check=session_expired matched=True", log)
                self.assertIn("check=login_dialog_visible matched=True", log)
                self.assertIn("outcome=manual_login", log)
                self.assertNotIn("private-test-value", log)
                self.assertNotIn("?v=3", log)

    def test_direct_public_redirect_enters_manual_login(self) -> None:
        browser = FakeBrowser(PUBLIC_URL, visible={LOGIN_BUTTON, LOGIN_DIALOG})
        self.assertIs(check_login(browser, "#signed-in"), LoginState.MANUAL_LOGIN)

    def test_protected_page_without_marker_fails(self) -> None:
        with self.assertRaisesRegex(GeowebCheckError, "Could not verify"):
            check_login(FakeBrowser(SERVICES_URL), None)

    def test_foreign_redirect_stops_before_click(self) -> None:
        browser = FakeBrowser("https://geoweb.it.example.org/")
        with self.assertRaisesRegex(GeowebCheckError, "unexpected site"):
            check_login(browser, None)
        self.assertEqual(browser.actions, [("navigate", SERVICES_URL)])

    def test_missing_login_controls(self) -> None:
        for selectors, message in ((set(), "Accedi button was missing"), ({LOGIN_BUTTON}, "dialog")):
            with self.subTest(selectors=selectors):
                with self.assertRaisesRegex(GeowebCheckError, message):
                    check_login(FakeBrowser(EXPIRED_URL, "Sessione scaduta", selectors), None)
