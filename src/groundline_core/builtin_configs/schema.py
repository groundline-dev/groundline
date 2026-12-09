"""The JSON schema editors use to validate evaluator configurations.

Each built-in configuration's first line points editors at it:

    # yaml-language-server: $schema=evaluator_config.schema.json

A configuration elsewhere can point at the copy on GitHub. The schema is generated from
the built-in implementations' settings models. After adding an implementation
or changing its settings, regenerate it with:

    uv run python -m groundline_core.builtin_configs.schema
"""

import json
from pathlib import Path
from typing import Any

from groundline_core._core.config import evaluator_config_json_schema
from groundline_core._evaluators.builtin import default_registry

SCHEMA_PATH = Path(__file__).parent / "evaluator_config.schema.json"


def config_schema() -> dict[str, Any]:
    return {
        "$schema": "https://json-schema.org/draft/2020-12/schema",
        **evaluator_config_json_schema(default_registry()),
    }


if __name__ == "__main__":
    SCHEMA_PATH.write_text(json.dumps(config_schema(), indent=2) + "\n")
    print(f"wrote {SCHEMA_PATH}")
