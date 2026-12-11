"""Holds the API key so that `repr` and `str` show `<hidden>`.

DeepEval's report, its copies of the metric, and tools that print a traceback's
local variables all show values through `repr` or `str`. Only `reveal()`
returns the key, and the adapter calls it to create the SDK's client.
"""

from typing import NoReturn


class Secret:
    __slots__ = ("_value",)

    def __init__(self, value: str) -> None:
        self._value = value

    def reveal(self) -> str:
        return self._value

    def __repr__(self) -> str:
        return "<hidden>"

    __str__ = __repr__

    def __deepcopy__(self, memo: dict[int, object]) -> "Secret":
        # The key never changes, so a deep copy can share this object. Without
        # this, copy.deepcopy would fall back to pickling and raise below.
        return self

    def __reduce__(self) -> NoReturn:
        # Pickled bytes can be saved to a file or sent to another process, so
        # pickling would copy the key there.
        raise TypeError("The groundline API key can't be pickled.")
