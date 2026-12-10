from functools import partial

from .job_workflow import follow_job_route
from .sister import (
    SisterBrowser,
    SisterCheckpoint,
    SisterState,
    apply_provincial_office,
    identify_job_checkpoint,
    open_salerno_return_page,
    open_visure_service,
)


async def prepare_salerno_job(browser: SisterBrowser) -> SisterState:
    """Reach the entry checkpoint, selecting the provincial office only when needed."""
    checkpoint = await identify_job_checkpoint(browser)
    return await follow_job_route(checkpoint, {
        SisterCheckpoint.PRIVACY: partial(_prepare_from_privacy, browser),
        SisterCheckpoint.SERVICE_SELECTION: partial(_prepare_from_service_selection, browser),
        SisterCheckpoint.SALERNO_RETURN: _reuse_return_page,
    })


async def _prepare_from_privacy(browser: SisterBrowser) -> SisterState:
    state = await open_visure_service(browser)
    if state is SisterState.READY:
        return await _prepare_from_service_selection(browser)
    return state


async def _prepare_from_service_selection(browser: SisterBrowser) -> SisterState:
    await apply_provincial_office(browser, "SALERNO")
    await open_salerno_return_page(browser)
    return SisterState.READY


async def _reuse_return_page() -> SisterState:
    return SisterState.READY
