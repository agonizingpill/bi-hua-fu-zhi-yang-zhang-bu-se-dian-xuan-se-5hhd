import pytest
from fastapi import HTTPException
from sqlalchemy import func, select

from core.records import get, scan
from domain.meter_calibration_model import calibration_batches, calibration_chips, meter_trials
from domain.meter_calibration_schemas import (
    AcceptTrial, ActivateCalibration, ResampleTrial, SubmitCalibration)
from domain import meter_calibration_service as svc

OPERATOR = {'sub': 'operator@demo.test', 'role': 'operator'}
REVIEWER = {'sub': 'reviewer@demo.test', 'role': 'reviewer'}


def chips(n=6, noise=0.0):
    base = [[50, -10, 5], [54, -12, 6], [58, -8, 8], [62, -6, 4],
            [52, -5, 9], [60, -11, 7]]
    payload = []
    for i in range(n):
        new = [float(v) for v in base[i]]
        old = [1.05 * new[0] + 0.4, 1.05 * new[1] - 0.3, 1.05 * new[2] + 0.2]
        if noise:
            old[i % 3] += noise
        payload.append({'chip': f'C{i}',
                        'new_l': new[0], 'new_a': new[1], 'new_b': new[2],
                        'old_l': old[0], 'old_a': old[1], 'old_b': old[2]})
    return payload


def submit(conn, code, n=6, noise=0.0):
    data = SubmitCalibration(code=code, chips=chips(n, noise))
    out = svc.submit_calibration(conn, OPERATOR, data)
    return data, out['token']


def activate(conn, code, token):
    return svc.activate_calibration(conn, REVIEWER, ActivateCalibration(code=code, token=token))


def test_submit_creates_pending_batch_with_chips(conn):
    data, token = submit(conn, 'CAL-A')
    batch = get(conn, calibration_batches, 'CAL-A')
    assert batch['state'] == '待启用'
    assert batch['seq'] == 1
    assert batch['token'] == token
    assert batch['coeff'] is None
    assert len(scan(conn, calibration_chips)) == 6


def test_duplicate_chip_codes_rejected(conn):
    data = SubmitCalibration(code='CAL-D', chips=chips()[:4] + [chips()[0]])
    with pytest.raises(HTTPException) as exc:
        svc.submit_calibration(conn, OPERATOR, data)
    assert exc.value.status_code == 409


def test_activate_good_batch_enables_and_writes_fold_errors(conn):
    _, token = submit(conn, 'CAL-A')
    batch = activate(conn, 'CAL-A', token)
    assert batch['state'] == '已启用'
    assert batch['max_fold_error'] <= 0.5
    assert batch['coeff'] is not None
    rows = [r for r in scan(conn, calibration_chips) if r['batch'] == 'CAL-A']
    assert all(r['fold_error'] is not None for r in rows)


def test_failed_loocv_batch_is_eliminated_and_not_enabled(conn):
    _, token = submit(conn, 'CAL-BAD', noise=0.9)
    batch = activate(conn, 'CAL-BAD', token)
    assert batch['state'] == '淘汰'
    assert batch['max_fold_error'] > 0.5
    assert svc._enabled(conn) is None


def test_later_submitted_batch_supersedes_earlier_active_batch(conn):
    _, token_a = submit(conn, 'CAL-A')
    activate(conn, 'CAL-A', token_a)
    _, token_b = submit(conn, 'CAL-B')
    batch_b = activate(conn, 'CAL-B', token_b)
    assert batch_b['state'] == '已启用'
    assert get(conn, calibration_batches, 'CAL-A')['state'] == '已替代'


def test_early_submitted_batch_finishing_late_cannot_displace_newer_active(conn):
    # 先送审 A，再送审 B；B 先算完先启用，A 之后裁决只能转为已替代。
    _, token_a = submit(conn, 'CAL-A')
    _, token_b = submit(conn, 'CAL-B')
    activate(conn, 'CAL-B', token_b)
    batch_a = activate(conn, 'CAL-A', token_a)
    assert batch_a['state'] == '已替代'
    assert get(conn, calibration_batches, 'CAL-B')['state'] == '已启用'


def test_batch_cannot_be_activated_twice(conn):
    _, token = submit(conn, 'CAL-A')
    activate(conn, 'CAL-A', token)
    with pytest.raises(HTTPException) as exc:
        activate(conn, 'CAL-A', token)
    assert exc.value.status_code == 409


def test_activate_rejects_token_from_other_batch(conn):
    _, token_a = submit(conn, 'CAL-A')
    _, token_b = submit(conn, 'CAL-B')
    with pytest.raises(HTTPException) as exc:
        activate(conn, 'CAL-A', token_b)
    assert exc.value.status_code == 409
    assert get(conn, calibration_batches, 'CAL-A')['state'] == '待启用'


def test_old_instrument_accepted_against_its_own_reading(conn):
    target = [55.0, -7.0, 7.0]
    out = svc.accept_first_trial(conn, OPERATOR, AcceptTrial(
        receipt='RCP-OLD-1', instrument='旧仪',
        read_l=55.1, read_a=-7.0, read_b=7.0,
        target_l=target[0], target_a=target[1], target_b=target[2]))
    assert out['verdict'] == '合格'
    assert out['batch'] is None
    assert out['delta_e'] == pytest.approx(0.1, abs=1e-6)


