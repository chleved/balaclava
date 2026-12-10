import logging
from pathlib import Path
from stat import S_ISREG

logger = logging.getLogger(__name__)


def check_readable_file(path: Path) -> bool:
    """Check that the selected path is a readable file before format validation."""
    logger.debug("Checking selected input file")
    try:
        if not S_ISREG(path.stat().st_mode):
            logger.warning("Selected input is not a regular file")
            return False
        with path.open("rb"):
            logger.info("Selected input is readable; format and entry count are pending")
    except OSError as error:
        logger.warning(
            "Could not read the selected input (%s, errno=%s)",
            type(error).__name__,
            error.errno,
        )
        return False
    return True
