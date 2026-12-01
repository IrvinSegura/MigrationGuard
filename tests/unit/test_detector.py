from __future__ import annotations

from pathlib import Path

import pytest

from conftest import FIXTURES
from migrationguard.config.models import Settings, SourceKind
from migrationguard.sources.base import MigrationUnit, SourceError
from migrationguard.sources.detector import detect, is_excluded, load_units
from migrationguard.sources.flyway import project_of


@pytest.mark.parametrize(
    ("path", "kind"),
    [
        (FIXTURES / "alembic_project", SourceKind.ALEMBIC),
        (FIXTURES / "flyway_project", SourceKind.FLYWAY),
        (FIXTURES / "rules" / "MG001", SourceKind.SQL),
        (FIXTURES / "rules" / "MG001" / "bad-basic.sql", SourceKind.SQL),
    ],
)
def test_detect(path: Path, kind: SourceKind) -> None:
    assert detect(path, Settings()) == kind


def test_directory_of_flyway_scripts_is_flyway(tmp_path: Path) -> None:
    (tmp_path / "V1__init.sql").write_text("SELECT 1;", encoding="utf-8")

    assert detect(tmp_path, Settings()) == SourceKind.FLYWAY


def test_exclude_globs_match_paths_relative_to_root(tmp_path: Path) -> None:
    unit = MigrationUnit(
        id="x",
        source_file=tmp_path / "migrations" / "versions" / "0001_initial.py",
        sql="",
        transactional=True,
    )

    assert is_excluded(unit, ["migrations/versions/0001_*"], tmp_path)
    assert is_excluded(unit, ["*/0001_initial.py"], tmp_path)
    assert not is_excluded(unit, ["migrations/versions/0002_*"], tmp_path)


def test_load_units_applies_exclude(tmp_path: Path) -> None:
    (tmp_path / "a.sql").write_text("SELECT 1;", encoding="utf-8")
    (tmp_path / "b.sql").write_text("SELECT 2;", encoding="utf-8")

    units = load_units([tmp_path], Settings(exclude=["a.sql"]), tmp_path)

    assert [u.id for u in units] == ["b"]


def test_explicit_source_overrides_detection(tmp_path: Path) -> None:
    (tmp_path / "V1__init.sql").write_text("SELECT 1;", encoding="utf-8")

    units = load_units([tmp_path], Settings(source=SourceKind.SQL), tmp_path)

    assert units[0].transactional is False  # Plain SQL, not Flyway.


def test_project_source_needs_a_directory(tmp_path: Path) -> None:
    file = tmp_path / "a.sql"
    file.write_text("SELECT 1;", encoding="utf-8")

    with pytest.raises(SourceError, match="needs a project directory"):
        load_units([file], Settings(source=SourceKind.FLYWAY), tmp_path)


def _spring_project(tmp_path: Path) -> Path:
    """A Spring Boot project with Flyway's default lock and two migrations."""
    resources = tmp_path / "backend" / "src" / "main" / "resources"
    location = resources / "db" / "migration"
    location.mkdir(parents=True)
    (resources / "application.yml").write_text(
        "spring:\n  flyway:\n    locations: classpath:db/migration\n", encoding="utf-8"
    )
    (location / "V1__create.sql").write_text("CREATE TABLE t (a int);\n", encoding="utf-8")
    script = location / "V2__index.sql"
    script.write_text("CREATE INDEX CONCURRENTLY t_a_idx ON t (a);\n", encoding="utf-8")
    return script


def test_flyway_script_alone_keeps_flyway_rules(tmp_path: Path) -> None:
    script = _spring_project(tmp_path)

    [unit] = load_units([script], Settings(), tmp_path)

    assert unit.id == "V2__index"
    assert unit.transactional is False  # Flyway runs CONCURRENTLY outside a transaction.
    assert unit.open_transaction_holder is not None  # And keeps its lock transaction open.
    assert project_of(script, Settings().flyway) == tmp_path / "backend"


