import math

import pytest

from domain.calibration_math import apply_affine, calibrate, delta_e76, fit_affine


def affine_chips(n=6, noise=0.0):
    # 构造满足严格仿射关系的配对数据：old = 1.05*new + [0.4, -0.3, 0.2]
    # 前四点取独立方向，保证 3 通道设计矩阵满秩。
    base = [[50, -10, 5], [54, -12, 6], [58, -8, 8], [62, -6, 4],
            [52, -5, 9], [60, -11, 7]]
    chips = []
    for i in range(n):
        new = [float(v) for v in base[i]]
        old = [1.05 * new[0] + 0.4, 1.05 * new[1] - 0.3, 1.05 * new[2] + 0.2]
        if noise:
            old = [v + (noise if j == i % 3 else 0.0) for j, v in enumerate(old)]
        chips.append({'chip': f'C{i}',
                      'new_l': new[0], 'new_a': new[1], 'new_b': new[2],
                      'old_l': old[0], 'old_a': old[1], 'old_b': old[2]})
    return chips


def test_fit_affine_recovers_known_transform():
    chips = affine_chips()
    coeff = fit_affine(chips)
    point = [55.0, -7.0, 7.0]
    out = apply_affine(coeff, point)
    expected = [1.05 * point[0] + 0.4, 1.05 * point[1] - 0.3, 1.05 * point[2] + 0.2]
    for got, want in zip(out, expected):
        assert math.isclose(got, want, abs_tol=1e-4)


def test_loocv_passes_when_transform_exact():
    result = calibrate({'chips': affine_chips()})
    assert result['passed'] is True
    assert result['max_fold_error'] <= 0.5
    assert len(result['folds']) == 6
    assert all(f['fold_error'] < 1e-3 for f in result['folds'])
    assert len(result['coeff']) == 3 and len(result['coeff'][0]) == 4


def test_loocv_rejects_when_any_chip_exceeds_half_unit():
    chips = affine_chips(noise=0.9)
    result = calibrate({'chips': chips})
    assert result['max_fold_error'] > 0.5
    assert result['passed'] is False


def test_delta_e76_is_euclidean():
    assert math.isclose(delta_e76([0, 0, 0], [3, 4, 0]), 5.0, rel_tol=1e-9)


def test_calibrate_requires_enough_chips():
    with pytest.raises(ValueError):
        calibrate({'chips': affine_chips()[:3]})
