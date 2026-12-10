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

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client
from mcp.types import TextContent

from .browser_diagnostics import BrowserTrace

logger = logging.getLogger(__name__)
PLAYWRIGHT_PACKAGE = "@playwright/mcp@0.0.87"
MANAGED_NODE = "node-v24.24.0-win-x64"
TOKEN_VARIABLE = "PLAYWRIGHT_MCP_EXTENSION_TOKEN"
_PAGE_URL = re.compile(r"^- Page URL: (\S+)", re.MULTILINE)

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

    async def _call(self, tool: str, arguments: dict[str, object]) -> str:
        started = monotonic()
        self.trace.action_started(tool)
        logger.debug("phase=playwright action=%s status=started", tool)
        try:
            result = await self.session.call_tool(tool, arguments)
        except Exception as error:
            self.trace.action_outcome = "transport_error"
            self.trace.reconnect_on_request = True
            logger.warning("phase=playwright action=%s outcome=failed error_type=%s", tool, type(error).__name__)
            raise PlaywrightConnectionError("Playwright disconnected or timed out. Check Chrome and retry.") from error
        logger.info(
            "phase=playwright action=%s outcome=%s elapsed_ms=%d",
            tool, "failed" if result.isError else "ok", (monotonic() - started) * 1000,
        )
        response = "\n".join(item.text for item in result.content if isinstance(item, TextContent))
        page = _PAGE_URL.search(response)
        if page:
            self.trace.observe_page(page[1])
        self.trace.action_outcome = "failed" if result.isError else "ok"
        if result.isError:
            raise PlaywrightConnectionError(f"Playwright action {tool} failed. Check Chrome and retry.")
        return response

    async def _evaluate(self, function: str) -> object:
        response = await self._call("browser_evaluate", {"function": function})
        _, separator, result = response.partition("### Result\n")
        if not separator:
            self.trace.action_outcome = "unreadable_result"
            raise PlaywrightConnectionError("Playwright did not return a page check result.")
        try:
            value, _ = json.JSONDecoder().raw_decode(result.lstrip())
        except ValueError as error:
            self.trace.action_outcome = "unreadable_result"
            raise PlaywrightConnectionError("Playwright returned an unreadable page check result.") from error
        return value

    async def navigate(self, url: str) -> str:
        self.trace.set_navigation_target(url)
        await self._call("browser_navigate", {"url": url})
        return await self.current_url()

    async def current_url(self) -> str:
        result = await self._evaluate(_OBSERVE_PAGE)
        if not isinstance(result, dict) or not isinstance(result.get("url"), str):
            raise PlaywrightConnectionError("Playwright did not return the current page address.")
        url = result["url"]
        checks = result.get("checks")
        self.trace.observe_page(url, checks if isinstance(checks, dict) else None)
        return url

    async def visible_text(self, pattern: re.Pattern[str]) -> bool:
        expression = json.dumps(pattern.pattern)
        flags = "i" if pattern.flags & re.IGNORECASE else ""
        result = await self._evaluate(
            f"() => new RegExp({expression}, {json.dumps(flags)}).test(document.body?.innerText ?? '')"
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

    async def select_labeled_option(self, label: str, option: str) -> bool:
        expected_label = json.dumps(label.rstrip(":").strip().casefold())
        expected_option = json.dumps(option.casefold())
        result = await self._evaluate(rf"""() => {{
            const normalize = text => (text ?? '').replace(/\s+/g, ' ').trim().toLowerCase();
            const matchesLabel = select => {{
                const labels = [...(select.labels ?? [])].map(label => label.textContent);
                labels.push(select.getAttribute('aria-label'));
                const labelledBy = (select.getAttribute('aria-labelledby') ?? '').split(/\s+/);
                labels.push(labelledBy.map(id => document.getElementById(id)?.textContent).join(' '));
                const cell = select.closest('td, th');
                if (cell?.parentElement?.tagName === 'TR') {{
                    const earlier = [...cell.parentElement.cells].slice(0, cell.cellIndex);
                    labels.push(...earlier.map(cell => cell.innerText));
                }}
                return labels.some(label => normalize(label).replace(/\s*:$/, '') === {expected_label});
            }};
            const candidates = [...document.querySelectorAll('select')].filter(select =>
                !select.matches(':disabled') && select.getClientRects().length > 0 &&
                getComputedStyle(select).visibility === 'visible' && matchesLabel(select)
            );
            if (candidates.length !== 1) return null;
            const select = candidates[0];
            const options = [...select.options].filter(option =>
                !option.matches(':disabled') && normalize(option.label) === {expected_option}
            );
            if (options.length !== 1) return null;

            const target = [];
            for (let element = select; element; element = element.parentElement) {{
                if (element.id && document.querySelectorAll('#' + CSS.escape(element.id)).length === 1) {{
                    target.unshift('#' + CSS.escape(element.id));
                    break;
                }}
                const tag = element.localName;
                const siblings = [...(element.parentElement?.children ?? [element])]
                    .filter(sibling => sibling.localName === tag);
                target.unshift(tag + ':nth-of-type(' + (siblings.indexOf(element) + 1) + ')');
            }}
            return {{ target: target.join(' > '), value: options[0].value }};
        }}""")
        if not isinstance(result, dict):
            return False
        target, value = result.get("target"), result.get("value")
        if not isinstance(target, str) or not isinstance(value, str):
            raise PlaywrightConnectionError("Playwright returned an unreadable dropdown result.")
        await self._call("browser_select_option", {"target": target, "values": [value]})
        selected = await self._evaluate(
            f"() => document.querySelector({json.dumps(target)})?.selectedOptions[0]?.label"
            r"?.replace(/\s+/g, ' ').trim().toLowerCase() === "
            f"{expected_option}"
        )
        return selected is True

    async def click(self, selector: str) -> None:
        await self._call("browser_click", {"target": selector})
