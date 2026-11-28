from datetime import datetime, timezone

from sqlalchemy import func, select

from core.queueing import result, submit
from core.records import get, insert, need, scan, update
from domain.calibration_math import apply_affine, delta_e76
from domain.meter_calibration_model import calibration_batches, calibration_chips, meter_trials

LIMIT = 0.5


def _next_seq(conn):
    current = conn.scalar(select(func.coalesce(func.max(calibration_batches.c.seq), 0)))
    return int(current) + 1


def _enabled(conn, lock=False):
    query = select(calibration_batches).where(calibration_batches.c.state == '已启用')
    if lock:
        query = query.with_for_update()
    row = conn.execute(query).mappings().first()
    return dict(row) if row else None


def submit_calibration(conn, user, data):
    names = [chip.chip for chip in data.chips]
    need(len(names) >= 4, '对照色片不足 4 块，无法拟合仿射换算')
    need(len(names) == len(set(names)), '同一批次内色片编号重复')
    for chip in data.chips:
        for axis, value in (('L', chip.old_l), ('a', chip.old_a), ('b', chip.old_b),
                            ('L', chip.new_l), ('a', chip.new_a), ('b', chip.new_b)):
            need(-500 <= value <= 500, f'色片 {chip.chip} 的 {axis} 读数超出合理量纲')
    seq = _next_seq(conn)
    queued = submit(user, {'kind': 'meter_calibration', 'batch': data.code,
                           'chips': [chip.model_dump() for chip in data.chips]})
    insert(conn, calibration_batches, code=data.code, seq=seq, state='待启用',
           token=queued['token'], coeff=None, max_fold_error=None,
           chip_count=len(data.chips), submitted_by=user['sub'], activated_at=None)
    for chip in data.chips:
        insert(conn, calibration_chips, code=f"{data.code}:{chip.chip}", batch=data.code,
               **chip.model_dump(), fold_error=None)
    return {'code': data.code, 'seq': seq, **queued}


def activate_calibration(conn, user, data):
    batch = get(conn, calibration_batches, data.code, lock=True)
    need(batch['state'] == '待启用', '该批次已裁决，不能重复启用')
    run = result(user, data.token)
    need(run['input'].get('batch') == data.code, '拟合凭证与校准批次不匹配')
    metric = run['result']
    folds = {fold['chip']: fold['fold_error'] for fold in metric['folds']}
    for chip in scan(conn, calibration_chips):
        if chip['batch'] == data.code:
            update(conn, calibration_chips, chip['code'], fold_error=folds[chip['chip']])
    if not metric['passed']:
        update(conn, calibration_batches, data.code, state='淘汰',
               coeff=metric['coeff'], max_fold_error=metric['max_fold_error'])
        return get(conn, calibration_batches, data.code)
    # 先送审但晚算完的批次不得顶掉已启用的新批：只按提交序号比较。
    active = _enabled(conn, lock=True)
    if active is not None and active['seq'] > batch['seq']:
        update(conn, calibration_batches, data.code, state='已替代',
               coeff=metric['coeff'], max_fold_error=metric['max_fold_error'])
        return get(conn, calibration_batches, data.code)
    if active is not None:
        update(conn, calibration_batches, active['code'], state='已替代')
    update(conn, calibration_batches, data.code, state='已启用', coeff=metric['coeff'],
           max_fold_error=metric['max_fold_error'], token=data.token,
           activated_at=datetime.now(timezone.utc).isoformat())
    return get(conn, calibration_batches, data.code)


def accept_first_trial(conn, user, data):
    existing = conn.execute(select(meter_trials).where(meter_trials.c.code == data.receipt)) \
        .mappings().first()
    if existing is not None:
        # 重试同一回执：原样返回，不改换已存版本与结论。
        return dict(existing)
    raw = [data.read_l, data.read_a, data.read_b]
    target = [data.target_l, data.target_a, data.target_b]
    if data.instrument == '旧仪':
        converted, batch_code = raw, None
    else:
        active = _enabled(conn)
        if active is None:
            # 无启用版本：拒收，不落换算值。
            insert(conn, meter_trials, code=data.receipt, instrument=data.instrument,
                   batch=None, stage='首测', raw_l=raw[0], raw_a=raw[1], raw_b=raw[2],
                   target_l=target[0], target_a=target[1], target_b=target[2],
                   converted_l=None, converted_a=None, converted_b=None,
                   delta_e=0.0, verdict='拒收')
            return get(conn, meter_trials, data.receipt)
        converted = [round(v, 6) for v in apply_affine(active['coeff'], raw)]
        batch_code = active['code']
    error = round(delta_e76(converted, target), 6)
    verdict = '合格' if error <= LIMIT else '不合格'
    insert(conn, meter_trials, code=data.receipt, instrument=data.instrument,
           batch=batch_code, stage='首测', raw_l=raw[0], raw_a=raw[1], raw_b=raw[2],
           target_l=target[0], target_a=target[1], target_b=target[2],
           converted_l=converted[0], converted_a=converted[1], converted_b=converted[2],
           delta_e=error, verdict=verdict)
    return get(conn, meter_trials, data.receipt)


def resample_trial(conn, user, data):
    first = get(conn, meter_trials, data.receipt, lock=True)
    need(first['verdict'] != '拒收', '拒收回执无启用换算版本，不能复样')
    need(first['stage'] == '首测', '该回执已复样，不能再次复样')
    # 复样沿用首测版本：即使启用版已切换，也取首测固化的批次系数。
    raw = [data.read_l, data.read_a, data.read_b]
    target = [first['target_l'], first['target_a'], first['target_b']]
    if first['batch'] is None:
        converted = raw
    else:
        batch = get(conn, calibration_batches, first['batch'])
        converted = [round(v, 6) for v in apply_affine(batch['coeff'], raw)]
    error = round(delta_e76(converted, target), 6)
    verdict = '合格' if error <= LIMIT else '不合格'
    update(conn, meter_trials, data.receipt, stage='复样',
           raw_l=raw[0], raw_a=raw[1], raw_b=raw[2],
           converted_l=converted[0], converted_a=converted[1], converted_b=converted[2],
           delta_e=error, verdict=verdict)
    return get(conn, meter_trials, data.receipt)


def lookup_receipt(conn, user, receipt):
    return get(conn, meter_trials, receipt)
