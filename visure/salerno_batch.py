import asyncio
import logging
import re
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from tempfile import NamedTemporaryFile
from typing import Protocol

from .classamento_pdf import ClassamentoResult, read_classamento_pdf
from .classamento_workbook import ClassamentoWorkbook, Parcel, write_classamento_workbook
from .job_workflow import run_jobs
from .salerno_job import SalernoBrowser, SalernoEntry, prepare_salerno_job, submit_salerno_entry
from .sister import SisterCheckError, SisterState
from .sister_request import (
    InoltraUnavailable,
    SisterRequestBrowser,
    download_visura_pdf,
    prepare_visura_preview,
    submit_visura_request,
)

logger = logging.getLogger(__name__)
Progress = Callable[[str, str], None]


class SalernoBatchBrowser(SalernoBrowser, SisterRequestBrowser, Protocol):
    pass


@dataclass(frozen=True)
class SalernoBatch:
    workbook: ClassamentoWorkbook
    destination: Path

    def __post_init__(self) -> None:
        source, destination = self.workbook.source, self.destination
        if destination.suffix.lower() != ".xlsx":
            raise ValueError("Choose an .xlsx file for the output.")
        if destination.resolve() == source.resolve() or (destination.exists() and destination.samefile(source)):
            raise ValueError("Choose an output file separate from the input workbook.")

    @property
    def pdf_folder(self) -> Path:
        return self.destination.parent / "VISURE_PDF"


@dataclass
class SalernoQueuedJob:
    browser: SalernoBatchBrowser
    parcel: Parcel
    pdf_folder: Path
    saved_requests: set[str]
    progress: Progress
    position: str
    request_id: str | None = None

    @property
    def receipt(self) -> Path:
        return self.pdf_folder / f"{self.parcel.codice}-{self.parcel.foglio}-{self.parcel.particella}.request"

    def _read_receipt(self) -> str | None:
        try:
            request_id = self.receipt.read_text(encoding="utf-8").strip()
        except FileNotFoundError:
            return None
        if not re.fullmatch(r"[0-9]+", request_id):
            raise SisterCheckError("A previous submission is uncertain. Check Sister's Richieste before retrying.")
        return request_id

    def _record_request_id(self, request_id: str) -> None:
        temporary = None
        try:
            with NamedTemporaryFile(dir=self.pdf_folder, mode="w", encoding="utf-8", delete=False) as file:
                temporary = Path(file.name)
                file.write(request_id)
            temporary.replace(self.receipt)
        finally:
            if temporary is not None:
                temporary.unlink(missing_ok=True)

    def _pdf_path(self, request_id: str) -> Path:
        return self.pdf_folder / f"DOC_{request_id}.pdf"

    async def _read_pdf(self, pdf_path: Path) -> ClassamentoResult:
        self.progress("classamento_pdf", f"Reading PDF data for job {self.position}")
        return await asyncio.to_thread(read_classamento_pdf, pdf_path, self.parcel)

    async def load_archived_result(self) -> ClassamentoResult | None:
        self.request_id = self._read_receipt()
        if self.request_id is None:
            return None
        pdf_path = self._pdf_path(self.request_id)
        if not pdf_path.is_file():
            return None
        logger.info("step=10 phase=classamento_pdf action=resume_archived_pdf")
        return await self._read_pdf(pdf_path)

    async def open_entry_form(self) -> None:
        self.progress("salerno_job_setup", f"Preparing Salerno job {self.position}")
        self.request_id = self._read_receipt()
        if self.request_id is not None:
            logger.info("phase=salerno_job_setup action=resume_recorded_request")
            return
        if await prepare_salerno_job(self.browser, self.saved_requests) is SisterState.MANUAL_ACTION:
            self.progress("sister_step_4_1", f"Visure access needs attention for job {self.position}")
            raise SisterCheckError("Resolve the prompt or sign in again in Chrome, then click Verify Log In.")

    async def collect(self) -> ClassamentoResult:
        if self.request_id is None:
            self.progress("salerno_entry", f"Entering parcel for job {self.position}")
            entry = SalernoEntry(self.parcel.comune, str(self.parcel.foglio), str(self.parcel.particella))
            await submit_salerno_entry(self.browser, entry)
            self.progress("visura_preview", f"Checking the Sister preview for job {self.position}")
            await prepare_visura_preview(self.browser, self.parcel)
            self.pdf_folder.mkdir(parents=True, exist_ok=True)
            try:
                self.receipt.touch(exist_ok=False)
            except FileExistsError as error:
                raise SisterCheckError("This parcel already has a request record. Check Sister's Richieste.") from error
            try:
                self.request_id = await submit_visura_request(self.browser)
            except InoltraUnavailable:
                self.receipt.unlink()
                raise
            self._record_request_id(self.request_id)

        pdf_path = self._pdf_path(self.request_id)
        self.progress("visura_pdf", f"Checking the Sister PDF for job {self.position}")
        if not pdf_path.is_file():
            await download_visura_pdf(self.browser, self.request_id, pdf_path)

        return await self._read_pdf(pdf_path)


async def run_salerno_batch(browser: SalernoBatchBrowser, batch: SalernoBatch, progress: Progress) -> int:
    results: dict[Parcel, ClassamentoResult] = {}
    saved_requests: set[str] = set()
    total = len(batch.workbook.parcels)
    jobs = [
        SalernoQueuedJob(browser, parcel, batch.pdf_folder, saved_requests, progress, f"{index}/{total}")
        for index, parcel in enumerate(batch.workbook.parcels, start=1)
    ]

    async def save(job: SalernoQueuedJob, result: ClassamentoResult) -> None:
        progress("classamento_excel", f"Saving Excel results for job {job.position}")
        results[job.parcel] = result
        logger.info("step=10 phase=classamento_excel action=write jobs_completed=%d", len(results))
        await asyncio.to_thread(write_classamento_workbook, batch.workbook, results, batch.destination)
        if job.request_id is not None:
            saved_requests.add(job.request_id)

    for job in jobs:
        result = await job.load_archived_result()
        if result is not None:
            results[job.parcel] = result
            if job.request_id is not None:
                saved_requests.add(job.request_id)
    if results:
        progress("classamento_excel", f"Saving {len(results)} previously verified results")
        await asyncio.to_thread(write_classamento_workbook, batch.workbook, results, batch.destination)

    await run_jobs((job for job in jobs if job.parcel not in results), save)
    return len(results)
