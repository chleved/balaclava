import asyncio
import json
import logging
import os
import re
import shutil
from contextlib import asynccontextmanager
from datetime import timedelta
from pathlib import Path
from time import monotonic
from typing import AsyncIterator
from urllib.parse import urlsplit

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client
from mcp.types import TextContent

from .browser_diagnostics import BrowserTrace

logger = logging.getLogger(__name__)
PLAYWRIGHT_PACKAGE = "@playwright/mcp@0.0.87"
MANAGED_NODE = "node-v24.24.0-win-x64"
TOKEN_VARIABLE = "PLAYWRIGHT_MCP_EXTENSION_TOKEN"
_PAGE_URL = re.compile(r"^- Page URL: (\S+)", re.MULTILINE)
_MODAL_SECTION = re.compile(r"^### Modal state\r?\n(.*?)(?=^### |\Z)", re.MULTILINE | re.DOTALL)
_SYNTHETIC_RADIO = 'input[type="radio"][name="tipoVisura"][value="4"]'
_SYNTHETIC_PDF_ALERT = (
    '- ["alert" dialog with message "Attenzione: La visura Sintetica è disponibile solo nel formato PDF."]: '
    "can be handled by browser_handle_dialog"
)

_OBSERVE_SYNTHETIC_PDF = rf"""() => {{
    const visible = element =>
        element.getClientRects().length > 0 && getComputedStyle(element).visibility === 'visible';
    const radios = [...document.querySelectorAll({json.dumps(_SYNTHETIC_RADIO)})].filter(visible);
    const pdfFormat = [...document.querySelectorAll('td, [role=cell]')].filter(visible).some(cell =>
        cell.innerText.replace(/\s+/g, ' ').trim().toLowerCase() === 'formato documento: pdf');
    return {{checked: radios.length === 1 ? radios[0].checked : null, pdfFormat}};
}}"""

_OBSERVE_PAGE = r"""() => {
    const visible = element =>
        element.getClientRects().length > 0 && getComputedStyle(element).visibility === 'visible';
    const controls = [...document.querySelectorAll(
        'button, input[type=submit], input[type=button], input[type=image], a[href], [role=button]')]
        .filter(visible)
        .map(element => (element.getAttribute('aria-label') || element.innerText ||
            element.value || element.alt || '').trim().toLowerCase());
    const modal = document.getElementById('Modal-accesso');
    return {
        url: location.href,
        checks: {
            session_expired: /\bsessione?\s+scaduta\b/i.test(document.body?.innerText ?? ''),
            login_dialog: !!modal && visible(modal),
            accedi: controls.includes('accedi'),
            conferma: controls.includes('conferma'),
            applica: controls.includes('applica'),
            visible_dropdowns: [...document.querySelectorAll('select')].filter(visible).length,
            visible_dialogs: [...document.querySelectorAll(
                'dialog, [role=dialog], [role=alertdialog]')].filter(visible).length,
        },
    };
}"""


class PlaywrightConnectionError(ConnectionError):
    """A connection or command failure safe to display in the GUI."""


def _node_executable() -> Path:
    installed = shutil.which("node.exe")
    candidates = [Path(installed)] if installed else []
    for variable, folder in (
        ("ProgramFiles", "nodejs"),
        ("LOCALAPPDATA", f"Programs/Visure/{MANAGED_NODE}"),
    ):
        base = os.environ.get(variable)
        if base:
            candidates.append(Path(base) / folder / "node.exe")
    for candidate in candidates:
        if candidate.is_file() and (candidate.parent / "node_modules/npm/bin/npx-cli.js").is_file():
            return candidate
    raise PlaywrightConnectionError("Node.js is missing. Run Visure's Windows setup.")


def server_parameters(project_root: Path) -> StdioServerParameters:
    node = _node_executable()
    token_file = project_root / ".playwright-token"
    try:
        token = token_file.read_text(encoding="utf-8-sig").strip()
    except FileNotFoundError:
        token = ""
    except (OSError, UnicodeError) as error:
        logger.warning("phase=connect check=token_file error_type=%s; using Chrome approval", type(error).__name__)
        token = ""
    environment = {
        key: os.environ[key]
        for key in ("APPDATA", "LOCALAPPDATA", "PROGRAMFILES", "PROGRAMFILES(X86)", "TEMP", "TMP", "SYSTEMROOT")
        if key in os.environ
    }
    environment["PATH"] = os.pathsep.join((str(node.parent), os.environ.get("PATH", "")))
    args = [
        str(node.parent / "node_modules/npm/bin/npx-cli.js"), "--yes", PLAYWRIGHT_PACKAGE,
        "--browser", "chrome", "--extension", "--session-name", "Visure", "--no-webmcp",
        "--timeout-navigation", "30000", "--snapshot-mode", "none",
    ]
    if token:
        environment[TOKEN_VARIABLE] = token
        args.append("--resume-session")
    logger.info("phase=connect browser=chrome extension=true approval=%s", "token" if token else "prompt")
    return StdioServerParameters(command=str(node), args=args, env=environment, cwd=project_root)


