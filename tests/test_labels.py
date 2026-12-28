# SPDX-License-Identifier: AGPL-3.0-or-later
"""Tests for the labels of score sets (#215, #216): PDF and PNG drawing, the selection and its
order, the web pages, the JSON route and the list of formats.

Drawing lives in ``tutti.labels``, the selection and the routes in the module "Noten". Printing
labels creates the short links of the printed score sets.
"""

import uuid

import httpx2
import pymupdf
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from tests.api_helpers import FakeIdp, bearer, use_fake_idp
from tests.factories import add_member, make_group, make_score_set, make_user
from tests.helpers import log_in
from tests.test_links import own_app
from tutti.config import Settings
from tutti.labels.layouts import LAYOUTS
from tutti.labels.render import (
    MAX_LABELS,
    PT_PER_MM,
    Label,
    fit_text,
    font_buffer,
    measuring_font,
    preview_png,
    render_labels,
)
from tutti.models import AccountState, Group, ObjectLink, Role, ScoreSet, User
from tutti.modules.noten.catalog.service import SCORE_SET_KIND, ScoreFilters
from tutti.modules.noten.labels import LabelSelection, natural_key, selected_score_sets

PNG_MAGIC = b"\x89PNG\r\n\x1a\n"
SHEET = LAYOUTS["a4-3x8"]
ROLL = LAYOUTS["roll-29x90"]


def make_labels(count: int, title: str = "Böhmischer Traum") -> list[Label]:
    """Builds invented labels.

    :param count: Number of labels.
    :param title: Title on every label.
    :return: The labels with numbers ``A-1`` and on.
    """
    return [
        Label(
            url=f"https://noten.example/l/CODE{index:06d}",
            title=title,
            number=f"A-{index + 1}",
            lines=("Komponist",),
            footer="Beispielstadt",
        )
        for index in range(count)
    ]


def sign_boxes(page: pymupdf.Page) -> list[pymupdf.Rect]:
    """Finds the Tutti signs on a page, the only pictures of a label.

    :param page: Page of a label PDF.
    :return: Their areas.
    """
    return [pymupdf.Rect(image["bbox"]) for image in page.get_image_info()]


def page_count(pdf: bytes) -> int:
    """Counts the pages of a PDF.

    :param pdf: PDF file.
    :return: Number of pages.
    """
    with pymupdf.open("pdf", pdf) as document:
        return document.page_count


@pytest.fixture
def idp(app: FastAPI, settings: Settings) -> FakeIdp:
    """Connects the app to a fake identity provider.

    :param app: App under test.
    :param settings: Settings of the app.
    :return: The fake IdP.
    """
    fake = FakeIdp()
    use_fake_idp(app, settings, fake)
    return fake


@pytest.fixture
def group(db_session: Session) -> Group:
    """Creates the group the tests work in.

    :param db_session: Database session of the test.
    :return: The group ``beispiel``.
    """
    return make_group(db_session, "beispiel", "Beispielstadt")


@pytest.fixture
def editor(db_session: Session, group: Group) -> User:
    """Creates the archive keeper, who may write.

    :param db_session: Database session of the test.
    :param group: Group of the test.
    :return: The user.
    """
    user = make_user(db_session, "Notenwart")
    add_member(db_session, group, user, Role.EDITOR)
    return user


@pytest.fixture
def member(db_session: Session, group: Group) -> User:
    """Creates a plain member, who may only read.

    :param db_session: Database session of the test.
    :param group: Group of the test.
    :return: The user.
    """
    user = make_user(db_session, "Mitglied")
    add_member(db_session, group, user, Role.MEMBER)
    return user


@pytest.fixture
def outsider(db_session: Session) -> User:
    """Creates an editor of another group.

    :param db_session: Database session of the test.
    :return: The user.
    """
    other = make_group(db_session, "musterhausen", "Musterhausen")
    user = make_user(db_session, "Fremder")
    add_member(db_session, other, user, Role.EDITOR)
    return user


@pytest.fixture
def score_set(db_session: Session, group: Group) -> ScoreSet:
    """Creates one score set with archive number.

    :param db_session: Database session of the test.
    :param group: Group of the test.
    :return: The score set.
    """
    return make_score_set(db_session, group, "Böhmischer Traum", archive_number="A-12")


