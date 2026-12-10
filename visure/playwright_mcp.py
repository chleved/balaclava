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

logger = logging.getLogger(__name__)
PLAYWRIGHT_PACKAGE = "@playwright/mcp@0.0.87"
MANAGED_NODE = "node-v24.24.0-win-x64"
TOKEN_VARIABLE = "PLAYWRIGHT_MCP_EXTENSION_TOKEN"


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

    async def _call(self, tool: str, arguments: dict[str, str]) -> str:
        started = monotonic()
        logger.debug("phase=playwright action=%s status=started", tool)
        try:
            result = await self.session.call_tool(tool, arguments)
        except Exception as error:
            logger.warning("phase=playwright action=%s outcome=failed error_type=%s", tool, type(error).__name__)
            raise PlaywrightConnectionError("Playwright disconnected or timed out. Check Chrome and retry.") from error
        logger.info(
            "phase=playwright action=%s outcome=%s elapsed_ms=%d",
            tool, "failed" if result.isError else "ok", (monotonic() - started) * 1000,
        )
        if result.isError:
            raise PlaywrightConnectionError(f"Playwright action {tool} failed. Check Chrome and retry.")
        return "\n".join(item.text for item in result.content if isinstance(item, TextContent))

    async def _evaluate(self, function: str) -> object:
        response = await self._call("browser_evaluate", {"function": function})
        _, separator, result = response.partition("### Result\n")
        if not separator:
            raise PlaywrightConnectionError("Playwright did not return a page check result.")
        try:
            value, _ = json.JSONDecoder().raw_decode(result.lstrip())
        except ValueError as error:
            raise PlaywrightConnectionError("Playwright returned an unreadable page check result.") from error
        return value

    async def navigate(self, url: str) -> str:
        await self._call("browser_navigate", {"url": url})
        return await self.current_url()

    async def current_url(self) -> str:
        result = await self._evaluate("() => ({ url: location.href })")
        if not isinstance(result, dict) or not isinstance(result.get("url"), str):
            raise PlaywrightConnectionError("Playwright did not return the current page address.")
        return result["url"]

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
            "input[type=button], a[href], [role=button], [role=link]')].filter(element => "
            "element.getClientRects().length > 0 && "
            "getComputedStyle(element).visibility === 'visible' && "
            "(element.getAttribute('aria-label') || element.innerText || element.value || '')"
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

    async def click(self, selector: str) -> None:
        await self._call("browser_click", {"target": selector})
