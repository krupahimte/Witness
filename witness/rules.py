"""Read rules.yaml and refuse settings that make no sense."""

import re
from pathlib import Path
from typing import Annotated, Self, get_args

import yaml
from pydantic import Field, model_validator

from witness.schemas import Axis, Contract, NonEmpty, Probability


class AllowRule(Contract):
    """One allowed command shape (decision D42).

    Argument i must fully match argv[i]. Any further arguments must each fully
    match rest; with no rest, extra arguments are refused.
    """

    name: NonEmpty
    argv: list[NonEmpty] = Field(min_length=1)
    rest: NonEmpty | None = None

    @model_validator(mode="after")
    def check_patterns(self) -> Self:
        for pattern in [*self.argv, *([self.rest] if self.rest else [])]:
            try:
                re.compile(pattern)
            except re.error as error:
                raise ValueError(f"rule {self.name}: bad pattern {pattern!r}: {error}")
        return self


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
    # Step 14 (D80): a longer green-to-red window gets no suspects at all.
    attribution_max_commits: int = Field(default=50, ge=1, le=1000)
    # Extra commands for the agent's tools only; Witness's own commands are
    # built in (decision D43). Empty means the agent may run nothing new.
    allowlist: list[AllowRule]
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