def auth(idp: FakeIdp, user: User) -> dict[str, str]:
    """Builds the token header of a user.

    :param idp: Fake IdP that signs the token.
    :param user: User to act as.
    :return: Authorization header.
    """
    return bearer(idp.token(sub=user.oidc_subject, email=user.email, name=user.display_name))


# --- drawing --------------------------------------------------------------------------------


@pytest.mark.parametrize("key", LAYOUTS)
def test_the_sign_stands_free_on_every_label(key: str) -> None:
    """Even with texts that fill the label, nothing touches the sign and it stays inside (#1342)."""
    layout = LAYOUTS[key]
    label = Label(
        url="https://noten.example/l/CODE000001",
        title="Ein sehr langer Titel für ein sinfonisches Blasorchester in fünf Sätzen " * 2,
        number="A-1234567-LANGE-NUMMER",
        lines=tuple(f"Zeile {index} mit vielen Angaben zu Komponist und Ort" for index in range(9)),
        footer="Stadtkapelle Beispielstadt mit einem langen Vereinsnamen und Zusatz",
    )
    with pymupdf.open("pdf", render_labels([label], layout)) as document:
        page = document[0]
        (sign,) = sign_boxes(page)
        words = [pymupdf.Rect(word[:4]) for word in page.get_text("words")]
        code = max((drawing["rect"] for drawing in page.get_drawings()), key=abs)
    cell = pymupdf.Rect(
        layout.margin_left,
        layout.margin_top,
        layout.margin_left + layout.label_width,
        layout.margin_top + layout.label_height,
    ) * pymupdf.Matrix(PT_PER_MM, PT_PER_MM)
    assert cell.contains(sign)
    assert not sign.intersects(code)
    # The boxes of the words include empty space above and below the letters, so only words that
    # reach clearly into the sign count
    core = pymupdf.Rect(sign.x0, sign.y0 + 2, sign.x1, sign.y1)
    assert not [word for word in words if word.intersects(core)]


@pytest.mark.parametrize("key", LAYOUTS)
def test_the_name_of_the_group_stays_whole_beside_the_sign(key: str) -> None:
    """A usual name breaks into two lines instead of losing its end to the sign (#1342)."""
    label = Label(
        url="https://noten.example/l/CODE000001",
        title="Böhmischer Traum",
        number="A-12",
        lines=("Komponist",),
        footer="Stadtkapelle Beispielstadt",
    )
    with pymupdf.open("pdf", render_labels([label], LAYOUTS[key])) as document:
        words = [word[4] for word in document[0].get_text("words")]
    assert words[-2:] == ["Stadtkapelle", "Beispielstadt"]


def test_the_sign_is_stored_once_for_all_labels() -> None:
    """Every label shows the sign, the PDF holds a single copy of the picture."""
    with pymupdf.open("pdf", render_labels(make_labels(30), SHEET)) as document:
        assert [len(sign_boxes(page)) for page in document] == [24, 6]
        assert len({image[0] for page in document for image in page.get_images()}) == 1


def test_render_labels_fills_pages_of_a_sheet() -> None:
    """30 labels from position 1 take 2 pages of 24; the same from position 20 take 3 pages."""
    assert page_count(render_labels(make_labels(30), SHEET, 1)) == 2
    # 19 cells are skipped: 5 on page 1, then 24 and 1 more
    assert page_count(render_labels(make_labels(30), SHEET, 20)) == 3


def test_render_labels_start_skips_used_cells() -> None:
    """With start=20 the first label sits in cell 20, so page 1 holds five labels."""
    with pymupdf.open("pdf", render_labels(make_labels(30), SHEET, 20)) as document:
        first, second = document[0].get_text(), document[1].get_text()
    assert "A-1\n" in first and "A-5\n" in first and "A-6\n" not in first
    assert "A-6\n" in second


def test_render_labels_roll_has_one_page_per_label_of_label_size() -> None:
    """A roll draws a page per label sized 90 x 29 mm; the start is ignored."""
    pdf = render_labels(make_labels(3), ROLL, 1)
    with pymupdf.open("pdf", pdf) as document:
        assert document.page_count == 3
        rect = document[0].rect
    assert rect.width == pytest.approx(90 * 72 / 25.4, abs=0.1)
    assert rect.height == pytest.approx(29 * 72 / 25.4, abs=0.1)


def test_render_labels_prints_number_and_title_with_umlauts() -> None:
    """Archive number and title appear as text; umlauts and ß survive."""
    labels = [Label(url="https://noten.example/l/X", title="Größe Küsse", number="A-7")]
    with pymupdf.open("pdf", render_labels(labels, SHEET)) as document:
        text = document[0].get_text()
    assert "A-7" in text
    assert "Größe Küsse" in text


