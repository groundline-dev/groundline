from __future__ import annotations

from collections.abc import Mapping
from typing import Any, TypeVar

from attrs import define as _attrs_define

from ..models.commissions_request_evaluator import CommissionsRequestEvaluator
from ..types import UNSET, Unset

T = TypeVar("T", bound="CommissionsRequest")


@_attrs_define
class CommissionsRequest:
    """
    Attributes:
        source (str): The original material, such as a consultation transcript.
        summary (str): The AI-written summary to evaluate, such as a clinical note.
        evaluator (CommissionsRequestEvaluator | Unset): Which built-in evaluator to run.

            `commission_quick` (the default): Quick commission evaluator (one Haiku call that lists the unsupported or
            contradicted claims, refute off, flagging). Measured on 172 held-out commission pairs: 151 caught, 1/110 clean
            notes flagged, about $0.001 per note. It passed its pre-registered test.

            `commission_reverse_lean`: Lean commission evaluator (Opus claims, one Opus support assessment, Opus refute,
            flagging). Measured on 172 commission pairs: 166 caught, 0/110 clean notes flagged, about $0.14 per note. It
            matched the quick evaluator's catches, but failed both of its pre-registered tests, a paired-score margin less
            than two pairs wide and a false-alarm limit, so it isn't confirmed to that standard.
    """

    source: str
    summary: str
    evaluator: CommissionsRequestEvaluator | Unset = UNSET

    def to_dict(self) -> dict[str, Any]:
        source = self.source

        summary = self.summary

        evaluator: str | Unset = UNSET
        if not isinstance(self.evaluator, Unset):
            evaluator = self.evaluator.value

        field_dict: dict[str, Any] = {}

        field_dict.update(
            {
                "source": source,
                "summary": summary,
            }
        )
        if evaluator is not UNSET:
            field_dict["evaluator"] = evaluator

        return field_dict

    @classmethod
    def from_dict(cls: type[T], src_dict: Mapping[str, Any]) -> T:
        d = dict(src_dict)
        source = d.pop("source")

        summary = d.pop("summary")

        _evaluator = d.pop("evaluator", UNSET)
        evaluator: CommissionsRequestEvaluator | Unset
        if isinstance(_evaluator, Unset):
            evaluator = UNSET
        else:
            evaluator = CommissionsRequestEvaluator(_evaluator)

        commissions_request = cls(
            source=source,
            summary=summary,
            evaluator=evaluator,
        )

        return commissions_request
