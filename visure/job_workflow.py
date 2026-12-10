import logging
from collections.abc import Awaitable, Callable, Iterable, Mapping
from typing import Protocol

logger = logging.getLogger(__name__)


class JobRouteError(RuntimeError):
    """The current browser checkpoint has no verified route for the job."""


class Job[Result](Protocol):
    async def open_entry_form(self) -> None: ...

    async def collect(self) -> Result: ...


async def follow_job_route[Checkpoint: str, Result](
    checkpoint: Checkpoint | None,
    routes: Mapping[Checkpoint, Callable[[], Awaitable[Result]]],
) -> Result:
    route = routes.get(checkpoint) if checkpoint is not None else None
    logger.info(
        "phase=job_route check=route_available checkpoint=%s matched=%s",
        checkpoint, route is not None,
    )
    if route is None:
        raise JobRouteError("The current page has no known route for this job.")
    return await route()


async def run_jobs[Result](
    jobs: Iterable[Job[Result]],
    save_result: Callable[[Job[Result], Result], Awaitable[None]],
) -> None:
    """Run jobs in order, committing each result before starting the next route."""
    for number, job in enumerate(jobs, start=1):
        logger.info("phase=job_route job_number=%d status=started", number)
        await job.open_entry_form()
        logger.info("phase=job_collect job_number=%d status=started", number)
        result = await job.collect()
        await save_result(job, result)
        logger.info("phase=job_save job_number=%d outcome=saved", number)