def test_render_labels_shortens_a_very_long_title() -> None:
    """A title that does not fit is cut with an ellipsis and does not appear whole."""
    title = "Sehr langer Titel " * 20
    labels = [Label(url="https://noten.example/l/X", title=title.strip(), number="A-1")]
    with pymupdf.open("pdf", render_labels(labels, SHEET)) as document:
        text = document[0].get_text()
    assert "…" in text
    assert title.strip() not in text.replace("\n", " ")


def test_fit_text_keeps_short_text_and_cuts_long_text() -> None:
    """Text that fits stays; longer text ends with an ellipsis and fits the width."""
    assert fit_text("Kurz", "regular", 8, 200) == "Kurz"
    cut = fit_text("Ein sehr langer Titel ohne Ende", "regular", 8, 40)
    assert cut.endswith("…") and len(cut) < 31


def fit_text_one_by_one(text: str, weight: str, size: float, width: float) -> str:
    """Shortens a text like ``fit_text`` did before #567: one character after the other.

    :param text: The text.
    :param weight: ``regular`` or ``bold``.
    :param size: Font size in points.
    :param width: Available width in points.
    :return: The text, shortened if needed, empty when not even one character and "…" fit.
    """
    font = measuring_font(weight)
    if font.text_length(text, fontsize=size) <= width:
        return text
    while text and font.text_length(text + "…", fontsize=size) > width:
        text = text[:-1]
    return f"{text.rstrip()}…" if text else ""


@pytest.mark.parametrize(
    "text", ["Dvořák: Slawischer Tanz Nr. 8 g-Moll", " x", "WWW iii", "Tuba  in  B", ""]
)
@pytest.mark.parametrize("weight", ["regular", "bold"])
def test_fit_text_cuts_where_shortening_one_by_one_cuts(text: str, weight: str) -> None:
    """The binary search of #567 keeps exactly the start the old loop kept, at every width.

    The widths include each exact width of a start with "…", where an off-by-one would show, one
    below the width of "…" alone and a negative one.

    :param text: Text to fit.
    :param weight: ``regular`` or ``bold``.
    """
    font = measuring_font(weight)
    widths = [-1.0, font.text_length("…", fontsize=7) - 0.01]
    for length in range(len(text) + 1):
        exact = font.text_length(text[:length] + "…", fontsize=7)
        widths += [exact - 0.01, exact, exact + 0.01]

    for width in widths:
        assert fit_text(text, weight, 7, width) == fit_text_one_by_one(text, weight, 7, width)


@pytest.mark.parametrize(
    ("count", "start"),
    [(0, 1), (MAX_LABELS + 1, 1), (1, 0), (1, 25)],
)
def test_render_labels_refuses_bad_input(count: int, start: int) -> None:
    """No labels, too many labels and a start outside the sheet raise ValueError."""
    with pytest.raises(ValueError):
        render_labels(make_labels(count), SHEET, start)


def test_preview_png_returns_a_png() -> None:
    """The preview of the first sheet is a PNG image."""
    assert preview_png(make_labels(3), SHEET, 2).startswith(PNG_MAGIC)


def test_render_labels_keeps_the_caron_of_a_composer_name() -> None:
    """ "Antonín Dvořák" is readable in the PDF text with í and ř intact."""
    labels = [
        Label(
            url="https://noten.example/l/X",
            title="Slawischer Tanz",
            number="A-1",
            lines=("Antonín Dvořák",),
        )
    ]
    with pymupdf.open("pdf", render_labels(labels, SHEET)) as document:
        text = document[0].get_text()
    assert "Antonín Dvořák" in text


# --- selection ------------------------------------------------------------------------------


def test_natural_key_compares_numbers_as_numbers() -> None:
    """A-9 comes before A-10, which comes before B-1."""
    assert natural_key("A-9") < natural_key("A-10") < natural_key("B-1")
    # A digit that int() refuses is text (#1189)
    assert natural_key("A-9") < natural_key("A-10²") < natural_key("B-1")


