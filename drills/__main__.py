"""Every drill in the folder, one after another: uv run python -m drills"""

import pkgutil
from importlib import import_module

import drills
from drills.lab import run_alone


def step_modules() -> list[str]:
    return sorted(m.name for m in pkgutil.iter_modules(drills.__path__) if m.name.startswith("step_"))


if __name__ == "__main__":
    run_alone(*(import_module(f"drills.{name}").drill for name in step_modules()))
