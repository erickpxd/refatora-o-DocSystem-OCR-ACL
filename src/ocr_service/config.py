"""Configurações do OCR Service via variáveis de ambiente (12-Factor App)."""

from __future__ import annotations

import math
import os
from dataclasses import dataclass
from dataclasses import field
from pathlib import Path

from ocr_service.preprocess import DEFAULT_RENDER_DPI
from ocr_service.preprocess import SUPPORTED_PSM
from ocr_service.preprocess import QualityConfig

DEFAULT_MAX_UPLOAD_BYTES = 15 * 1024 * 1024  # 15 MiB
DEFAULT_MAX_PAGES = 50

# Rate limiting (see ocr_service/ratelimit.py). The budgets are PER WORKER PROCESS
# (the image runs uvicorn with 2), so the service-wide ceiling is up to that many
# times higher. Sized to stop a runaway loop or a leaked token, not to throttle
# the monolith's normal import traffic.
DEFAULT_RATE_LIMIT_WINDOW_SECONDS = 60
DEFAULT_RATE_LIMIT_TOKEN_REQUESTS = 120
DEFAULT_RATE_LIMIT_IP_REQUESTS = 240


# Pages of one document OCR-ed at the same time: bounded, however many CPUs there are.
MAX_AUTO_PAGE_PARALLELISM = 8
MAX_PAGE_PARALLELISM = 32


def _cgroup_cpu_quota() -> float | None:
    """The CPU limit of this container in CPUs (``--cpus 2`` is 2.0), or None if unlimited."""
    try:  # cgroup v2: "<quota> <period>", or "max <period>" when unlimited
        quota, period = Path("/sys/fs/cgroup/cpu.max").read_text().split()[:2]
        return None if quota == "max" else int(quota) / int(period)
    except (OSError, ValueError):
        pass
    try:  # cgroup v1
        base = Path("/sys/fs/cgroup/cpu")
        quota_us = int((base / "cpu.cfs_quota_us").read_text())
        period_us = int((base / "cpu.cfs_period_us").read_text())
        return None if quota_us < 0 else quota_us / period_us
    except (OSError, ValueError, ZeroDivisionError):
        return None


def available_cpus() -> int:
    """CPUs this process may really use: the CPU affinity, lowered to the container's quota.

    ``os.cpu_count()`` reports the host's cores even inside a container limited to two of
    them (``docker run --cpus 2``), which is what made Tesseract start 16 threads on 2 CPUs.
    """
    try:
        count = len(os.sched_getaffinity(0))
    except AttributeError:  # not on Linux
        count = os.cpu_count() or 1
    quota = _cgroup_cpu_quota()
    if quota is not None:
        count = min(count, max(1, math.ceil(quota)))
    return max(1, count)


def page_parallelism_from_env() -> int:
    """``OCR_PAGE_PARALLELISM``: pages of one document read at once; unset or 0 is automatic.

    Automatic follows the CPUs the container may use (see :func:`available_cpus`), up to
    :data:`MAX_AUTO_PAGE_PARALLELISM`. ``1`` reads the pages one after the other, as before.
    """
    raw = os.getenv("OCR_PAGE_PARALLELISM", "").strip()
    value = int(raw) if raw else 0
    if not 0 <= value <= MAX_PAGE_PARALLELISM:
        raise ValueError(
            f"OCR_PAGE_PARALLELISM must be between 0 (automatic) and {MAX_PAGE_PARALLELISM}, "
            f"got {value}"
        )
    return value or min(available_cpus(), MAX_AUTO_PAGE_PARALLELISM)


def _as_int(value: str | None, default: int) -> int:
    if not value or not value.strip():
        return default
    return int(value.strip())


def _as_positive_int(name: str, default: int) -> int:
    value = _as_int(os.getenv(name), default)
    if value < 1:
        raise ValueError(f"{name} must be a positive integer, got {value}")
    return value


def _as_bool(name: str, default: bool) -> bool:
    raw = os.getenv(name, "").strip().lower()
    if not raw:
        return default
    if raw in {"1", "true", "yes", "on"}:
        return True
    if raw in {"0", "false", "no", "off"}:
        return False
    raise ValueError(f"{name} must be true or false, got {raw!r}")


def _as_dpi(name: str, default: int, *, allow_off: bool = False) -> int:
    value = _as_int(os.getenv(name), default)
    if allow_off and value == 0:
        return 0
    if not 72 <= value <= 600:
        off = " (or 0 to turn it off)" if allow_off else ""
        raise ValueError(f"{name} must be between 72 and 600{off}, got {value}")
    return value


