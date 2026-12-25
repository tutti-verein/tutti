# SPDX-License-Identifier: AGPL-3.0-or-later
"""Label formats: common A4 sheets and rolls of label printers.

Measures in millimetres. A sheet has columns and rows with margins and gaps as the manufacturers
print them on the box; a roll is a page per label. The keys go into URLs and the API, so they
never change; new formats get new keys.
"""

from dataclasses import dataclass
from typing import Annotated

from tutti.api.models import Shown
from tutti.i18n import _l

# Size of an A4 page in millimetres
A4_WIDTH = 210.0
A4_HEIGHT = 297.0


@dataclass(frozen=True)
class LabelLayout:
    """One label format.

    :param key: Stable key for URLs and API (``a4-3x8``).
    :param label: German name in the form.
    :param label_width: Width of one label in mm.
    :param label_height: Height of one label in mm.
    :param columns: Labels side by side on a page.
    :param rows: Labels one below the other on a page.
    :param page_width: Width of the page in mm.
    :param page_height: Height of the page in mm.
    :param margin_left: Distance of the first column from the left edge in mm.
    :param margin_top: Distance of the first row from the top edge in mm.
    :param gap_x: Space between two columns in mm.
    :param gap_y: Space between two rows in mm.
    """

    key: str
    label: str
    label_width: float
    label_height: float
    columns: int = 1
    rows: int = 1
    page_width: float = A4_WIDTH
    page_height: float = A4_HEIGHT
    margin_left: float = 0.0
    margin_top: float = 0.0
    gap_x: float = 0.0
    gap_y: float = 0.0

    @property
    def per_page(self) -> int:
        """Number of labels on one page.

        :return: Columns times rows.
        """
        return self.columns * self.rows

    @property
    def is_sheet(self) -> bool:
        """Tells whether the format is a sheet with several labels, where a start position counts.

        :return: ``True`` for more than one label per page.
        """
        return self.per_page > 1


def _roll(key: str, label: str, width: float, height: float) -> LabelLayout:
    """Builds the format of a label printer: one label per page, the page as large as the label.

    :param key: Stable key.
    :param label: German name.
    :param width: Width in mm.
    :param height: Height in mm.
    :return: The format.
    """
    return LabelLayout(
        key=key,
        label=label,
        label_width=width,
        label_height=height,
        page_width=width,
        page_height=height,
    )


# Key of a format in a request; the routes answer an unknown one with 422
LayoutKey = Annotated[str, Shown(one_of=lambda: LAYOUTS)]

LAYOUTS: dict[str, LabelLayout] = {
    layout.key: layout
    for layout in (
        # 70 x 37 mm, e.g. Avery Zweckform 3475, without page margins
        LabelLayout("a4-3x8", "A4, 3 × 8 (70 × 37 mm)", 70.0, 37.0, 3, 8, margin_top=0.5),
        # 105 x 42.3 mm, e.g. Avery Zweckform 3652
        LabelLayout("a4-2x7", "A4, 2 × 7 (105 × 42,3 mm)", 105.0, 42.3, 2, 7, margin_top=0.45),
        # 48.5 x 25.4 mm, e.g. Avery Zweckform 3657
        LabelLayout(
            "a4-4x10",
            "A4, 4 × 10 (48,5 × 25,4 mm)",
            48.5,
            25.4,
            4,
            10,
            margin_left=8.0,
            margin_top=21.5,
        ),
        # Brother DK-22205 endless 62 mm, cut at 40 mm
        _roll("roll-62x40", _l("Etikettendrucker, 62 mm Endlos (62 × 40 mm)"), 62.0, 40.0),
        # Brother DK-11201 address labels
        _roll("roll-29x90", _l("Etikettendrucker, 29 × 90 mm"), 90.0, 29.0),
    )
}

# Format used when nothing is chosen
DEFAULT_LAYOUT = "a4-3x8"
