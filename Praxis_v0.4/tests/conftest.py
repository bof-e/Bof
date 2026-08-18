"""Shared pytest fixtures for the Praxis test suite.

Each test gets its own SQLite file DB (via a dedicated engine/session, not
the app's global singleton) and its own STORAGE_PATH/UPLOAD_PATH temp
directory, so tests never share state or touch the real praxis.db.
"""
import os
import sys
import uuid

import pytest
import pandas as pd
import numpy as np
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from src.models import Base           # noqa: E402
from src.config import settings       # noqa: E402


@pytest.fixture()
def db_session(tmp_path):
    db_path = tmp_path / f"test_{uuid.uuid4().hex}.db"
    engine = create_engine(f"sqlite:///{db_path}", connect_args={"check_same_thread": False})
    Base.metadata.create_all(bind=engine)
    SessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=engine)
    session = SessionLocal()

    storage_dir = tmp_path / "artifacts"
    upload_dir = tmp_path / "uploads"
    storage_dir.mkdir(exist_ok=True)
    upload_dir.mkdir(exist_ok=True)
    original_storage, original_upload = settings.STORAGE_PATH, settings.UPLOAD_PATH
    settings.STORAGE_PATH = str(storage_dir)
    settings.UPLOAD_PATH = str(upload_dir)

    yield session

    session.close()
    engine.dispose()
    settings.STORAGE_PATH, settings.UPLOAD_PATH = original_storage, original_upload


@pytest.fixture()
def pilot_xlsx(tmp_path):
    """A small synthetic dataset shaped like the pilot household survey:
    a duplicate row, an out-of-range numeric value, and a disallowed
    categorical value - the same three anomaly types the design doc's
    pilot case describes."""
    np.random.seed(0)
    n = 20
    ids = [f"MEN_{i:03d}" for i in range(1, n + 1)]
    df = pd.DataFrame({
        "id_menage": ids,
        "age_chef": np.random.randint(25, 75, n).tolist(),
        "revenu_mensuel": np.random.randint(50000, 500000, n).tolist(),
        "satisfaction": np.random.choice(
            ["Tres_satisfait", "Satisfait", "Peu_satisfait", "Insatisfait"], n
        ).tolist(),
    })
    df.loc[3, "age_chef"] = 150             # out of range
    df.loc[7, "revenu_mensuel"] = -100      # out of range
    df.loc[10, "satisfaction"] = "Bizarre"  # disallowed value
    dup = df.iloc[5].copy()
    dup_id = dup["id_menage"]
    df = pd.concat([df, pd.DataFrame([dup])], ignore_index=True)

    dictionnaire = pd.DataFrame({
        "variable": ["age_chef", "revenu_mensuel", "satisfaction"],
        "type": ["numeric", "numeric", "text"],
        "min": [18, 0, None],
        "max": [100, 2000000, None],
        "allowed_values": [None, None, "Tres_satisfait,Satisfait,Peu_satisfait,Insatisfait"],
    })
    notes = pd.DataFrame({"menage": ["MEN_004"], "note": ["Âge du chef de ménage à vérifier sur le terrain."]})

    path = tmp_path / "pilote.xlsx"
    with pd.ExcelWriter(path, engine="openpyxl") as writer:
        df.to_excel(writer, sheet_name="Donnees_Brutes", index=False)
        dictionnaire.to_excel(writer, sheet_name="Dictionnaire", index=False)
        notes.to_excel(writer, sheet_name="Notes_Terrain", index=False)

    return {"path": str(path), "dup_id": dup_id, "n_raw": len(df)}