def test_selection_range_picks_exactly_the_range(db_session: Session, group: Group) -> None:
    """archive_from=A-9 and archive_to=A-10 select those two and nothing else."""
    for number in ("A-8", "A-9", "A-10", "A-11"):
        make_score_set(db_session, group, f"Stück {number}", archive_number=number)
    make_score_set(db_session, group, "Ohne Nummer")

    chosen = selected_score_sets(
        db_session, group.id, LabelSelection(archive_from="A-9", archive_to="A-10")
    )

    assert [score_set.archive_number for score_set in chosen] == ["A-9", "A-10"]


def test_selection_orders_naturally_and_puts_unnumbered_last(
    db_session: Session, group: Group
) -> None:
    """Archive numbers sort like a person reads them; sets without number follow by title."""
    make_score_set(db_session, group, "Zeta")
    make_score_set(db_session, group, "Alpha")
    make_score_set(db_session, group, "Zehn", archive_number="A-10")
    make_score_set(db_session, group, "Neun", archive_number="A-9")
    make_score_set(db_session, group, "Eins B", archive_number="B-1")

    chosen = selected_score_sets(db_session, group.id, LabelSelection())

    assert [score_set.piece.title for score_set in chosen] == [
        "Neun",
        "Zehn",
        "Eins B",
        "Alpha",
        "Zeta",
    ]


def test_selection_ignores_ids_of_another_group(db_session: Session, group: Group) -> None:
    """Ids of a score set of another group are never selected."""
    other = make_group(db_session, "musterhausen", "Musterhausen")
    own = make_score_set(db_session, group, "Eigenes", archive_number="A-1")
    foreign = make_score_set(db_session, other, "Fremdes", archive_number="A-2")

    chosen = selected_score_sets(
        db_session, group.id, LabelSelection(ids=(own.id, foreign.id, uuid.uuid4()))
    )

    assert [score_set.id for score_set in chosen] == [own.id]


def test_selection_filter_applies_without_ids(db_session: Session, group: Group) -> None:
    """Without ids the search term of the list narrows the selection."""
    make_score_set(db_session, group, "Egerländer", archive_number="A-1")
    wanted = make_score_set(db_session, group, "Abendlied", archive_number="A-2")

    chosen = selected_score_sets(
        db_session, group.id, LabelSelection(filters=ScoreFilters(query="Abendlied"))
    )

    assert [score_set.id for score_set in chosen] == [wanted.id]


def test_selection_with_ids_ignores_the_archive_range(db_session: Session, group: Group) -> None:
    """Chosen ids are printed as chosen, even when archive_from/archive_to would exclude them."""
    inside = make_score_set(db_session, group, "Innen", archive_number="A-5")
    outside = make_score_set(db_session, group, "Außen", archive_number="B-1")

    chosen = selected_score_sets(
        db_session,
        group.id,
        LabelSelection(ids=(inside.id, outside.id), archive_from="A-1", archive_to="A-9"),
    )

    assert [score_set.id for score_set in chosen] == [inside.id, outside.id]


# --- web ------------------------------------------------------------------------------------


def test_label_page_for_editor_shows_the_count(
    client: TestClient, settings: Settings, editor: User, score_set: ScoreSet
) -> None:
    """The editor sees the page with "1 Etikett" for one chosen score set."""
    log_in(client, editor, settings)

    response = client.get(f"/g/beispiel/scores/labels?id={score_set.id}")

    assert response.status_code == 200
    assert "1 Etikett" in response.text and "1 Etiketten" not in response.text


def test_label_routes_not_taken_for_a_score_set_id(
    client: TestClient, settings: Settings, editor: User
) -> None:
    """/scores/labels is its own page, not read as /scores/{score_set_id} (no 422)."""
    log_in(client, editor, settings)

    response = client.get("/g/beispiel/scores/labels")

    assert response.status_code == 200
    assert "Etiketten drucken" in response.text


def test_label_page_refuses_a_member(
    client: TestClient, settings: Settings, member: User, score_set: ScoreSet
) -> None:
    """A plain member may not print labels: 403 on page, PDF and preview."""
    log_in(client, member, settings)

    for path in ("", ".pdf", "/preview.png"):
        assert client.get(f"/g/beispiel/scores/labels{path}?id={score_set.id}").status_code == 403


def test_label_page_hides_the_group_from_an_outsider(
    client: TestClient, settings: Settings, outsider: User, score_set: ScoreSet
) -> None:
    """A user of another group gets 404, as if the group did not exist."""
    log_in(client, outsider, settings)

    for path in ("", ".pdf", "/preview.png"):
        assert client.get(f"/g/beispiel/scores/labels{path}?id={score_set.id}").status_code == 404


