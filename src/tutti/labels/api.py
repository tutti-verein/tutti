# SPDX-License-Identifier: AGPL-3.0-or-later
"""JSON route listing the label formats, so the app can offer the same choice as the web page.

Modules have their own routes that produce the PDF (``POST /api/v1/g/{slug}/scores/labels``);
they all take a ``layout`` key from this list.
"""

from fastapi import APIRouter
from pydantic import BaseModel, Field

from tutti.access import ApiUser
from tutti.labels.layouts import DEFAULT_LAYOUT, LAYOUTS
from tutti.labels.render import MAX_LABELS

router = APIRouter(prefix="/api/v1/labels", tags=["labels"])


class LayoutOut(BaseModel):
    """One label format."""

    key: str = Field(description="Value for layout, e.g. a4-3x8")
    label: str = Field(description="German name")
    label_width_mm: float
    label_height_mm: float
    per_page: int = Field(description="Labels per page; the start position lies from 1 to this")
    sheet: bool = Field(description="A sheet of several labels (true) or a label printer (false)")


class LayoutsOut(BaseModel):
    """The label formats of the installation."""

    items: list[LayoutOut]
    default: str = Field(description="Key used without layout")
    max_labels: int = Field(description="Most labels in one PDF")


@router.get("/layouts")
def list_layouts(user: ApiUser) -> LayoutsOut:
    """Lists the label formats.

    :param user: User of the Bearer token; the list holds nothing about groups.
    :return: The formats.
    """
    del user
    return LayoutsOut(
        items=[
            LayoutOut(
                key=layout.key,
                label=str(layout.label),
                label_width_mm=layout.label_width,
                label_height_mm=layout.label_height,
                per_page=layout.per_page,
                sheet=layout.is_sheet,
            )
            for layout in LAYOUTS.values()
        ],
        default=DEFAULT_LAYOUT,
        max_labels=MAX_LABELS,
    )
