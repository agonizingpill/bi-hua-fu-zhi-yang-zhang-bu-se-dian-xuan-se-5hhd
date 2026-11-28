import os
import sys
import tempfile
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine

BACKEND = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BACKEND))

os.environ.setdefault('DATABASE_URL', 'sqlite://')
os.environ.setdefault('REDIS_URL', 'redis://localhost:6379/0')
os.environ.setdefault('JWT_SECRET', 'test-secret-0123456789abcdef')

import jwt
from core.config import JWT_SECRET
import core.db as db
from core.db import metadata
import core.queueing as queueing
from domain.calibration_math import calibrate
import domain.meter_calibration_model  # noqa: F401
from core.app import app


def token(role):
    return jwt.encode({'sub': f'{role}@demo.test', 'role': role,
                       'exp': 9_999_999_999}, JWT_SECRET, algorithm='HS256')


@pytest.fixture
def client(monkeypatch):
    tmp = tempfile.NamedTemporaryFile(suffix='.db', delete=False)
    tmp.close()
    engine = create_engine(f"sqlite:///{tmp.name}", connect_args={'check_same_thread': False})
    metadata.bind = engine
    metadata.create_all(engine)
    monkeypatch.setattr(db, 'engine', engine)

    store = {}

    def fake_submit(user, payload):
        tok = f"tok-{len(store) + 1}"
        store[tok] = {'status': 'ready', 'input': payload, 'result': calibrate(payload)}
        return {'token': tok, 'status': 'queued'}

    monkeypatch.setattr(queueing, 'submit', fake_submit)
    monkeypatch.setattr(queueing, 'view', lambda user, tok: store[tok])
    monkeypatch.setattr(queueing, 'result', lambda user, tok: store[tok])
    import domain.meter_calibration_service as service
    monkeypatch.setattr(service, 'submit', fake_submit)
    monkeypatch.setattr(service, 'result', lambda user, tok: store[tok])

    class FakePipe:
        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def __getattr__(self, name):
            return lambda *args, **kwargs: self

        def execute(self):
            return []

    class FakeBroker:
        def ping(self):
            return True

        def pipeline(self):
            return FakePipe()

    monkeypatch.setattr(queueing, 'broker', FakeBroker())
    monkeypatch.setattr('core.app.broker', FakeBroker())

    with TestClient(app) as test_client:
        test_client.headers.update({'Authorization': 'Bearer ' + token('operator')})
        yield test_client, store

    engine.dispose()
    os.unlink(tmp.name)


def chips(noise=0.0):
    base = [[50, -10, 5], [54, -12, 6], [58, -8, 8], [62, -6, 4],
            [52, -5, 9], [60, -11, 7]]
    out = []
    for i, new in enumerate(base):
        old = [1.05 * new[0] + 0.4, 1.05 * new[1] - 0.3, 1.05 * new[2] + 0.2]
        if noise:
            old[i % 3] += noise
        out.append({'chip': f'C{i}',
                    'new_l': float(new[0]), 'new_a': float(new[1]), 'new_b': float(new[2]),
                    'old_l': old[0], 'old_a': old[1], 'old_b': old[2]})
    return out


def auth(http, role):
    http.headers.update({'Authorization': 'Bearer ' + token(role)})


def test_end_to_end_flow_and_workbench(client):
    http, store = client

    anon = TestClient(app)
    assert anon.get('/meter_calibration/batches').status_code == 401

    resp = http.post('/meter_calibration/submit', json={'code': 'CAL-A', 'chips': chips()})
    assert resp.status_code == 200
    tok = resp.json()['token']

    auth(http, 'viewer')
    assert http.post('/meter_calibration/activate',
                     json={'code': 'CAL-A', 'token': tok}).status_code == 403

    auth(http, 'reviewer')
    activated = http.post('/meter_calibration/activate',
                          json={'code': 'CAL-A', 'token': tok}).json()
    assert activated['state'] == '已启用'

    raw = [55.0, -7.0, 7.0]
    target = [1.05 * raw[0] + 0.4, 1.05 * raw[1] - 0.3, 1.05 * raw[2] + 0.2]
    auth(http, 'operator')
    first = http.post('/meter_calibration/first-trial', json={
        'receipt': 'RCP-1', 'instrument': '新仪',
        'read_l': raw[0], 'read_a': raw[1], 'read_b': raw[2],
        'target_l': target[0], 'target_a': target[1], 'target_b': target[2]}).json()
    assert first['verdict'] == '合格'
    assert first['batch'] == 'CAL-A'

    bench = http.get('/meter_calibration/workbench/RCP-1').json()
    assert bench['trial']['raw_l'] == 55.0
    assert bench['trial']['converted_l'] is not None
    assert bench['trial']['verdict'] == '合格'
    assert bench['batch']['code'] == 'CAL-A'

    retry = http.post('/meter_calibration/first-trial', json={
        'receipt': 'RCP-1', 'instrument': '新仪',
        'read_l': 99, 'read_a': 99, 'read_b': 99,
        'target_l': 0, 'target_a': 0, 'target_b': 0}).json()
    assert retry == first


def test_new_meter_rejected_without_version(client):
    http, _ = client
    body = http.post('/meter_calibration/first-trial', json={
        'receipt': 'RCP-NONE', 'instrument': '新仪',
        'read_l': 55, 'read_a': -7, 'read_b': 7,
        'target_l': 55, 'target_a': -7, 'target_b': 7}).json()
    assert body['verdict'] == '拒收'
    assert body['converted_l'] is None
    auth(http, 'reviewer')
    assert http.post('/meter_calibration/resample', json={
        'receipt': 'RCP-NONE', 'read_l': 55, 'read_a': -7, 'read_b': 7}).status_code == 409


def test_failed_batch_eliminated_and_late_batch_kept(client):
    http, _ = client
    token_a = http.post('/meter_calibration/submit',
                        json={'code': 'CAL-A', 'chips': chips()}).json()['token']
    token_b = http.post('/meter_calibration/submit',
                        json={'code': 'CAL-B', 'chips': chips()}).json()['token']
    auth(http, 'reviewer')
    assert http.post('/meter_calibration/activate',
                     json={'code': 'CAL-B', 'token': token_b}).json()['state'] == '已启用'
    late = http.post('/meter_calibration/activate',
                     json={'code': 'CAL-A', 'token': token_a}).json()
    assert late['state'] == '已替代'
    assert [b['code'] for b in http.get('/meter_calibration/batches').json()
            if b['state'] == '已启用'] == ['CAL-B']

    token_bad = http.post('/meter_calibration/submit',
                          json={'code': 'CAL-BAD', 'chips': chips(noise=0.9)}).json()['token']
    bad = http.post('/meter_calibration/activate',
                    json={'code': 'CAL-BAD', 'token': token_bad}).json()
    assert bad['state'] == '淘汰'
    assert bad['max_fold_error'] > 0.5
    assert [b['code'] for b in http.get('/meter_calibration/batches').json()
            if b['state'] == '已启用'] == ['CAL-B']
