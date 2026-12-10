import unittest
from dataclasses import dataclass, field

from visure.job_workflow import JobRouteError, follow_job_route, run_jobs

LANDING = ("/page-1", None)
SERVICE_SELECTION = ("/page-2", None)


@dataclass
class FakeSite:
    page: tuple[str, str | None] = LANDING
    visits: list[tuple[str, str | None]] = field(default_factory=list)

    def checkpoint(self) -> str | None:
        return {
            LANDING: "landing",
            ("/page-3", "A"): "A_entry",
            ("/page-3", "B"): "B_entry",
            ("/page-4", "A"): "A_result",
            ("/page-4", "B"): "B_result",
        }.get(self.page)

    def visit(self, path: str, marker: str | None = None) -> None:
        self.page = (path, marker)
        self.visits.append(self.page)


@dataclass
class FakeJob:
    site: FakeSite
    kind: str
    entry: str

    async def open_entry_form(self) -> None:
        routes = {
            f"{self.kind}_entry": self.reuse_entry_form,
            f"{self.kind}_result": self.return_to_entry_form,
        }
        if self.kind == "A":
            routes["landing"] = self.enter_from_service_selection
        if self.kind == "B":
            routes["A_result"] = self.enter_from_service_selection
        await follow_job_route(self.site.checkpoint(), routes)

    async def reuse_entry_form(self) -> None:
        pass

    async def return_to_entry_form(self) -> None:
        self.site.visit("/page-3", self.kind)

    async def enter_from_service_selection(self) -> None:
        self.site.visit(*SERVICE_SELECTION)
        await self.return_to_entry_form()

    async def collect(self) -> str:
        if self.site.checkpoint() != f"{self.kind}_entry":
            raise AssertionError("Wrong job form")
        self.site.visit("/page-4", self.kind)
        return self.entry


class JobWorkflowTests(unittest.IsolatedAsyncioTestCase):
    async def test_mixed_jobs_follow_their_own_routes_in_input_order(self) -> None:
        site = FakeSite()
        jobs = [FakeJob(site, kind, entry) for kind, entry in (
            ("A", "A1"), ("A", "A2"), ("B", "B1"), ("B", "B2")
        )]
        saved = []

        async def save(job, result):
            saved.append((job.entry, result, site.checkpoint(), len(site.visits)))

        await run_jobs(jobs, save)
        self.assertEqual(site.visits, [
            SERVICE_SELECTION, ("/page-3", "A"), ("/page-4", "A"),
            ("/page-3", "A"), ("/page-4", "A"),
            SERVICE_SELECTION, ("/page-3", "B"), ("/page-4", "B"),
            ("/page-3", "B"), ("/page-4", "B"),
        ])
        self.assertEqual(saved, [
            ("A1", "A1", "A_result", 3), ("A2", "A2", "A_result", 5),
            ("B1", "B1", "B_result", 8), ("B2", "B2", "B_result", 10),
        ])

    async def test_same_url_with_wrong_context_does_not_run_a_job(self) -> None:
        site = FakeSite(page=("/page-3", "B"))

        async def save(job, result):
            self.fail("An unsupported route cannot save a result")

        with self.assertRaises(JobRouteError):
            await run_jobs([FakeJob(site, "A", "A1")], save)
        self.assertEqual(site.page, ("/page-3", "B"))
        self.assertEqual(site.visits, [])

    async def test_missing_transition_keeps_the_previous_result_saved_and_page_open(self) -> None:
        site = FakeSite(page=("/page-3", "B"))
        saved = []

        async def save(job, result):
            saved.append(result)

        with self.assertRaises(JobRouteError):
            await run_jobs([FakeJob(site, "B", "B1"), FakeJob(site, "A", "A1")], save)
        self.assertEqual(saved, ["B1"])
        self.assertEqual(site.visits, [("/page-4", "B")])
        self.assertEqual(site.checkpoint(), "B_result")
