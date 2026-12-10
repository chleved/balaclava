from .sister import SisterBrowser, SisterState, apply_provincial_office, reach_visure


async def prepare_salerno_job(browser: SisterBrowser) -> SisterState:
    """Open the request form once, before processing this job's entries."""
    state = await reach_visure(browser)
    if state is SisterState.READY:
        await apply_provincial_office(browser, "SALERNO")
    return state
