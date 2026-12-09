# Thresholds belong to the evaluator configuration they were calibrated on

The alarm thresholds (strict 0.90, moderate 0.425) were fixed in advance on calibration data for the all-Opus evaluator configuration, and only mean something for it. A numeric `--threshold 0.9` option would have been the obvious design. Instead, thresholds are named levels saved in the evaluator configuration, and the CLI picks a level by name. A run counts as the built-in evaluator only if its configuration and profile match one exactly, apart from the chosen level. If a modified configuration reuses a built-in evaluator's thresholds, the run warns that they weren't calibrated for it. A different configuration needs its own calibrated levels before its flags mean anything.

Update: the CLI and API no longer let callers choose a level, and each built-in evaluator has one until thresholds become configurable. A custom evaluator configuration can still name its own level.

Superseded in part by [ADR 0027](0027-threshold-for-flagging-is-one-number.md): there are no named levels. The rest stands: a threshold belongs to the evaluator configuration it was calibrated on.