def test_probe_gets_the_migrations_before_the_script(tmp_path: Path) -> None:
    script = _spring_project(tmp_path)

    units = load_units([script], Settings(), tmp_path, with_earlier=True)

    assert [u.id for u in units] == ["V1__create", "V2__index"]


def test_script_in_a_plain_directory_of_scripts(tmp_path: Path) -> None:
    (tmp_path / "V1__create.sql").write_text("CREATE TABLE t (a int);\n", encoding="utf-8")
    script = tmp_path / "V2__index.sql"
    script.write_text("CREATE INDEX CONCURRENTLY i ON t (a);\n", encoding="utf-8")

    [unit] = load_units([script], Settings(), tmp_path)

    assert unit.transactional is False
    assert project_of(script, Settings().flyway) == tmp_path


@pytest.mark.parametrize("source", [SourceKind.AUTO, SourceKind.SQL])
def test_other_files_stay_plain_sql(tmp_path: Path, source: SourceKind) -> None:
    other = tmp_path / "add_index.sql"
    other.write_text("CREATE INDEX CONCURRENTLY i ON t (a);\n", encoding="utf-8")
    script = _spring_project(tmp_path)

    units = load_units([other, script], Settings(source=source), tmp_path)

    assert units[0].open_transaction_holder is None
    # --source sql reads even a Flyway script as a plain file.
    assert (units[1].open_transaction_holder is None) is (source is SourceKind.SQL)


def _alembic_project(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """An Alembic project with three revisions; Alembic itself is faked (see integration tests)."""
    versions = tmp_path / "app" / "migrations" / "versions"
    versions.mkdir(parents=True)
    (tmp_path / "app" / "alembic.ini").write_text("[alembic]\n", encoding="utf-8")
    (versions.parent / "env.py").write_text("", encoding="utf-8")
    files = [versions / f"000{n}_rev.py" for n in (1, 2, 3)]
    for file in files:
        file.write_text("def upgrade() -> None: ...\n", encoding="utf-8")
    units = [
        MigrationUnit(id=file.name[:4], source_file=file, sql="", transactional=True)
        for file in files
    ]
    loaded_from: list[Path] = []

    def fake_load_alembic(root: Path, _settings: object) -> list[MigrationUnit]:
        loaded_from.append(root)
        return units

    monkeypatch.setattr("migrationguard.sources.detector.load_alembic", fake_load_alembic)
    return files[1]


def test_alembic_revision_alone_is_read_with_its_project(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    revision = _alembic_project(tmp_path, monkeypatch)

    [unit] = load_units([revision], Settings(), tmp_path)

    assert unit.id == "0002"
    assert unit.transactional is True


def test_probe_gets_the_revisions_before_the_alembic_one(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    revision = _alembic_project(tmp_path, monkeypatch)

    units = load_units([revision], Settings(), tmp_path, with_earlier=True)

    assert [u.id for u in units] == ["0001", "0002"]


def test_explicit_alembic_source_accepts_a_revision(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    revision = _alembic_project(tmp_path, monkeypatch)

    [unit] = load_units([revision], Settings(source=SourceKind.ALEMBIC), tmp_path)

    assert unit.id == "0002"


def test_python_file_that_is_not_a_revision(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    revision = _alembic_project(tmp_path, monkeypatch)
    env = revision.parent.parent / "env.py"

    with pytest.raises(SourceError, match="not a revision of the Alembic project"):
        load_units([env], Settings(), tmp_path)


def test_python_file_outside_an_alembic_project(tmp_path: Path) -> None:
    (tmp_path / ".git").mkdir()  # stops the search for alembic.ini at the repository root
    script = tmp_path / "0001_rev.py"
    script.write_text("def upgrade() -> None: ...\n", encoding="utf-8")

    with pytest.raises(SourceError, match=r"no alembic\.ini was found above it"):
        load_units([script], Settings(), tmp_path)
