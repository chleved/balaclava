import re
import unittest
from dataclasses import dataclass, field

from visure.geoweb import (
    HOME_URL,
    LOGIN_BUTTON,
    LOGIN_DIALOG,
    OPEN_SISTER_URL,
    SERVICES_URL,
    GeowebCheckError,
    LoginState,
    check_login,
    confirm_geoweb_session,
    open_sister_service,
)

PUBLIC_URL = "https://www.geoweb.it/PortaleGeoweb/public/index.aspx"
EXPIRED_URL = "https://www.geoweb.it/PortaleGeoweb/oops/oopsPage.aspx?token=private-test-value"
SISTER_URL = "https://sister3.agenziaentrate.gov.it/Servizi/"


@dataclass
class FakeBrowser:
    services_destination: str
    page_text: str = ""
    visible: set[str] = field(default_factory=set)
    actions: list[tuple[str, str]] = field(default_factory=list)
    current: str | None = None
    sister_destination: str = SISTER_URL

    async def navigate(self, url: str) -> str:
        self.actions.append(("navigate", url))
        if url == OPEN_SISTER_URL:
            return self.sister_destination
        return self.services_destination if url == SERVICES_URL else PUBLIC_URL

    async def visible_text(self, pattern: re.Pattern[str]) -> bool:
        return bool(pattern.search(self.page_text))

    async def current_url(self) -> str:
        return self.current or self.services_destination

    async def has_selector(self, selector: str) -> bool:
        return selector in self.visible

    async def visible_selector(self, selector: str) -> bool:
        return selector in self.visible

    async def visible_control(self, label: str) -> bool:
        return label in self.visible

    async def click(self, selector: str) -> None:
        self.actions.append(("click", selector))


class StepOneTests(unittest.IsolatedAsyncioTestCase):
    async def test_signed_in_requires_the_protected_page_and_marker(self) -> None:
        browser = FakeBrowser(SERVICES_URL, visible={"#signed-in"})
        self.assertIs(await check_login(browser, "#signed-in"), LoginState.SIGNED_IN)
        self.assertEqual(browser.actions, [("navigate", SERVICES_URL)])

    async def test_expired_session_opens_manual_login_and_sanitizes_log(self) -> None:
        for text in ("SESSIONE SCADUTA", "Session scaduta"):
            with self.subTest(text=text):
                browser = FakeBrowser(EXPIRED_URL, text, {LOGIN_BUTTON, LOGIN_DIALOG})
                with self.assertLogs("visure.geoweb") as captured:
                    self.assertIs(await check_login(browser, None), LoginState.MANUAL_LOGIN)
                self.assertEqual(browser.actions, [
                    ("navigate", SERVICES_URL), ("navigate", HOME_URL), ("click", LOGIN_BUTTON),
                ])
                log = "\n".join(captured.output)
                self.assertIn("check=session_expired matched=True", log)
                self.assertIn("check=login_dialog_visible matched=True", log)
                self.assertIn("outcome=manual_login", log)
                self.assertNotIn("private-test-value", log)
                self.assertNotIn("?v=3", log)

    async def test_direct_public_redirect_enters_manual_login(self) -> None:
        browser = FakeBrowser(PUBLIC_URL, visible={LOGIN_BUTTON, LOGIN_DIALOG})
        self.assertIs(await check_login(browser, "#signed-in"), LoginState.MANUAL_LOGIN)

    async def test_rechecking_after_manual_login_restarts_at_the_services_url(self) -> None:
        browser = FakeBrowser(EXPIRED_URL, "Sessione scaduta", {LOGIN_BUTTON, LOGIN_DIALOG})
        self.assertIs(await check_login(browser, "#signed-in"), LoginState.MANUAL_LOGIN)
        browser.services_destination = SERVICES_URL
        browser.page_text = ""
        browser.visible = {"#signed-in"}
        self.assertIs(await check_login(browser, "#signed-in"), LoginState.SIGNED_IN)
        self.assertEqual(browser.actions[-1], ("navigate", SERVICES_URL))

    async def test_protected_page_without_marker_fails(self) -> None:
        with self.assertRaisesRegex(GeowebCheckError, "Could not verify"):
            await check_login(FakeBrowser(SERVICES_URL), None)

    async def test_foreign_redirect_stops_before_click(self) -> None:
        browser = FakeBrowser("https://geoweb.it.example.org/")
        with self.assertRaisesRegex(GeowebCheckError, "unexpected site"):
            await check_login(browser, None)
        self.assertEqual(browser.actions, [("navigate", SERVICES_URL)])

    async def test_missing_login_controls(self) -> None:
        for selectors, message in ((set(), "Accedi button was missing"), ({LOGIN_BUTTON}, "dialog")):
            with self.subTest(selectors=selectors):
                with self.assertRaisesRegex(GeowebCheckError, message):
                    await check_login(FakeBrowser(EXPIRED_URL, "Sessione scaduta", selectors), None)

    async def test_phase_two_opens_services_from_an_arbitrary_landing_page(self) -> None:
        browser = FakeBrowser(
            SERVICES_URL, visible={"#signed-in"}, current="https://www.geoweb.it/another-url"
        )
        with self.assertLogs("visure.geoweb") as captured:
            self.assertIs(await confirm_geoweb_session(browser, "#signed-in"), LoginState.SIGNED_IN)
        self.assertIn("outcome=verified", "\n".join(captured.output))
        self.assertEqual(browser.actions, [("navigate", SERVICES_URL)])

    async def test_phase_two_skips_navigation_if_already_on_services(self) -> None:
        browser = FakeBrowser(SERVICES_URL, visible={"#signed-in"})
        self.assertIs(await confirm_geoweb_session(browser, "#signed-in"), LoginState.SIGNED_IN)
        self.assertEqual(browser.actions, [])

    async def test_phase_two_rejects_foreign_host_and_public_page_as_destinations(self) -> None:
        for url in ("https://geoweb.it.example.org/PortaleGeoweb/private/index.aspx", PUBLIC_URL):
            with self.subTest(url=url), self.assertRaises(GeowebCheckError):
                await confirm_geoweb_session(FakeBrowser(url, visible={"#signed-in"}), "#signed-in")

    async def test_phase_two_restarts_phase_one_if_the_session_expires(self) -> None:
        browser = FakeBrowser(EXPIRED_URL, "Sessione scaduta", {LOGIN_BUTTON, LOGIN_DIALOG})
        with self.assertLogs("visure.geoweb") as captured:
            state = await confirm_geoweb_session(browser, "#signed-in")
        self.assertIs(state, LoginState.MANUAL_LOGIN)
        self.assertIn("outcome=restart_step_1", "\n".join(captured.output))
        self.assertEqual(browser.actions, [
            ("navigate", SERVICES_URL), ("navigate", SERVICES_URL), ("navigate", HOME_URL),
            ("click", LOGIN_BUTTON),
        ])

    async def test_phase_three_verifies_conferma_without_clicking(self) -> None:
        browser = FakeBrowser(SERVICES_URL, visible={"Conferma"})
        await open_sister_service(browser)
        self.assertEqual(browser.actions, [("navigate", OPEN_SISTER_URL)])

    async def test_phase_three_reports_wrong_destination_and_missing_conferma(self) -> None:
        for destination, message in (
            ("https://sister3.agenziaentrate.gov.it.example.org/Servizi/", "expected Sister"),
            (SISTER_URL, "Conferma control was missing"),
        ):
            with self.subTest(destination=destination), self.assertRaisesRegex(GeowebCheckError, message):
                await open_sister_service(FakeBrowser(SERVICES_URL, sister_destination=destination))