@asynccontextmanager
async def connect_browser(project_root: Path) -> AsyncIterator["PlaywrightBrowser"]:
    parameters = server_parameters(project_root)
    with open(os.devnull, "w", encoding="utf-8") as stderr:
        async with stdio_client(parameters, errlog=stderr) as (read, write):
            timeout = timedelta(seconds=90)
            async with ClientSession(read, write, read_timeout_seconds=timeout) as session:
                await session.initialize()
                logger.info("phase=connect check=mcp_initialized outcome=ready")
                yield PlaywrightBrowser(session)


class PlaywrightBrowser:
    def __init__(self, session: ClientSession) -> None:
        self.session = session
        self.trace = BrowserTrace()

    async def _call(
        self, tool: str, arguments: dict[str, object], *, trace: BrowserTrace | None = None
    ) -> str:
        trace = self.trace if trace is None else trace
        started = monotonic()
        trace.action_started(tool)
        logger.debug("phase=playwright action=%s status=started", tool)
        try:
            result = await self.session.call_tool(tool, arguments)
        except Exception as error:
            trace.action_outcome = "transport_error"
            trace.reconnect_on_request = True
            logger.warning("phase=playwright action=%s outcome=failed error_type=%s", tool, type(error).__name__)
            raise PlaywrightConnectionError("Playwright disconnected or timed out. Check Chrome and retry.") from error
        logger.info(
            "phase=playwright action=%s outcome=%s elapsed_ms=%d",
            tool, "failed" if result.isError else "ok", (monotonic() - started) * 1000,
        )
        response = "\n".join(item.text for item in result.content if isinstance(item, TextContent))
        page = _PAGE_URL.search(response)
        if page:
            trace.observe_page(page[1])
        trace.action_outcome = "failed" if result.isError else "ok"
        if result.isError:
            raise PlaywrightConnectionError(f"Playwright action {tool} failed. Check Chrome and retry.")
        return response

    async def _evaluate(self, function: str, *, trace: BrowserTrace | None = None) -> object:
        trace = self.trace if trace is None else trace
        response = await self._call("browser_evaluate", {"function": function}, trace=trace)
        _, separator, result = response.partition("### Result\n")
        if not separator:
            trace.action_outcome = "unreadable_result"
            raise PlaywrightConnectionError("Playwright did not return a page check result.")
        try:
            value, _ = json.JSONDecoder().raw_decode(result.lstrip())
        except ValueError as error:
            trace.action_outcome = "unreadable_result"
            raise PlaywrightConnectionError("Playwright returned an unreadable page check result.") from error
        return value

    async def capture_page_html(self) -> str:
        html = await self._evaluate(
            r"""() => {
                const doctype = document.doctype
                    ? new XMLSerializer().serializeToString(document.doctype) + '\n' : '';
                return doctype + document.documentElement.outerHTML;
            }""",
            trace=BrowserTrace(),
        )
        if not isinstance(html, str) or not html:
            raise PlaywrightConnectionError("Playwright did not return the page HTML.")
        return html

    async def navigate(self, url: str, *, wait_for_redirect: bool = False) -> str:
        self.trace.set_navigation_target(url)
        await self._call("browser_navigate", {"url": url})
        if not wait_for_redirect:
            return await self.current_url()

        source_host = urlsplit(url).hostname
        for attempt in range(1, 3):
            try:
                destination = await self.current_url()
            except PlaywrightConnectionError:
                if self.trace.action_outcome != "failed":
                    raise
                outcome = "page_read_failed"
            else:
                if urlsplit(destination).hostname != source_host:
                    return destination
                outcome = "still_on_source_host"
            logger.info("phase=playwright check=redirect attempt=%d outcome=%s", attempt, outcome)
            await asyncio.sleep(0.25)
        return await self.current_url()

    async def current_url(self) -> str:
        result = await self._evaluate(_OBSERVE_PAGE)
        if not isinstance(result, dict) or not isinstance(result.get("url"), str):
            raise PlaywrightConnectionError("Playwright did not return the current page address.")
        url = result["url"]
        checks = result.get("checks")
        self.trace.observe_page(url, checks if isinstance(checks, dict) else None)
        return url

    async def visible_text(self, pattern: re.Pattern[str], *, selector: str = "body") -> bool:
        expression = json.dumps(pattern.pattern)
        flags = "i" if pattern.flags & re.IGNORECASE else ""
        result = await self._evaluate(
            f"() => [...document.querySelectorAll({json.dumps(selector)})].some(element => "
            "element.getClientRects().length > 0 && getComputedStyle(element).visibility === 'visible' && "
            f"new RegExp({expression}, {json.dumps(flags)}).test(element.innerText ?? ''))"
        )
        return result is True

    async def has_selector(self, selector: str) -> bool:
        return await self._evaluate(f"() => !!document.querySelector({json.dumps(selector)})") is True

    async def visible_selector(self, selector: str) -> bool:
        expression = json.dumps(selector)
        for _ in range(10):
            result = await self._evaluate(
                f"() => [...document.querySelectorAll({expression})].some(element => "
                "element.getClientRects().length > 0 && getComputedStyle(element).visibility === 'visible')"
            )
            if result is True:
                return True
            await asyncio.sleep(0.2)
        return False

    async def click_control_if_visible(self, label: str) -> bool:
        expected = json.dumps(label.casefold())
        result = await self._evaluate(
            "() => [...document.querySelectorAll('button, input[type=submit], "
            "input[type=button], input[type=image], a[href], [role=button], [role=link]')].filter(element => "
            "element.getClientRects().length > 0 && "
            "getComputedStyle(element).visibility === 'visible' && "
            "(element.getAttribute('aria-label') || element.innerText || element.value || element.alt || '')"
            f".trim().toLowerCase() === {expected}).map(element => "
            "element.getAttribute('role') === 'link' || "
            "(element.tagName === 'A' && element.getAttribute('role') !== 'button') "
            "? 'link' : 'button')"
        )
        if result == []:
            return False
        if result not in (["button"], ["link"]):
            raise PlaywrightConnectionError(f"Could not identify a unique {label} control in Chrome.")
        name = json.dumps(label)
        await self.click(f"internal:role={result[0]}[name={name}i]")
        return True

    async def click_link_if_visible(self, label: str, url: str) -> bool:
        expected_label = json.dumps(label.lower())
        expected_url = json.dumps(url)
        matches = await self._evaluate(
            "() => [...document.querySelectorAll('a[href]')].filter(link => "
            "link.getClientRects().length > 0 && getComputedStyle(link).visibility === 'visible' && "
            f"link.innerText.trim().toLowerCase() === {expected_label} && link.href === {expected_url})"
            ".map(link => link.getAttribute('href'))"
        )
        if matches == []:
            return False
        if not isinstance(matches, list) or len(matches) != 1 or not isinstance(matches[0], str):
            raise PlaywrightConnectionError(f"Could not identify a unique {label} link in Chrome.")
        name = json.dumps(label)
        await self.click(f"a[href={json.dumps(matches[0])}]:visible >> internal:text={name}i")
        return True

    async def select_synthetic_pdf(self) -> None:
        state = await self._evaluate(_OBSERVE_SYNTHETIC_PDF)
        if not isinstance(state, dict) or not isinstance(state.get("checked"), bool):
            raise PlaywrightConnectionError("Sister's Sintetica radio button is missing or ambiguous.")

        if not state["checked"]:
            response = await self._call("browser_click", {"target": f"{_SYNTHETIC_RADIO}:visible"})
            dialog = _MODAL_SECTION.search(response)
            logger.info("step=8 phase=synthetic_pdf check=native_dialog present=%s", dialog is not None)
            if dialog:
                if dialog[1].strip() != _SYNTHETIC_PDF_ALERT:
                    raise PlaywrightConnectionError("An unexpected browser dialog is open. Check Chrome.")
                await self._call("browser_handle_dialog", {"accept": True})
            state = await self._evaluate(_OBSERVE_SYNTHETIC_PDF)

        checked = isinstance(state, dict) and state.get("checked") is True
        pdf_format = isinstance(state, dict) and state.get("pdfFormat") is True
        logger.info("step=8 phase=synthetic_pdf check=selection checked=%s pdf_format=%s", checked, pdf_format)
        if not (checked and pdf_format):
            raise PlaywrightConnectionError("Sister did not confirm the Sintetica selection in PDF format.")

    async def save_sister_pdf(self, request_id: str, destination: Path) -> None:
        # TODO: Verify the Salva request and capture its PDF response outside Chrome's download handler.
        raise PlaywrightConnectionError("Sister's file-only PDF download is pending verification. Check Chrome.")

    async def _find_labeled_control(
        self, selector: str, label: str, option: str | None = None
    ) -> dict[str, object] | None:
        expected_label = json.dumps(label.rstrip(":").strip().lower())
        expected_option = json.dumps(option.lower() if option is not None else None)
        result = await self._evaluate(rf"""() => {{
            const normalize = text => (text ?? '').replace(/\s+/g, ' ').trim().toLowerCase();
            const matchesLabel = control => {{
                const labels = [...(control.labels ?? [])].map(label => label.textContent);
                labels.push(control.getAttribute('aria-label'));
                const labelledBy = (control.getAttribute('aria-labelledby') ?? '').split(/\s+/);
                labels.push(labelledBy.map(id => document.getElementById(id)?.textContent).join(' '));
                const cell = control.closest('td, th');
                if (control.tagName === 'INPUT' && cell) labels.push(cell.innerText);
                if (cell?.parentElement?.tagName === 'TR') {{
                    const earlier = [...cell.parentElement.cells].slice(0, cell.cellIndex);
                    const previous = earlier.reverse().find(cell =>
                        normalize(cell.innerText) || cell.querySelector('input, select, textarea'));
                    if (previous && !previous.querySelector('input, select, textarea')) {{
                        const precedingLabels = [...previous.querySelectorAll('label[for]')];
                        if (precedingLabels.length) {{
                            labels.push(...precedingLabels.filter(label =>
                                label.control ? label.control === control : label.htmlFor === control.name
                            ).map(label => label.textContent));
                        }} else {{
                            labels.push(previous.innerText);
                        }}
                    }}
                }}
                return labels.some(label => normalize(label).replace(/\s*:$/, '') === {expected_label});
            }};
            const candidates = [...document.querySelectorAll({json.dumps(selector)})].filter(control =>
                !control.matches(':disabled') && !control.readOnly && control.getClientRects().length > 0 &&
                getComputedStyle(control).visibility === 'visible' && matchesLabel(control)
            );
            if (candidates.length !== 1) return null;
            const control = candidates[0];

            const target = [];
            for (let element = control; element; element = element.parentElement) {{
                if (element.id && document.querySelectorAll('#' + CSS.escape(element.id)).length === 1) {{
                    target.unshift('#' + CSS.escape(element.id));
                    break;
                }}
                const tag = element.localName;
                const siblings = [...(element.parentElement?.children ?? [element])]
                    .filter(sibling => sibling.localName === tag);
                target.unshift(tag + ':nth-of-type(' + (siblings.indexOf(element) + 1) + ')');
            }}
            const result = {{ target: target.join(' > ') }};
            const expectedOption = {expected_option};
            if (expectedOption !== null) {{
                const options = [...control.options].filter(option =>
                    !option.matches(':disabled') && normalize(option.label) === expectedOption
                );
                if (options.length !== 1) return null;
                result.value = options[0].value;
            }}
            return result;
        }}""")
        if result is None:
            return None
        if not isinstance(result, dict) or not isinstance(result.get("target"), str):
            raise PlaywrightConnectionError("Playwright returned an unreadable form control result.")
        return result

    async def select_labeled_option(self, label: str, option: str) -> bool:
        result = await self._find_labeled_control("select", label, option)
        if result is None:
            return False
        target, value = result["target"], result.get("value")
        if not isinstance(value, str):
            raise PlaywrightConnectionError("Playwright returned an unreadable dropdown result.")
        await self._call("browser_select_option", {"target": target, "values": [value]})
        selected = await self._evaluate(
            f"() => document.querySelector({json.dumps(target)})?.selectedOptions[0]?.label"
            r"?.replace(/\s+/g, ' ').trim().toLowerCase() === "
            f"{json.dumps(option.lower())}"
        )
        return selected is True

    async def fill_labeled_input(self, label: str, value: str) -> bool:
        result = await self._find_labeled_control(
            "input:not([type]), input[type=text], input[type=number], input[type=tel]", label
        )
        if result is None:
            return False
        target = result["target"]
        await self._call("browser_type", {"target": target, "text": value, "submit": False})
        filled = await self._evaluate(
            f"() => document.querySelector({json.dumps(target)})?.value === {json.dumps(value)}"
        )
        return filled is True

    async def click(self, selector: str) -> None:
        await self._call("browser_click", {"target": selector})