def test_new_instrument_without_active_batch_is_rejected(conn):
    out = svc.accept_first_trial(conn, OPERATOR, AcceptTrial(
        receipt='RCP-NEW-0', instrument='新仪',
        read_l=55.0, read_a=-7.0, read_b=7.0,
        target_l=55.0, target_a=-7.0, target_b=7.0))
    assert out['verdict'] == '拒收'
    assert out['converted_l'] is None
    assert out['batch'] is None


def test_new_instrument_uses_active_batch_and_passes_within_half_unit(conn):
    _, token = submit(conn, 'CAL-A')
    activate(conn, 'CAL-A', token)
    raw = [55.0, -7.0, 7.0]
    target = [1.05 * raw[0] + 0.4, 1.05 * raw[1] - 0.3, 1.05 * raw[2] + 0.2]
    out = svc.accept_first_trial(conn, OPERATOR, AcceptTrial(
        receipt='RCP-NEW-1', instrument='新仪',
        read_l=raw[0], read_a=raw[1], read_b=raw[2],
        target_l=target[0], target_a=target[1], target_b=target[2]))
    assert out['verdict'] == '合格'
    assert out['batch'] == 'CAL-A'
    assert out['delta_e'] == pytest.approx(0.0, abs=1e-4)


def test_new_instrument_failure_verdict_when_beyond_half_unit(conn):
    _, token = submit(conn, 'CAL-A')
    activate(conn, 'CAL-A', token)
    raw = [55.0, -7.0, 7.0]
    out = svc.accept_first_trial(conn, OPERATOR, AcceptTrial(
        receipt='RCP-NEW-2', instrument='新仪',
        read_l=raw[0], read_a=raw[1], read_b=raw[2],
        target_l=raw[0] + 1.0, target_a=raw[1], target_b=raw[2]))
    assert out['verdict'] == '不合格'
    assert out['delta_e'] > 0.5


def test_retry_same_receipt_returns_stored_record_unchanged(conn):
    _, token = submit(conn, 'CAL-A')
    activate(conn, 'CAL-A', token)
    payload = dict(receipt='RCP-RTX', instrument='新仪',
                   read_l=55.0, read_a=-7.0, read_b=7.0,
                   target_l=58.15, target_a=-7.65, target_b=7.55)
    first = svc.accept_first_trial(conn, OPERATOR, AcceptTrial(**payload))
    # 用完全不同的读数和目标重试同一回执
    retry = svc.accept_first_trial(conn, OPERATOR, AcceptTrial(
        receipt='RCP-RTX', instrument='新仪',
        read_l=99.0, read_a=99.0, read_b=99.0,
        target_l=0.0, target_a=0.0, target_b=0.0))
    assert retry == first
    assert conn.scalar(select(func.count()).select_from(meter_trials)) == 1


def test_resample_keeps_first_trial_batch_even_after_switch(conn):
    _, token_a = submit(conn, 'CAL-A')
    activate(conn, 'CAL-A', token_a)
    raw = [55.0, -7.0, 7.0]
    target = [1.05 * raw[0] + 0.4, 1.05 * raw[1] - 0.3, 1.05 * raw[2] + 0.2]
    first = svc.accept_first_trial(conn, OPERATOR, AcceptTrial(
        receipt='RCP-RS', instrument='新仪',
        read_l=raw[0], read_a=raw[1], read_b=raw[2],
        target_l=target[0] + 0.6, target_a=target[1], target_b=target[2]))
    assert first['verdict'] == '不合格'
    # 新批启用，首测版本应被复样沿用；复样读数换算后落在目标 0.5 以内
    _, token_b = submit(conn, 'CAL-B')
    activate(conn, 'CAL-B', token_b)
    redone = svc.resample_trial(conn, REVIEWER, ResampleTrial(
        receipt='RCP-RS', read_l=55.5714, read_a=raw[1], read_b=raw[2]))
    assert redone['stage'] == '复样'
    assert redone['batch'] == 'CAL-A'
    assert redone['verdict'] == '合格'
    assert redone['delta_e'] <= 0.5


def test_resample_twice_is_rejected(conn):
    _, token = submit(conn, 'CAL-A')
    activate(conn, 'CAL-A', token)
    svc.accept_first_trial(conn, OPERATOR, AcceptTrial(
        receipt='RCP-RS2', instrument='新仪',
        read_l=55.0, read_a=-7.0, read_b=7.0,
        target_l=58.15, target_a=-7.65, target_b=7.55))
    svc.resample_trial(conn, REVIEWER, ResampleTrial(
        receipt='RCP-RS2', read_l=55.0, read_a=-7.0, read_b=7.0))
    with pytest.raises(HTTPException) as exc:
        svc.resample_trial(conn, REVIEWER, ResampleTrial(
            receipt='RCP-RS2', read_l=55.0, read_a=-7.0, read_b=7.0))
    assert exc.value.status_code == 409


def test_rejected_receipt_cannot_be_resampled(conn):
    svc.accept_first_trial(conn, OPERATOR, AcceptTrial(
        receipt='RCP-REJ', instrument='新仪',
        read_l=55.0, read_a=-7.0, read_b=7.0,
        target_l=55.0, target_a=-7.0, target_b=7.0))
    with pytest.raises(HTTPException) as exc:
        svc.resample_trial(conn, REVIEWER, ResampleTrial(
            receipt='RCP-REJ', read_l=55.0, read_a=-7.0, read_b=7.0))
    assert exc.value.status_code == 409
