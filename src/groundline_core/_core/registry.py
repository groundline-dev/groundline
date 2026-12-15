"""The registry: which steps exist, their output types, and their techniques.

Every technique of a step must produce that step's output type. That's
what makes techniques interchangeable: later stages read the output the
same way, whichever technique produced it.
"""

from pydantic import BaseModel

from groundline_core._core.technique import Technique


class Registry:
    def __init__(self) -> None:
        self._steps: dict[str, type[BaseModel]] = {}
        self._techniques: dict[str, type[Technique]] = {}

    def define_step(self, step: str, output_type: type[BaseModel]) -> None:
        if step in self._steps:
            raise ValueError(f"step '{step}' is already defined")
        self._steps[step] = output_type

    def register[T: type[Technique]](self, technique: T) -> T:
        """Add a technique. Returns it, so this also works as a decorator."""
        name = getattr(technique, "name", None)
        step = getattr(technique, "step", None)
        if not name or not step:
            raise ValueError(f"{technique.__name__} must set `name` and `step`")
        if step not in self._steps:
            raise ValueError(f"{name}: step '{step}' is not defined")
        if name in self._techniques:
            raise ValueError(f"technique '{name}' is already registered")
        self._techniques[name] = technique
        return technique

    def technique(self, name: str) -> type[Technique] | None:
        return self._techniques.get(name)

    def steps(self) -> list[str]:
        return list(self._steps)

    def output_type(self, step: str) -> type[BaseModel]:
        return self._steps[step]

    def techniques(self, step: str | None = None) -> list[str]:
        """Technique names, optionally only those for one step."""
        return [
            name
            for name, technique in self._techniques.items()
            if step is None or technique.step == step
        ]
