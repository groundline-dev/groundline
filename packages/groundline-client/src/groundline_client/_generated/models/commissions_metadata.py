from __future__ import annotations

from collections.abc import Mapping
from typing import TYPE_CHECKING, Any, TypeVar

from attrs import define as _attrs_define

if TYPE_CHECKING:
    from ..models.commissions_flagging import CommissionsFlagging
    from ..models.usage import Usage


T = TypeVar("T", bound="CommissionsMetadata")


@_attrs_define
class CommissionsMetadata:
    """
    Attributes:
        evaluator (str): The built-in evaluator that ran, whose measured results apply to this run.
        flagging (CommissionsFlagging):
        usage (Usage): The model calls an evaluation made, and what they cost.
        disclaimer (str): What a person relying on this result should know: it helps them review
            the summary, and a summary that isn't flagged can still leave out or misstate
            important facts. It includes the sentence the evaluator's domain profile adds,
            if any. Show it next to the result wherever people read it.
    """

    evaluator: str
    flagging: CommissionsFlagging
    usage: Usage
    disclaimer: str

    def to_dict(self) -> dict[str, Any]:
        evaluator = self.evaluator

        flagging = self.flagging.to_dict()

        usage = self.usage.to_dict()

        disclaimer = self.disclaimer

        field_dict: dict[str, Any] = {}

        field_dict.update(
            {
                "evaluator": evaluator,
                "flagging": flagging,
                "usage": usage,
                "disclaimer": disclaimer,
            }
        )

        return field_dict

    @classmethod
    def from_dict(cls: type[T], src_dict: Mapping[str, Any]) -> T:
        from ..models.commissions_flagging import CommissionsFlagging  # noqa: PLC0415
        from ..models.usage import Usage  # noqa: PLC0415

        d = dict(src_dict)
        evaluator = d.pop("evaluator")

        flagging = CommissionsFlagging.from_dict(d.pop("flagging"))

        usage = Usage.from_dict(d.pop("usage"))

        disclaimer = d.pop("disclaimer")

        commissions_metadata = cls(
            evaluator=evaluator,
            flagging=flagging,
            usage=usage,
            disclaimer=disclaimer,
        )

        return commissions_metadata
