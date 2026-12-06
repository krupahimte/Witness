"""Read rules.yaml and refuse settings that make no sense."""

from pathlib import Path
from typing import Annotated, Self, get_args

import yaml
from pydantic import Field, model_validator

from witness.schemas import Axis, Contract, NonEmpty, Probability


class Rules(Contract):
    rerun_budget: int = Field(ge=1, le=100)
    stop_after_failures: int = Field(ge=1)
    axis_order: list[Axis]
    axis_runs: dict[Axis, Annotated[int, Field(ge=0)]]
    control_runs: int = Field(ge=0, le=20)  # runs on the last good commit
    # Most runs on the last good commit looking for the same failure, which a
    # flake needs (D47, D48). 0 means no test is ever called a flake.
    flake_control_runs: int = Field(ge=0, le=20)
    quarantine_expiry_days: int = Field(ge=1)
    allowlist: list[NonEmpty]
    decide_threshold: Probability | None
    models: dict[NonEmpty, NonEmpty] = Field(default_factory=dict)  # Person B

    @model_validator(mode="after")
    def check_axes(self) -> Self:
        every_axis = sorted(get_args(Axis))
        if sorted(self.axis_order) != every_axis:
            raise ValueError("axis_order must list each axis exactly once")
        if sorted(self.axis_runs) != every_axis:
            raise ValueError("axis_runs must give a number for each axis")
        if not any(self.axis_runs.values()):
            raise ValueError("axis_runs must allow at least one run")
        return self


def load_rules(path: Path) -> Rules:
    return Rules.model_validate(yaml.safe_load(path.read_text(encoding="utf-8")))