def test_label_pdf_downloads_and_creates_short_links(
    client: TestClient,
    settings: Settings,
    db_session: Session,
    group: Group,
    editor: User,
    score_set: ScoreSet,
) -> None:
    """The PDF is a download with a filename, and the printed score set now has a short link."""
    log_in(client, editor, settings)
    assert db_session.scalars(select(ObjectLink)).first() is None

    response = client.get(f"/g/beispiel/scores/labels.pdf?id={score_set.id}")

    assert response.status_code == 200
    assert response.headers["content-type"] == "application/pdf"
    assert "etiketten-beispiel.pdf" in response.headers["content-disposition"]
    assert page_count(response.content) == 1
    links = db_session.scalars(select(ObjectLink)).all()
    assert [(link.group_id, link.kind, link.object_id) for link in links] == [
        (group.id, SCORE_SET_KIND, score_set.id)
    ]


def test_label_preview_is_a_png(
    client: TestClient, settings: Settings, editor: User, score_set: ScoreSet
) -> None:
    """The preview answers with a PNG."""
    log_in(client, editor, settings)

    response = client.get(f"/g/beispiel/scores/labels/preview.png?id={score_set.id}")

    assert response.status_code == 200
    assert response.headers["content-type"] == "image/png"
    assert response.content.startswith(PNG_MAGIC)


def test_empty_selection_gives_hint_422_and_204(
    client: TestClient, settings: Settings, editor: User, score_set: ScoreSet
) -> None:
    """Nothing selected: the page says so, the PDF is 422, the preview is 204."""
    log_in(client, editor, settings)

    page = client.get("/g/beispiel/scores/labels?q=zzzz")
    pdf = client.get("/g/beispiel/scores/labels.pdf?q=zzzz")
    preview = client.get("/g/beispiel/scores/labels/preview.png?q=zzzz")

    assert page.status_code == 200 and "Keine Notensätze in dieser Auswahl." in page.text
    assert pdf.status_code == 422
    assert preview.status_code == 204


# --- API ------------------------------------------------------------------------------------


def test_api_returns_a_pdf(
    client: TestClient, idp: FakeIdp, editor: User, score_set: ScoreSet
) -> None:
    """POST with score_set_ids answers 200 with a PDF of one page."""
    response = client.post(
        "/api/v1/g/beispiel/scores/labels",
        json={"score_set_ids": [str(score_set.id)]},
        headers=auth(idp, editor),
    )

    assert response.status_code == 200
    assert response.headers["content-type"] == "application/pdf"
    assert page_count(response.content) == 1


@pytest.mark.parametrize(
    "body",
    [
        {"layout": "gibt-es-nicht"},
        {"layout": "a4-3x8", "start": 25},
        {"q": "zzzz"},
    ],
    ids=["unknown-layout", "start-beyond-sheet", "empty-selection"],
)
def test_api_refuses_bad_requests_with_422(
    client: TestClient, idp: FakeIdp, editor: User, score_set: ScoreSet, body: dict[str, object]
) -> None:
    """Unknown format, a start beyond the sheet and an empty selection answer 422."""
    response = client.post(
        "/api/v1/g/beispiel/scores/labels",
        json={"score_set_ids": [str(score_set.id)], **body} if "q" not in body else body,
        headers=auth(idp, editor),
    )

    assert response.status_code == 422


def test_api_takes_the_search_of_the_list(
    client: TestClient, idp: FakeIdp, editor: User, score_set: ScoreSet
) -> None:
    """``q`` narrows the score sets; its name before #1285 is refused, not passed over."""

    def ask(body: dict[str, str]) -> httpx2.Response:
        return client.post("/api/v1/g/beispiel/scores/labels", json=body, headers=auth(idp, editor))

    found, old_name = ask({"q": score_set.piece.title}), ask({"query": "zzzz"})

    assert found.status_code == 200 and page_count(found.content) == 1
    assert [each["field"] for each in old_name.json()["detail"]["errors"]] == ["query"]


def test_api_refuses_a_member(
    client: TestClient, idp: FakeIdp, member: User, score_set: ScoreSet
) -> None:
    """A plain member gets 403."""
    response = client.post(
        "/api/v1/g/beispiel/scores/labels",
        json={"score_set_ids": [str(score_set.id)]},
        headers=auth(idp, member),
    )

    assert response.status_code == 403


