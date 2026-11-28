from sqlalchemy import CheckConstraint, Column, Float, ForeignKey, Integer, JSON, String, Table

from core.db import metadata


# 新色差仪→旧色差仪的换算校准批次。
# state: 待启用 / 已启用 / 已淘汰（留出整块检验超 0.5）/ 已替代（被更新的已启用批顶替）
calibration_batches = Table('calibration_batches', metadata,
    Column('code', String(64), primary_key=True),
    Column('seq', Integer, nullable=False, unique=True),
    Column('state', String(16), nullable=False),
    Column('token', String(64), nullable=True, unique=True),
    Column('coeff', JSON, nullable=True),
    Column('max_fold_error', Float, nullable=True),
    Column('chip_count', Integer, nullable=False),
    Column('submitted_by', String(120), nullable=False),
    Column('activated_at', String(40), nullable=True),
    CheckConstraint('seq >= 1'),
    CheckConstraint('chip_count >= 4'),
    CheckConstraint("state IN ('待启用','已启用','淘汰','已替代')"),
    CheckConstraint('max_fold_error IS NULL OR max_fold_error >= 0'),
)


# 同一批对照色片在两台仪器上的配对读数；fold_error 为轮流留出整块检验时该块的 ΔE76。
calibration_chips = Table('calibration_chips', metadata,
    Column('code', String(120), primary_key=True),
    Column('batch', String(64), ForeignKey('calibration_batches.code'), nullable=False),
    Column('chip', String(64), nullable=False),
    Column('old_l', Float, nullable=False),
    Column('old_a', Float, nullable=False),
    Column('old_b', Float, nullable=False),
    Column('new_l', Float, nullable=False),
    Column('new_a', Float, nullable=False),
    Column('new_b', Float, nullable=False),
    Column('fold_error', Float, nullable=True),
    CheckConstraint('fold_error IS NULL OR fold_error >= 0'),
)


# 试色回执与验收结论。首测固化当时启用的校准版本，复样沿用首测版本。
meter_trials = Table('meter_trials', metadata,
    Column('code', String(120), primary_key=True),
    Column('instrument', String(8), nullable=False),
    Column('batch', String(64), ForeignKey('calibration_batches.code'), nullable=True),
    Column('stage', String(8), nullable=False),
    Column('raw_l', Float, nullable=False),
    Column('raw_a', Float, nullable=False),
    Column('raw_b', Float, nullable=False),
    Column('target_l', Float, nullable=False),
    Column('target_a', Float, nullable=False),
    Column('target_b', Float, nullable=False),
    Column('converted_l', Float, nullable=True),
    Column('converted_a', Float, nullable=True),
    Column('converted_b', Float, nullable=True),
    Column('delta_e', Float, nullable=False),
    Column('verdict', String(8), nullable=False),
    CheckConstraint("instrument IN ('旧仪','新仪')"),
    CheckConstraint("stage IN ('首测','复样')"),
    CheckConstraint("verdict IN ('合格','不合格','拒收')"),
    CheckConstraint('delta_e >= 0'),
)
