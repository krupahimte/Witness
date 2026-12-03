"""The five ways to rerun a test. Each changes one thing compared with 'repeat'."""

from dataclasses import dataclass, field

from witness.schemas import Axis

TIMEZONES = ("UTC", "Asia/Kolkata", "America/New_York")
LOCALE = "C.UTF-8"

# These need neighbouring tests to mean anything, so they run the target's file.
# Never more than that one file.
WHOLE_FILE: frozenset[Axis] = frozenset({"isolation", "shuffled_order", "xdist"})
REQUIRED_PLUGIN: dict[Axis, str] = {
    "shuffled_order": "pytest-randomly",
    "xdist": "pytest-xdist",
}


@dataclass(frozen=True)
class AxisRun:
    axis: Axis
    seed: int | None = None
    workers: int = 1
    env: dict[str, str] = field(default_factory=dict)

    def pytest_args(self, test_id: str) -> list[str]:
        args = []
        if plugin := REQUIRED_PLUGIN.get(self.axis):
            # Makes pytest refuse to start, naming the plugin, if it is missing.
            args += ["-o", f"required_plugins={plugin}"]
        if self.axis == "shuffled_order":
            # Change the order only; leave random numbers random.
            args += [f"--randomly-seed={self.seed}", "--randomly-dont-reset-seed"]
        else:
            args += ["-p", "no:randomly"]
        if self.axis == "xdist":
            args += ["-n", str(self.workers), "--dist", "load"]
        target = test_id.partition("::")[0] if self.axis in WHOLE_FILE else test_id
        return [*args, target]


def repeat() -> AxisRun:
    return AxisRun("repeat")


def isolation() -> AxisRun:
    """The whole file in normal order; compare with repeat, which runs alone."""
    return AxisRun("isolation")


def shuffled(seed: int) -> AxisRun:
    if not 0 <= seed < 2**32:
        raise ValueError(f"seed out of range: {seed}")
    return AxisRun("shuffled_order", seed=seed)


def parallel(workers: int) -> AxisRun:
    if workers not in (2, 4):
        raise ValueError(f"workers must be 2 or 4: {workers}")
    return AxisRun("xdist", workers=workers)


def environment(timezone: str) -> AxisRun:
    return AxisRun("environment", env={"TZ": timezone, "LC_ALL": LOCALE})