def test_api_hides_a_foreign_group(
    client: TestClient, idp: FakeIdp, outsider: User, score_set: ScoreSet
) -> None:
    """An editor of another group gets 404."""
    response = client.post(
        "/api/v1/g/beispiel/scores/labels",
        json={"score_set_ids": [str(score_set.id)]},
        headers=auth(idp, outsider),
    )

    assert response.status_code == 404


def test_api_lists_layouts(client: TestClient, idp: FakeIdp, member: User) -> None:
    """The list holds a4-3x8 with 24 per page and names it as default."""
    response = client.get("/api/v1/labels/layouts", headers=auth(idp, member))

    assert response.status_code == 200
    body = response.json()
    by_key = {item["key"]: item for item in body["items"]}
    assert by_key["a4-3x8"]["per_page"] == 24 and by_key["a4-3x8"]["sheet"] is True
    assert by_key["roll-29x90"]["sheet"] is False
    # Millimetres are decimal text like every number with decimal places (#1275)
    assert by_key["a4-3x8"]["label_width_mm"] == "70.0"
    assert by_key["a4-3x8"]["label_height_mm"] == "37.0"
    assert body["default"] == "a4-3x8"
    assert body["max_labels"] == MAX_LABELS


# --- read-only account and rate limit -------------------------------------------------------


def test_read_only_account_refuses_pdf_and_preview_with_403(
    client: TestClient,
    settings: Settings,
    db_session: Session,
    group: Group,
    editor: User,
    score_set: ScoreSet,
) -> None:
    """Drawing labels would store short links, so PDF and preview answer 403 and store nothing."""
    group.account.state = AccountState.READ_ONLY
    db_session.commit()
    log_in(client, editor, settings)

    for path in ("/preview.png", ".pdf"):
        assert client.get(f"/g/beispiel/scores/labels{path}?id={score_set.id}").status_code == 403
    assert db_session.scalars(select(ObjectLink)).first() is None


def test_read_only_account_page_names_the_reason(
    client: TestClient,
    settings: Settings,
    db_session: Session,
    group: Group,
    editor: User,
    score_set: ScoreSet,
) -> None:
    """The label page itself answers 200 and says that the account is read-only."""
    group.account.state = AccountState.READ_ONLY
    db_session.commit()
    log_in(client, editor, settings)

    response = client.get(f"/g/beispiel/scores/labels?id={score_set.id}")

    assert response.status_code == 200
    assert "Das Konto dieser Gruppe ist nur lesbar." in response.text


def test_label_pdf_is_rate_limited(
    settings: Settings, db_session: Session, editor: User, score_set: ScoreSet
) -> None:
    """With ``labels=2/60`` the third PDF request of a user answers 429."""
    application = own_app(
        settings, db_session, FakeIdp(), rate_limits_enabled=True, rate_limits="labels=2/60"
    )

    with TestClient(application) as limited:
        log_in(limited, editor, settings)
        answers = [
            limited.get(f"/g/beispiel/scores/labels.pdf?id={score_set.id}").status_code
            for _ in range(3)
        ]

    assert answers == [200, 200, 429]


@pytest.mark.parametrize("weight", ["regular", "bold"])
def test_measuring_font_measures_exactly_like_pymupdf(weight: str) -> None:
    """The remembered advances give the very same width as ``pymupdf.Font`` (#781)."""
    plain = pymupdf.Font(fontbuffer=font_buffer(weight))
    measuring = measuring_font(weight)
    texts = [
        "",
        "Böhmischer Traum äöüß ÄÖÜ",
        "Zu lang für die Zeile …",
        "中文 😀 ohne Glyph",
        "Mixed 123 / (x)",
    ]

    for text in texts:
        for size in (4.5, 6.5, 8, 11, 17.25):
            assert measuring.text_length(text, fontsize=size) == plain.text_length(
                text, fontsize=size
            ), (text, size)
        # A second pass runs on the remembered advances
        assert measuring.text_length(text, fontsize=9) == plain.text_length(text, fontsize=9)
    # With language or small caps the text goes through PyMuPDF itself
    assert measuring.text_length("Böhmisch", fontsize=9, language="de") == plain.text_length(
        "Böhmisch", fontsize=9, language="de"
    )
    assert measuring.text_length("Böhmisch", fontsize=9, small_caps=True) == plain.text_length(
        "Böhmisch", fontsize=9, small_caps=True
    )
