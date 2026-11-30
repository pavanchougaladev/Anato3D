"""Validation report assembly (validation plan section 9).

Builds a JSON report covering dataset, split, pipeline, geometry, segmenta-
tion, mesh, performance, limitations and conclusion sections with only
measured values — no invented or assumed results.
"""

from __future__ import annotations

import platform
import sys
from dataclasses import dataclass, field
from datetime import datetime, timezone

from backend.config import PIPELINE_VERSION


@dataclass
class ValidationReport:
    """Structured validation report for one validation run."""

    dataset: dict = field(default_factory=dict)
    split: dict = field(default_factory=dict)
    pipeline: dict = field(default_factory=dict)
    geometry: dict = field(default_factory=dict)
    segmentation: dict = field(default_factory=dict)
    mesh: dict = field(default_factory=dict)
    performance: dict = field(default_factory=dict)
    limitations: list[str] = field(default_factory=list)
    measured: bool = False

    def finalize(self) -> dict:
        """Render the report dict with runtime/machine details recorded."""
        return {
            "generated_at": datetime.now(timezone.utc).isoformat(),
            "pipeline_version": PIPELINE_VERSION,
            "dataset": self.dataset,
            "split": self.split,
            "pipeline": self.pipeline,
            "geometry": self.geometry,
            "segmentation": self.segmentation,
            "mesh": self.mesh,
            "performance": self.performance,
            "limitations": self.limitations,
            "conclusion": {
                "statement": (
                    "This report contains only measured metrics. Where a section is "
                    "empty, the corresponding evaluation was not executed and no "
                    "result is claimed."
                ),
                "measured": self.measured,
                "safety_notice": (
                    "Anato3D is a research/education prototype; clinical use requires "
                    "separate validation, governance and regulatory review (PRD section 10)."
                ),
            },
            "machine": {
                "python": sys.version.split()[0],
                "platform": platform.platform(),
                "processor": platform.processor() or "unknown",
            },
        }


def runtime_environment() -> dict:
    """Capture the software/hardware context for reproducibility (FR-11)."""
    versions: dict[str, str] = {}
    for name in ("numpy", "scipy", "skimage", "pydicom", "fastapi", "pydantic", "torch"):
        try:
            module = __import__(name)
            versions[name] = getattr(module, "__version__", "unknown")
        except ImportError:
            versions[name] = "not installed"
    return {
        "python": sys.version.split()[0],
        "platform": platform.platform(),
        "libraries": versions,
        "pipeline_version": PIPELINE_VERSION,
    }
