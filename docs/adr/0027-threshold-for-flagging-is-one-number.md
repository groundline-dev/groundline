# The threshold for flagging is one number

ADR 0004 saved thresholds as named levels in the evaluator configuration, so that a caller could pick one by name. Callers can't choose a level any more and each built-in evaluator had only one, so the flagging step now saves a single number, `threshold_for_flagging`. It still only means something for the evaluator configuration it was calibrated on, and changing it means the run no longer matches a built-in evaluator.
