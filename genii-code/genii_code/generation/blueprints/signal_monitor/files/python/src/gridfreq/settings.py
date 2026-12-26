"""Network constants and alarm thresholds.

The defaults suit a @{nominal} Hz network with the limits noted below. They are starting values:
confirm them against the grid code that applies to you before relying on an alarm.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass


@dataclass(frozen=True)
class Thresholds:
    nominal: float = @{nominal}
    #: Deviation from nominal that operators normally stay within, in Hz.
    operational: float = @{operational}
    #: Deviation that breaches the statutory limit, in Hz.
    statutory: float = @{statutory}
    #: Rate of change that is worth recording, and that endangers loss-of-mains relays, in Hz/s.
    rocof_warning: float = @{rocof_warning}
    rocof_critical: float = @{rocof_critical}
    #: Length of the window over which the rate of change is measured, in seconds.
    rocof_window: float = 0.5
    #: Band searched for electromechanical oscillations, in Hz, and the smallest amplitude reported.
    oscillation_band: tuple[float, float] = (0.1, 2.0)
    oscillation_amplitude: float = 0.01
    #: Readings further than this fraction from nominal are treated as measurement errors.
    plausible: float = 0.1

    def as_dict(self) -> dict:
        return asdict(self)
