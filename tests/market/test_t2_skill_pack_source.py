"""Local zip skill packs (``<root>/*.zip``) → skill listings.

Every fixture lives under ``tmp_path``: the adapter takes its root from the
caller and has no default, no network, and no machine-specific path (R1).
Broken archives become per-package diagnostics; they never abort a scan.
"""

from __future__ import annotations

import zipfile
from pathlib import Path

import pytest

from opensquilla.market import contracts
from opensquilla.market.contracts import ArtifactMode
from opensquilla.market.sources import SkillPackSource
from opensquilla.market.sources.skill_pack import SkillPackUnavailable


def _write_zip(path: Path, members: dict[str, bytes | str]) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(path, "w", compression=zipfile.ZIP_DEFLATED) as bundle:
        for name, data in members.items():
            raw = data.encode("utf-8") if isinstance(data, str) else data
            info = zipfile.ZipInfo(name)
            info.compress_type = zipfile.ZIP_DEFLATED
            info.external_attr = 0o100644 << 16
            bundle.writestr(info, raw)
    return path


def _skill_md(**fields: object) -> str:
    lines = ["---"]
    defaults = {"name": "alpha", "description": "Alpha skill"}
    defaults.update(fields)
    for key, value in defaults.items():
        if isinstance(value, list):
            lines.append(f"{key}: [{', '.join(str(item) for item in value)}]")
        else:
            lines.append(f"{key}: {value}")
    lines.extend(["---", "", "# Alpha", "", "Body text.", ""])
    return "\n".join(lines)


def _root(tmp_path: Path) -> Path:
    root = tmp_path / "packs"
    root.mkdir()
    return root


def test_normal_pack_lists_one_skill(tmp_path: Path):
    root = _root(tmp_path)
    archive = _write_zip(
        root / "alpha.zip",
        {"SKILL.md": _skill_md(), "scripts/run.py": "print('ok')\n"},
    )
    source = SkillPackSource(root)
    result = source.discover_result()
    assert result.ok and not result.partial
    assert result.diagnostics == []
    assert len(result.drafts) == 1
    listing = result.drafts[0].listing
    assert listing.id == "skill.alpha"
    assert listing.kind.value == "skill"
    assert listing.name == "alpha"
    assert listing.summary == "Alpha skill"
    assert listing.source.adapter == "local"
    assert listing.source.identifier == "skill-pack"
    artifact = listing.artifact
    assert artifact.mode is ArtifactMode.BUNDLE
    assert artifact.ref == archive.name
    assert artifact.size == archive.stat().st_size
    assert artifact.file_count == 2
    assert result.drafts[0].record.source_file == archive.name


def test_digest_matches_the_unpacked_tree_construction(tmp_path: Path):
    root = _root(tmp_path)
    archive = _write_zip(
        root / "alpha.zip",
        {
            "SKILL.md": _skill_md(),
            "assets/logo.txt": "logo",
            "scripts/run.py": "print('ok')\n",
        },
    )
    result = SkillPackSource(root).discover_result()
    artifact = result.drafts[0].listing.artifact
    unpacked = tmp_path / "unpacked"
    with zipfile.ZipFile(archive) as bundle:
        bundle.extractall(unpacked)
    # S-A digest parity: the zip entry digest equals the unpacked-tree digest.
    assert artifact.sha256 == contracts.compute_tree_sha256(unpacked)


def test_frontmatter_fields_map_to_i18n_and_extra(tmp_path: Path):
    root = _root(tmp_path)
    _write_zip(
        root / "inspector.zip",
        {
            "SKILL.md": _skill_md(
                name="inspector",
                display_name="审查官",
                display_name_en="Inspector",
                description="检查技能",
                description_en="Inspects skills",
                category="quality",
                author="Acme",
                version="1.2.3",
                tags=["quality", "review"],
            )
        },
    )
    result = SkillPackSource(root).discover_result()
    listing = result.drafts[0].listing
    assert listing.name == "审查官"
    assert listing.summary == "检查技能"
    assert listing.i18n["zh"]["name"] == "审查官"
    assert listing.i18n["en"]["name"] == "Inspector"
    assert listing.i18n["en"]["summary"] == "Inspects skills"
    assert listing.extra["category"] == "ai-agent"  # canonical code, never the raw label
    assert listing.extra["author"] == "Acme"
    assert listing.extra["version"] == "1.2.3"
    assert listing.extra["tags"] == ["quality", "review"]
    assert listing.extra["manifest"] == "SKILL.md"


def test_nested_manifest_is_accepted_and_recorded(tmp_path: Path):
    root = _root(tmp_path)
    _write_zip(root / "packed.zip", {"inner/SKILL.md": _skill_md(name="packed")})
    result = SkillPackSource(root).discover_result()
    assert len(result.drafts) == 1
    listing = result.drafts[0].listing
    assert listing.extra["manifest"] == "inner/SKILL.md"
    assert listing.artifact.file_count == 1


def test_pack_without_manifest_is_a_diagnostic(tmp_path: Path):
    root = _root(tmp_path)
    _write_zip(root / "empty.zip", {"README.md": "not a skill\n"})
    result = SkillPackSource(root).discover_result()
    assert result.ok
    assert result.drafts == []
    codes = [diag.code for diag in result.diagnostics]
    assert codes == ["SKILL_PACK_MANIFEST_MISSING"]
    assert result.diagnostics[0].blocking is False
    assert result.diagnostics[0].path == "empty.zip"


