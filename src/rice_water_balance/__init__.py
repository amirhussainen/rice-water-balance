"""Rice field water-balance and irrigation advice (FAO-56 + AWD + sensors)."""

from .core import DayInput, DayResult, FieldConfig, Simulation, observed_depletion_mm, simulate

__all__ = [
    "DayInput",
    "DayResult",
    "FieldConfig",
    "Simulation",
    "observed_depletion_mm",
    "simulate",
]
__version__ = "0.1.0"
