import numpy as np


def _design(matrix):
    points = np.asarray(matrix, dtype=float)
    return np.column_stack([points, np.ones(len(points))])


def fit_affine(chips):
    """新仪 Lab → 旧仪 Lab 的最小二乘仿射换算，返回 3x4 系数（含截距列）。"""
    x = _design([[c['new_l'], c['new_a'], c['new_b']] for c in chips])
    y = np.asarray([[c['old_l'], c['old_a'], c['old_b']] for c in chips], dtype=float)
    coeff, *_ = np.linalg.lstsq(x, y, rcond=None)
    return np.round(coeff.T, 6).tolist()


def apply_affine(coeff, point):
    design = np.asarray([point[0], point[1], point[2], 1.0], dtype=float)
    return (np.asarray(coeff, dtype=float) @ design).tolist()


def delta_e76(left, right):
    return float(np.linalg.norm(np.asarray(left, dtype=float) - np.asarray(right, dtype=float)))


def calibrate(data):
    """轮流留出整块：每次留出一块色片，用其余色片拟合，再换算留出块与旧仪真值比 ΔE76。"""
    chips = data['chips']
    if len(chips) < 4:
        raise ValueError('对照色片不足 4 块，无法拟合仿射换算')
    folds = []
    worst = 0.0
    for index, held in enumerate(chips):
        training = [chip for j, chip in enumerate(chips) if j != index]
        coeff = fit_affine(training)
        converted = apply_affine(coeff, [held['new_l'], held['new_a'], held['new_b']])
        error = round(delta_e76(converted, [held['old_l'], held['old_a'], held['old_b']]), 6)
        worst = max(worst, error)
        folds.append({'chip': held['chip'], 'fold_error': error,
                      'converted': [round(v, 6) for v in converted]})
    final_coeff = fit_affine(chips)
    return {'coeff': final_coeff, 'max_fold_error': round(worst, 6),
            'threshold': 0.5, 'passed': worst <= 0.5, 'folds': folds}
