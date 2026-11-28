import os
import sys
from pathlib import Path

BACKEND = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BACKEND))

os.environ.setdefault('DATABASE_URL', 'sqlite://')
os.environ.setdefault('REDIS_URL', 'redis://localhost:6379/0')
os.environ.setdefault('JWT_SECRET', 'test-secret')

import pytest
from sqlalchemy import create_engine

import core.db as db
from core.db import metadata
import domain.meter_calibration_model  # noqa: F401  注册新表
import domain.dry_swatches_model  # noqa: F401
import domain.proof_regions_model  # noqa: F401
import domain.shade_studies_model  # noqa: F401
import domain.patch_slots_model  # noqa: F401


@pytest.fixture
def conn(monkeypatch):
    engine = create_engine('sqlite://')
    metadata.bind = engine
    metadata.create_all(engine)

    import core.queueing as queueing
    store = {}

    def fake_submit(user, payload):
        token = f"tok-{len(store) + 1}"
        from domain.calibration_math import calibrate
        store[token] = {'status': 'ready', 'input': payload,
                        'result': calibrate(payload)}
        return {'token': token, 'status': 'queued'}

    def fake_result(user, token):
        assert token in store, '计算任务不存在或已过期'
        return store[token]

    monkeypatch.setattr(db, 'engine', engine)
    monkeypatch.setattr(queueing, 'submit', fake_submit)
    monkeypatch.setattr(queueing, 'result', fake_result)

    import domain.meter_calibration_service as service
    monkeypatch.setattr(service, 'submit', fake_submit, raising=False)
    monkeypatch.setattr(service, 'result', fake_result, raising=False)

    with engine.begin() as connection:
        yield connection

    engine.dispose()
