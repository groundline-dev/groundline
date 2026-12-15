from __future__ import annotations

from collections.abc import Mapping
from typing import Any, TypeVar

from attrs import define as _attrs_define

T = TypeVar("T", bound="OmissionsFlagging")


@_attrs_define
class OmissionsFlagging:
    """
    Attributes:
        highest_critical_confidence (float): The highest omission confidence among critical facts still flagged, with
            partials at half weight; 0 if there are none.
        threshold_for_flagging (float): The highest critical confidence at or above which the summary is flagged.
    """

    highest_critical_confidence: float
    threshold_for_flagging: float

    def to_dict(self) -> dict[str, Any]:
        highest_critical_confidence = self.highest_critical_confidence

        threshold_for_flagging = self.threshold_for_flagging

        field_dict: dict[str, Any] = {}

        field_dict.update(
            {
                "highest_critical_confidence": highest_critical_confidence,
                "threshold_for_flagging": threshold_for_flagging,
            }
        )

        return field_dict

    @classmethod
    def from_dict(cls: type[T], src_dict: Mapping[str, Any]) -> T:
        d = dict(src_dict)
        highest_critical_confidence = d.pop("highest_critical_confidence")

        threshold_for_flagging = d.pop("threshold_for_flagging")

        omissions_flagging = cls(
            highest_critical_confidence=highest_critical_confidence,
            threshold_for_flagging=threshold_for_flagging,
        )

        return omissions_flagging
