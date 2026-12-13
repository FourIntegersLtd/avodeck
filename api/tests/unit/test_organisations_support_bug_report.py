"""A staff bug report: what is refused, what is cleaned, and exactly what goes to the relay."""

from __future__ import annotations

import base64
import uuid

import pytest
from pydantic import ValidationError

from app.core.errors import ApiError
from app.features.organisations import support_bug_report as bug
from app.features.organisations.schemas import SupportBugReportCreate

PNG = b"\x89PNG\r\n\x1a\n" + b"rest"
JPEG = b"\xff\xd8\xff" + b"rest"
WEBP = b"RIFF\x00\x00\x00\x00WEBP" + b"rest"


def shot(data: bytes, type_: str = "image/png") -> dict[str, str]:
    return {"type": type_, "data": base64.b64encode(data).decode()}


def report(**over: object) -> SupportBugReportCreate:
    return SupportBugReportCreate.model_validate({"message": "The button does nothing", **over})


def refused(body: SupportBugReportCreate) -> tuple[int, str]:
    with pytest.raises(ApiError) as err:
        bug.check_screenshots(body)
    return err.value.status, err.value.code


def test_screenshots_need_the_no_patient_data_tick() -> None:
    assert refused(report(screenshots=[shot(PNG)])) == (422, "screenshots_need_confirmation")


@pytest.mark.parametrize(("data", "type_"), [(PNG, "image/png"), (JPEG, "image/jpeg"), (WEBP, "image/webp")])
def test_the_three_image_types_are_taken(data: bytes, type_: str) -> None:
    bug.check_screenshots(report(screenshots=[shot(data, type_)], no_patient_data=True))


def test_two_mebibytes_is_taken() -> None:
    biggest = PNG + b"\0" * (2 * 1024 * 1024 - len(PNG))
    bug.check_screenshots(report(screenshots=[shot(biggest)], no_patient_data=True))


@pytest.mark.parametrize(
    "bad",
    [
        {"type": "image/png", "data": "not base64!"},
        {"type": "image/png", "data": "data:image/png;base64," + base64.b64encode(PNG).decode()},
        {"type": "image/png", "data": "é"},
        shot(PNG + b"\0" * (2 * 1024 * 1024 - len(PNG) + 1)),
        shot(JPEG, "image/png"),
        shot(PNG, "image/jpeg"),
        shot(b"RIFF\x00\x00\x00\x00WAVE", "image/webp"),
        shot(b"", "image/png"),
    ],
)
def test_anything_else_is_an_invalid_screenshot(bad: dict[str, str]) -> None:
    assert refused(report(screenshots=[bad], no_patient_data=True)) == (422, "invalid_screenshot")


@pytest.mark.parametrize(
    "bad",
    [shot(PNG, "image/gif"), {"type": "image/png", "data": "A" * 2_796_205}],  # 2 MiB is 2,796,204 in base64
)
def test_the_schema_refuses_another_type_and_longer_data(bad: dict[str, str]) -> None:
    with pytest.raises(ValidationError):
        report(screenshots=[bad], no_patient_data=True)


@pytest.mark.parametrize(
    ("page", "reduced"),
    [
        (
            "/cases/0b9c1d2e-3f40-4a5b-8c6d-7e8f90a1b2c3/pages/4?q=jane#top",
            "/cases/{id}/pages/4",
        ),
        ("https://app.test/support/cases/0B9C1D2E-3F40-4A5B-8C6D-7E8F90A1B2C3", "/support/cases/{id}"),
        ("/support/jane%40example.test", "/support/[email]"),
        ("?q=jane", None),
        ("http://[", None),
        ("", None),
        (None, None),
    ],
)
def test_the_page_keeps_its_path_and_no_ids(page: str | None, reduced: str | None) -> None:
    assert bug.reduce_page(page) == reduced


def test_the_payload_is_exactly_what_the_relay_takes() -> None:
    report_id = uuid.UUID("11111111-1111-4111-8111-111111111111")
    body = report(
        message="Email jane@example.test, ref 12345678, fails",
        page="/support?q=jane",
        app="api",
        screenshots=[shot(PNG)],
        no_patient_data=True,
    )
    assert bug.build_payload(report_id, body) == {
        "id": "11111111-1111-4111-8111-111111111111",
        "title": "Support bug report",
        "kind": "bug",
        "message": "Email [email], ref [number], fails",
        "app": "api",
        "details": {"page": "/support"},
        "autofix": True,
        "screenshots": [{"type": "image/png", "data": "iVBORw0KGgpyZXN0"}],
    }


def test_no_screenshots_means_no_screenshots_key() -> None:
    payload = bug.build_payload(uuid.uuid4(), report())
    assert "screenshots" not in payload
    assert (payload["app"], payload["details"]) == ("web", {"page": None})


def test_a_feature_request_goes_with_its_kind_and_title() -> None:
    payload = bug.build_payload(uuid.uuid4(), report(kind="feature"))
    assert (payload["kind"], payload["title"]) == ("feature", "Staff feature request")


def test_an_omitted_kind_is_a_bug_and_an_unknown_one_is_refused() -> None:
    assert report().kind == "bug"
    with pytest.raises(ValidationError):
        report(kind="idea")
