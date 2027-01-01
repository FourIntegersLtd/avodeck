"""The `ai_screening` block of a pack: which screening grades must be read before sign-off, and when a large share of
`clear` pages is warned about (sixth review A.2 and A.5). A case type states it and an overlay may change it. A pack
without the block gets the defaults; a block that is wrong fails to load, naming the file and the key."""

from __future__ import annotations

from pathlib import Path

import pytest
import yaml

from app.core import packs
from tests.support.packs import FIXTURE, FIXTURE_CODED, FIXTURE_ROOT, LAUNCH, LAUNCH_ROOT, Combo, copy_packs, write

CASE_PACK = "case-type/zz-case/pack.yaml"
OVERLAY_PACK = "overlay/zz-test/zz-coded/pack.yaml"
DEFAULT_REQUIRES_READ = ("clear",)


def load(root: Path, fixtures: Path, combo: Combo) -> packs.MergedPack:
    return packs.load_library(root, fixtures).combine(*combo.codes)


def add(path: Path, block: str) -> None:
    """The pack file with its `ai_screening` block replaced by `block` (YAML text)."""
    meta = yaml.safe_load(path.read_text())
    meta.pop("ai_screening", None)
    path.write_text(yaml.safe_dump(meta) + block)


@pytest.mark.parametrize("combo", [LAUNCH, FIXTURE], ids=lambda c: c.jurisdiction)
def test_a_pack_without_the_block_gets_the_defaults(combo: Combo) -> None:
    pack = load(LAUNCH_ROOT, FIXTURE_ROOT, combo)
    assert pack.ai_screening().requires_read == DEFAULT_REQUIRES_READ
    assert pack.ai_screening().clear_share_warning is None


def test_the_fixture_with_the_block_gets_the_values_it_states() -> None:
    written = FIXTURE_CODED.raw("overlay", "pack.yaml")["ai_screening"]
    screening = load(LAUNCH_ROOT, FIXTURE_ROOT, FIXTURE_CODED).ai_screening()
    assert screening.requires_read == tuple(written["requires_read"]) != DEFAULT_REQUIRES_READ
    assert screening.clear_share_warning == written["clear_share_warning"]


def test_no_launch_pack_sets_a_warning_share() -> None:
    library = packs.load_library(LAUNCH_ROOT)
    for codes in library._catalogue():
        assert library.combine(*codes).ai_screening().clear_share_warning is None, codes


def test_every_fixture_combination_loads() -> None:
    library = packs.load_library(LAUNCH_ROOT, FIXTURE_ROOT)
    for codes in library._catalogue():
        assert library.combine(*codes).ai_screening().requires_read, codes


@pytest.mark.parametrize(
    ("block", "requires_read", "share"),
    [
        ("ai_screening: {}\n", DEFAULT_REQUIRES_READ, None),
        ("ai_screening:\n  requires_read: [clear, may]\n", ("clear", "may"), None),
        ("ai_screening:\n  clear_share_warning: 0\n", DEFAULT_REQUIRES_READ, 0.0),
        ("ai_screening:\n  clear_share_warning: 1\n", DEFAULT_REQUIRES_READ, 1.0),
        (
            "ai_screening:\n  requires_read: [none, may, clear, cannot_assess]\n  clear_share_warning: 0.25\n",
            ("none", "may", "clear", "cannot_assess"),
            0.25,
        ),
    ],
)
def test_the_case_type_states_the_settings(
    tmp_path: Path, block: str, requires_read: tuple[str, ...], share: float | None
) -> None:
    root, fixtures = copy_packs(tmp_path)
    add(fixtures / CASE_PACK, block)
    screening = load(root, fixtures, FIXTURE).ai_screening()
    assert (screening.requires_read, screening.clear_share_warning) == (requires_read, share)


@pytest.mark.parametrize(
    ("overlay", "requires_read", "share"),
    [
        ("", ("clear", "may"), 0.5),
        ("ai_screening: {}\n", ("clear", "may"), 0.5),
        ("ai_screening:\n  requires_read: [cannot_assess]\n", ("cannot_assess",), 0.5),
        ("ai_screening:\n  clear_share_warning: 0.1\n", ("clear", "may"), 0.1),
    ],
)
def test_an_overlay_changes_only_the_keys_it_states(
    tmp_path: Path, overlay: str, requires_read: tuple[str, ...], share: float
) -> None:
    root, fixtures = copy_packs(tmp_path)
    add(fixtures / CASE_PACK, "ai_screening:\n  requires_read: [clear, may]\n  clear_share_warning: 0.5\n")
    add(fixtures / OVERLAY_PACK, overlay)
    screening = load(root, fixtures, FIXTURE_CODED).ai_screening()
    assert (screening.requires_read, screening.clear_share_warning) == (requires_read, share)
    # The same case type without the overlay keeps its own values.
    assert load(root, fixtures, FIXTURE).ai_screening().requires_read == ("clear", "may")


