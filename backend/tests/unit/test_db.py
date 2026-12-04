import json

from alembic.autogenerate import compare_metadata
from alembic.migration import MigrationContext
from sqlalchemy import text

from app import db
from app.models import SQLModel
from tests.dbutil import migrated_engine


def test_migration_matches_models(tmp_path):
    engine = migrated_engine(tmp_path)
    with engine.connect() as conn:
        diff = compare_metadata(MigrationContext.configure(conn), SQLModel.metadata)
    assert diff == []


def test_migration_is_idempotent(tmp_path):
    migrated_engine(tmp_path).dispose()
    db.migrate(tmp_path / "app.db")  # second run is a no-op


def test_every_connection_has_wal_foreign_keys_and_busy_timeout(tmp_path):
    engine = migrated_engine(tmp_path)
    for _ in range(2):  # a fresh connection each time
        with engine.connect() as conn:
            assert conn.execute(text("PRAGMA journal_mode")).scalar() == "wal"
            assert conn.execute(text("PRAGMA foreign_keys")).scalar() == 1
            assert conn.execute(text("PRAGMA busy_timeout")).scalar() >= 1000
        engine.dispose()


def test_three_presets_seeded(tmp_path):
    engine = migrated_engine(tmp_path)
    with engine.connect() as conn:
        rows = conn.execute(text("SELECT id, version, recipe_json FROM presets ORDER BY id")).all()
    assert [(r[0], r[1]) for r in rows] == [("safe-fit-blur", 1), ("stacked-facecam", 1), ("talking-head", 1)]
    recipes = {r[0]: json.loads(r[2]) for r in rows}
    assert recipes["stacked-facecam"]["regions"]["face"] == {"y0_px": 0, "y1_px": 730}
    assert recipes["talking-head"]["caption_anchor_y"] == 0.70


def test_foreign_keys_are_enforced(tmp_path):
    engine = migrated_engine(tmp_path)
    with engine.connect() as conn:
        try:
            conn.execute(text("INSERT INTO clip_specs (clip_id, revision, schema_version, spec_json, content_hash, "
                              "created_at) VALUES ('nope', 1, 1, '{}', 'h', 0)"))
            conn.commit()
            raise AssertionError("insert with an unknown clip_id was accepted")
        except Exception as e:  # sqlalchemy IntegrityError
            assert "FOREIGN KEY" in str(e)