def _as_psm(name: str) -> int | None:
    raw = os.getenv(name, "").strip()
    if not raw:
        return None
    value = int(raw)
    if value not in SUPPORTED_PSM:
        raise ValueError(f"{name} must be one of {sorted(SUPPORTED_PSM)}, got {value}")
    return value


def quality_from_env() -> QualityConfig:
    """Output-quality flags. Unset means the pre-preprocessing behaviour."""
    return QualityConfig(
        render_dpi=_as_dpi("OCR_PDF_RENDER_DPI", DEFAULT_RENDER_DPI),
        target_dpi=_as_dpi("OCR_PREPROCESS_TARGET_DPI", 0, allow_off=True),
        grayscale=_as_bool("OCR_PREPROCESS_GRAYSCALE", False),
        denoise=_as_bool("OCR_PREPROCESS_DENOISE", False),
        binarize=_as_bool("OCR_PREPROCESS_BINARIZE", False),
        deskew=_as_bool("OCR_PREPROCESS_DESKEW", False),
        preserve_layout=_as_bool("OCR_TEXT_LAYOUT", False),
        psm=_as_psm("OCR_TESSERACT_PSM"),
    )


@dataclass(frozen=True, slots=True)
class Settings:
    api_token: str
    host: str = "0.0.0.0"
    port: int = 8001
    default_language: str = "por"
    available_languages: str = "por,eng"
    max_upload_bytes: int = DEFAULT_MAX_UPLOAD_BYTES
    max_pages: int = DEFAULT_MAX_PAGES
    tesseract_timeout_seconds: int = 30
    log_level: str = "INFO"
    rate_limit_enabled: bool = True
    rate_limit_window_seconds: int = DEFAULT_RATE_LIMIT_WINDOW_SECONDS
    rate_limit_token_requests: int = DEFAULT_RATE_LIMIT_TOKEN_REQUESTS
    rate_limit_ip_requests: int = DEFAULT_RATE_LIMIT_IP_REQUESTS
    quality: QualityConfig = field(default_factory=QualityConfig)
    page_parallelism: int = 1
    worker_concurrency: int = 1

    @property
    def api_tokens(self) -> tuple[str, ...]:
        """Accepted secrets: ``OCR_SERVICE_TOKEN`` may list several, comma-separated.

        A secret must not contain a comma or whitespace (``openssl rand -hex 32``
        is safe). Several values are the dual-accept window of a rotation.
        """
        return tuple(
            token for token in (part.strip() for part in self.api_token.split(",")) if token
        )

    @classmethod
    def from_env(cls) -> Settings:
        return cls(
            api_token=os.getenv("OCR_SERVICE_TOKEN", ""),
            host=os.getenv("OCR_SERVICE_HOST", "0.0.0.0"),
            port=_as_int(os.getenv("OCR_SERVICE_PORT"), 8001),
            default_language=os.getenv("OCR_SERVICE_DEFAULT_LANGUAGE", "por"),
            available_languages=os.getenv("OCR_SERVICE_AVAILABLE_LANGUAGES", "por,eng"),
            max_upload_bytes=_as_int(
                os.getenv("OCR_SERVICE_MAX_UPLOAD_BYTES"), DEFAULT_MAX_UPLOAD_BYTES
            ),
            max_pages=_as_int(os.getenv("OCR_SERVICE_MAX_PAGES"), DEFAULT_MAX_PAGES),
            tesseract_timeout_seconds=_as_int(os.getenv("OCR_SERVICE_TIMEOUT_SECONDS"), 30),
            log_level=os.getenv("OCR_SERVICE_LOG_LEVEL", "INFO").upper(),
            rate_limit_enabled=_as_bool("OCR_RATE_LIMIT_ENABLED", True),
            rate_limit_window_seconds=_as_positive_int(
                "OCR_RATE_LIMIT_WINDOW_SECONDS", DEFAULT_RATE_LIMIT_WINDOW_SECONDS
            ),
            rate_limit_token_requests=_as_positive_int(
                "OCR_RATE_LIMIT_TOKEN_REQUESTS", DEFAULT_RATE_LIMIT_TOKEN_REQUESTS
            ),
            rate_limit_ip_requests=_as_positive_int(
                "OCR_RATE_LIMIT_IP_REQUESTS", DEFAULT_RATE_LIMIT_IP_REQUESTS
            ),
            quality=quality_from_env(),
            page_parallelism=page_parallelism_from_env(),
            worker_concurrency=_as_positive_int("OCR_WORKER_CONCURRENCY", 1),
        )