@pytest.mark.parametrize(
    ("child", "requires_read", "share"),
    [
        ("", ("clear", "may"), 0.5),
        ("ai_screening: {}\n", ("clear", "may"), 0.5),
        ("ai_screening:\n  requires_read: [cannot_assess]\n", ("cannot_assess",), 0.5),
        ("ai_screening:\n  clear_share_warning: 0.1\n", ("clear", "may"), 0.1),
    ],
)
def test_a_case_type_that_extends_another_changes_only_the_keys_it_states(
    tmp_path: Path, child: str, requires_read: tuple[str, ...], share: float
) -> None:
    root, fixtures = copy_packs(tmp_path)
    add(fixtures / CASE_PACK, "ai_screening:\n  requires_read: [clear, may]\n  clear_share_warning: 0.5\n")
    head = "code: zz-child\nname: Test child\nversion: 0.0.1\nextends: zz-case\n"
    write(fixtures / "case-type/zz-child/pack.yaml", head + child)
    library = packs.load_library(root, fixtures)
    screening = library.combine(FIXTURE.jurisdiction, "zz-child", FIXTURE.specialty).ai_screening()
    assert (screening.requires_read, screening.clear_share_warning) == (requires_read, share)
    # The case type it extends keeps its own values.
    assert library.combine(*FIXTURE.codes).ai_screening().requires_read == ("clear", "may")


def test_a_wrong_block_in_a_case_type_that_extends_another_names_that_file(tmp_path: Path) -> None:
    root, fixtures = copy_packs(tmp_path)
    add(fixtures / CASE_PACK, "ai_screening:\n  requires_read: [clear, may]\n")
    head = "code: zz-child\nname: Test child\nversion: 0.0.1\nextends: zz-case\n"
    write(fixtures / "case-type/zz-child/pack.yaml", head + "ai_screening:\n")
    with pytest.raises(packs.PackError, match=r"case-type/zz-child/pack\.yaml: .*\(at ai_screening\)"):
        packs.load_library(root, fixtures)


@pytest.mark.parametrize("file", [CASE_PACK, OVERLAY_PACK], ids=["case-type", "overlay"])
@pytest.mark.parametrize(
    ("block", "key"),
    [
        ("ai_screening:\n", "ai_screening"),
        ("ai_screening: [clear]\n", "ai_screening"),
        ("ai_screening:\n  require_read: [clear]\n", "require_read"),
        ("ai_screening:\n  requires_read: clear\n", "ai_screening/requires_read"),
        ("ai_screening:\n  requires_read:\n", "ai_screening/requires_read"),
        ("ai_screening:\n  requires_read: []\n", "ai_screening/requires_read"),
        ("ai_screening:\n  requires_read: [clear, clear]\n", "ai_screening/requires_read"),
        ("ai_screening:\n  requires_read: [clear, likely]\n", "ai_screening/requires_read"),
        ("ai_screening:\n  clear_share_warning: -0.1\n", "ai_screening/clear_share_warning"),
        ("ai_screening:\n  clear_share_warning: 1.5\n", "ai_screening/clear_share_warning"),
        ("ai_screening:\n  clear_share_warning: .nan\n", "ai_screening/clear_share_warning"),
        ("ai_screening:\n  clear_share_warning: '0.5'\n", "ai_screening/clear_share_warning"),
        ("ai_screening:\n  clear_share_warning: true\n", "ai_screening/clear_share_warning"),
        ("ai_screening:\n  clear_share_warning:\n", "ai_screening/clear_share_warning"),
    ],
)
def test_a_wrong_block_fails_to_load_naming_the_file_and_key(tmp_path: Path, file: str, block: str, key: str) -> None:
    root, fixtures = copy_packs(tmp_path)
    add(fixtures / file, block)
    with pytest.raises(packs.PackError) as error:
        packs.load_library(root, fixtures)
    assert file in str(error.value)
    assert key in str(error.value)
