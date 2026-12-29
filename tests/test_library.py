import pytest

from mousecoords.errors import ProfileError
from mousecoords.library import find_profile, list_profiles
from mousecoords.validation import validate_profile


@pytest.fixture(autouse=True)
def empty_directory(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    monkeypatch.delenv("MOUSECOORDS_PROFILES", raising=False)


def test_built_in_profiles_are_valid_and_usable_from_any_directory():
    entries = list_profiles()
    assert {entry.name for entry in entries} == {"antimatter_dimensions", "desktop_demo"}
    for entry in entries:
        assert validate_profile(find_profile(entry.name)).issues == []


def test_own_profiles_shadow_built_in_ones(tmp_path):
    (tmp_path / "profiles" / "pack").mkdir(parents=True)
    (tmp_path / "profiles" / "pack" / "profile.yaml").write_text("name: pack")
    (tmp_path / "profiles" / "desktop_demo.yaml").write_text("name: mine")
    assert find_profile("pack").name == "pack"
    assert find_profile("desktop_demo").name == "mine"
    assert find_profile("profiles/pack").name == "pack"


def test_profiles_directory_can_be_set(tmp_path, monkeypatch):
    (tmp_path / "shared").mkdir()
    (tmp_path / "shared" / "one.yaml").write_text("name: one")
    monkeypatch.setenv("MOUSECOORDS_PROFILES", str(tmp_path / "shared"))
    assert find_profile("one").name == "one"


@pytest.mark.parametrize(
    ("target", "expected"),
    [
        ("nope", "Profile 'nope' not found"),
        ("a/b.yaml", "No such profile file"),
        ("empty", "does not contain a profile.yaml"),
    ],
)
def test_missing_profiles(tmp_path, target, expected):
    (tmp_path / "empty").mkdir()
    with pytest.raises(ProfileError, match=expected):
        find_profile(target)


def test_a_directory_named_like_a_profile_does_not_hide_it(tmp_path):
    (tmp_path / "desktop_demo").mkdir()
    assert find_profile("desktop_demo").targets
