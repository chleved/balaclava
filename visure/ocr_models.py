import hashlib
import logging
import os
from dataclasses import dataclass
from pathlib import Path
from tempfile import NamedTemporaryFile
from typing import BinaryIO
from urllib.parse import urlsplit
from urllib.request import urlopen

from PySide6.QtCore import QThread, Signal

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class OcrModel:
    name: str
    filename: str
    sha256: str
    url: str = ""
    url_variable: str = ""


OCR_MODELS = (
    OcrModel(
        name="SVTRv2",
        filename="ch_svtrv2_rec.onnx",
        sha256="3fadaeecebd49d4df4f96155875be393e66161befc26258d3e62ee9968efd648",
        url="https://github.com/GreatV/oar-ocr/releases/download/v0.3.0/ch_svtrv2_rec.onnx",
    ),
    OcrModel(
        name="PARSeq (non-autoregressive)",
        filename="parseq-nar.onnx",
        sha256="e2640f0239d6aec8232478235bad1a41bc6f6711b03898ec32d49a8aaa51437c",
        url_variable="VISURE_PARSEQ_NAR_URL",
    ),
    OcrModel(
        name="PARSeq (autoregressive)",
        filename="parseq-ar.onnx",
        sha256="43a9096957e75b1c44078d7d5889c8f3bee8a9232a8c2fc7e68e7e099b49e3bc",
        url_variable="VISURE_PARSEQ_AR_URL",
    ),
)


class ModelLoader(QThread):
    status = Signal(str)
    loaded = Signal(object)
    failed = Signal(str)

    def __init__(self, model: OcrModel, cache: Path, local_models: Path) -> None:
        super().__init__()
        self.model = model
        self.cache = cache
        self.local_models = local_models

    def run(self) -> None:
        try:
            path = self._find_model()
            if self.isInterruptionRequested():
                return
            self.status.emit("Loading")
            logger.info("Loading %s with ONNX Runtime on CPU", self.model.name)
            import onnxruntime as ort

            options = ort.SessionOptions()
            options.intra_op_num_threads = 2
            session = ort.InferenceSession(str(path), options, providers=["CPUExecutionProvider"])
            if not self.isInterruptionRequested():
                logger.info("%s ready on the CPU", self.model.name)
                self.loaded.emit(session)
        except Exception as error:
            if self.isInterruptionRequested():
                logger.info("%s loading interrupted", self.model.name)
                return
            # HTTP errors can include the full URL, including signed query parameters.
            if isinstance(error, ModelFileError):
                message = str(error)
            else:
                message = f"Load failed ({type(error).__name__})"
            logger.error("%s: %s", self.model.name, message)
            self.failed.emit(message)

    def _find_model(self) -> Path:
        self.status.emit("Checking files")
        for folder in (self.cache, self.local_models):
            candidate = folder / self.model.filename
            if not candidate.is_file():
                continue
            logger.debug("Checking SHA-256 for %s at %s", self.model.name, candidate)
            with candidate.open("rb") as file:
                if hashlib.file_digest(file, "sha256").hexdigest() == self.model.sha256:
                    return candidate
            logger.warning("Ignoring %s file with incorrect SHA-256 at %s", self.model.name, candidate)

        url = self.model.url
        if self.model.url_variable:
            url = os.environ.get(self.model.url_variable, url)
        if not url:
            raise ModelFileError("Download URL pending")
        if urlsplit(url).scheme != "https":
            raise ModelFileError("Model download requires an HTTPS URL")
        return self._download(url)

    def _download(self, url: str) -> Path:
        self.cache.mkdir(parents=True, exist_ok=True)
        destination = self.cache / self.model.filename
        temporary_path = None
        self.status.emit("Downloading")
        logger.info("Downloading %s from %s", self.model.name, urlsplit(url).hostname)
        try:
            with urlopen(url, timeout=10) as response:
                if urlsplit(response.geturl()).scheme != "https":
                    raise ModelFileError("Model download redirected away from HTTPS")
                with NamedTemporaryFile(dir=self.cache, suffix=".part", delete=False) as file:
                    temporary_path = Path(file.name)
                    checksum = self._copy_model(response, file)
            if checksum != self.model.sha256:
                raise ModelFileError("Model checksum failed")
            temporary_path.replace(destination)
            logger.info("Verified and cached %s at %s", self.model.name, destination)
            return destination
        finally:
            if temporary_path is not None:
                temporary_path.unlink(missing_ok=True)

    def _copy_model(self, response: BinaryIO, file: BinaryIO) -> str:
        checksum = hashlib.sha256()
        for chunk in iter(lambda: response.read1(256 * 1024), b""):
            if self.isInterruptionRequested():
                raise ModelFileError("Download interrupted")
            file.write(chunk)
            checksum.update(chunk)
        return checksum.hexdigest()


class ModelFileError(RuntimeError):
    """An error that can be shown without revealing the download URL."""
