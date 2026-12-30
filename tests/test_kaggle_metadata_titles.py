from __future__ import annotations

import json
from pathlib import Path

import pytest

from apex.core.kaggle_dispatcher import (
    make_kaggle_title,
    prepare_kaggle_dataset_metadata,
    prepare_kaggle_kernel_metadata,
)


@pytest.mark.parametrize(
    ("channel_id", "project_id"),
    [
        ("swc_documentary", "test_project"),
        (
            "swc_documentary_channel_name_that_is_deliberately_far_too_long",
            "project_identifier_" + "x" * 120,
        ),
        ("channel-123", "p"),
    ],
)
def test_kaggle_titles_always_obey_six_to_fifty_character_limit(
    channel_id: str, project_id: str
) -> None:
    dataset_title = make_kaggle_title("APEX bundle", channel_id, project_id)
    kernel_title = make_kaggle_title("APEX GPU worker", channel_id, project_id)

    assert 6 <= len(dataset_title) <= 50
    assert 6 <= len(kernel_title) <= 50
    assert dataset_title.startswith("APEX bundle ")
    assert kernel_title.startswith("APEX GPU worker ")
    assert dataset_title.rsplit(" ", 1)[-1].isalnum()
    assert kernel_title.rsplit(" ", 1)[-1].isalnum()


def test_kaggle_titles_keep_project_identity_when_channel_and_project_are_long() -> None:
    channel_id = "swc_documentary_channel_name_that_exceeds_the_title_budget"
    first = make_kaggle_title("APEX bundle", channel_id, "project_alpha_" + "a" * 80)
    second = make_kaggle_title("APEX bundle", channel_id, "project_beta_" + "b" * 80)

    assert 6 <= len(first) <= 50
    assert 6 <= len(second) <= 50
    assert first != second


def test_kaggle_metadata_files_contain_valid_bounded_titles(tmp_path: Path) -> None:
    channel_id = "swc_documentary_channel_name_that_is_far_too_long_for_a_title"
    project_id = "project_" + "long_" * 30
    bundle_dir = tmp_path / "bundle"
    bundle_dir.mkdir()

    dataset_path = prepare_kaggle_dataset_metadata(
        bundle_dir, "creator", channel_id, project_id
    )
    dataset = json.loads(dataset_path.read_text(encoding="utf-8"))
    assert 6 <= len(dataset["title"]) <= 50
    assert dataset["isPrivate"] is True

    kernel_dir = tmp_path / "kernel"
    kernel_path = prepare_kaggle_kernel_metadata(
        kernel_dir, "creator", channel_id, dataset["id"], project_id
    )
    kernel = json.loads(kernel_path.read_text(encoding="utf-8"))
    assert 6 <= len(kernel["title"]) <= 50
    assert kernel["is_private"] is True
    assert kernel["dataset_sources"] == [dataset["id"]]
    assert (kernel_dir / "kaggle_entry.py").is_file()


def test_kaggle_title_rejects_missing_project_identity() -> None:
    with pytest.raises(ValueError, match="channel_id and project_id"):
        make_kaggle_title("APEX bundle", "swc_documentary", "")