@pytest.mark.parametrize(
    ("markdown", "expected"),
    [
        ("---\nname: a\nname: b\n---\n", "SKILL_PACK_FRONTMATTER_INVALID"),
        ("---\nname: alpha\nnever closed\n", "SKILL_PACK_FRONTMATTER_INVALID"),
        ("no frontmatter at all\n", "SKILL_PACK_FRONTMATTER_MISSING"),
    ],
)
def test_bad_manifests_are_diagnostics_not_crashes(
    tmp_path: Path, markdown: str, expected: str
):
    root = _root(tmp_path)
    _write_zip(root / "bad.zip", {"SKILL.md": markdown})
    _write_zip(root / "good.zip", {"SKILL.md": _skill_md(name="good")})
    result = SkillPackSource(root).discover_result()
    assert result.ok
    assert [d.listing.id for d in result.drafts] == ["skill.good"]
    assert expected in [diag.code for diag in result.diagnostics]


def test_duplicate_pack_ids_keep_the_first_and_warn(tmp_path: Path):
    root = _root(tmp_path)
    _write_zip(root / "a.zip", {"SKILL.md": _skill_md(name="alpha")})
    _write_zip(root / "b.zip", {"SKILL.md": _skill_md(name="alpha")})
    result = SkillPackSource(root).discover_result()
    assert [d.listing.id for d in result.drafts] == ["skill.alpha"]
    assert result.drafts[0].record.source_file == "a.zip"
    diag = next(d for d in result.diagnostics if d.code == "SKILL_PACK_DUPLICATE_ID")
    assert diag.path == "b.zip"
    assert diag.details == {"id": "skill.alpha", "first": "a.zip"}


def test_path_traversal_members_reject_the_archive_without_extracting(tmp_path: Path):
    root = _root(tmp_path)
    _write_zip(root / "evil.zip", {"SKILL.md": _skill_md(), "../escape.txt": "pwn"})
    result = SkillPackSource(root).discover_result()
    assert result.ok
    assert result.drafts == []
    assert result.diagnostics[0].code == "SKILL_PACK_UNSAFE_MEMBER"
    assert not (tmp_path / "escape.txt").exists()


def test_absolute_member_paths_are_rejected(tmp_path: Path):
    root = _root(tmp_path)
    _write_zip(root / "evil.zip", {"SKILL.md": _skill_md(), "/abs.txt": "pwn"})
    result = SkillPackSource(root).discover_result()
    assert result.drafts == []
    assert result.diagnostics[0].code == "SKILL_PACK_UNSAFE_MEMBER"


def test_symlink_members_are_rejected(tmp_path: Path):
    root = _root(tmp_path)
    archive = root / "link.zip"
    with zipfile.ZipFile(archive, "w") as bundle:
        skill = zipfile.ZipInfo("SKILL.md")
        bundle.writestr(skill, _skill_md())
        link = zipfile.ZipInfo("link")
        link.external_attr = 0o120777 << 16
        bundle.writestr(link, "SKILL.md")
    result = SkillPackSource(root).discover_result()
    assert result.drafts == []
    assert result.diagnostics[0].code == "SKILL_PACK_UNSAFE_MEMBER"


def test_broken_archive_is_unreadable_not_fatal(tmp_path: Path):
    root = _root(tmp_path)
    (root / "broken.zip").write_bytes(b"this is not a zip file")
    _write_zip(root / "good.zip", {"SKILL.md": _skill_md(name="good")})
    result = SkillPackSource(root).discover_result()
    assert result.ok
    assert [d.listing.id for d in result.drafts] == ["skill.good"]
    assert result.diagnostics[0].code == "SKILL_PACK_UNREADABLE"


def test_missing_or_file_root_reports_source_unavailable(tmp_path: Path):
    unset = SkillPackSource()
    assert unset.discover_result().ok is False
    assert unset.discover_result().diagnostics[0].code == "SOURCE_UNAVAILABLE"
    missing = SkillPackSource(tmp_path / "does-not-exist")
    result = missing.discover_result()
    assert result.ok is False
    assert result.drafts == []
    assert result.diagnostics[0].phase == "SOURCE"


def test_empty_root_is_a_healthy_empty_source(tmp_path: Path):
    root = _root(tmp_path)
    result = SkillPackSource(root).discover_result()
    assert result.ok and not result.partial
    assert result.drafts == []
    assert result.audit["archives"] == 0


def test_packs_are_listed_in_stable_filename_order(tmp_path: Path):
    root = _root(tmp_path)
    for name in ("beta", "alpha", "gamma"):
        _write_zip(root / f"{name}.zip", {"SKILL.md": _skill_md(name=name)})
    result = SkillPackSource(root).discover_result()
    assert [d.record.source_file for d in result.drafts] == [
        "alpha.zip",
        "beta.zip",
        "gamma.zip",
    ]


def test_materialize_reads_the_zip_and_errors_after_deletion(tmp_path: Path):
    root = _root(tmp_path)
    archive = _write_zip(root / "alpha.zip", {"SKILL.md": _skill_md()})
    source = SkillPackSource(root)
    draft = source.discover_result().drafts[0]
    artifact = source.materialize(draft)
    assert artifact.mode is ArtifactMode.BUNDLE
    assert artifact.ref == "alpha.zip"
    assert artifact.sha256 == draft.listing.artifact.sha256
    assert artifact.size == archive.stat().st_size
    archive.unlink()
    with pytest.raises(SkillPackUnavailable) as caught:
        source.materialize(draft)
    assert caught.value.diagnostic.code == "SOURCE_UNAVAILABLE"


def test_source_carries_no_default_root_and_no_network_imports(tmp_path: Path):
    module = __import__(
        "opensquilla.market.sources.skill_pack", fromlist=["__doc__"]
    )
    text = Path(module.__file__).read_text(encoding="utf-8")
    assert "urllib" not in text
    assert "socket" not in text
    assert "http" not in text.lower()
    # Caller-supplied root only: nothing is read until one is given.
    assert SkillPackSource().root is None
