# -*- coding: utf-8 -*-
"""基于本地已对账历史对局的 ZZZ 估价在线滚动偏差校准与动态边际限价。

严禁读取已校准后的预测值做二次校准：
- v1.2.68+（plugin_version_code >= 78）只读 dataset.jsonl 中的 ``zzz_raw_prediction``；
- 历史未校准版本（plugin_version_code < 78）通过增量缓存读取 match 文件中的原始预测。
"""
from __future__ import annotations

from dataclasses import dataclass
import json
import logging
from pathlib import Path
from statistics import median

log = logging.getLogger(__name__)

DEFAULT_WINDOW = 50
MIN_SAMPLES = 20
MAX_ABS_BIAS = 1_000_000
MIN_EFFECTIVE_BIAS = 50_000
MIN_TOTAL_CELLS = 90
MAX_TOTAL_CELLS = 115
CALIBRATION_INTRODUCED_VERSION_CODE = 78
CACHE_FILENAME = 'zzz_calibration_cache.json'
# 大货局引擎本身无系统性高估，按场次在常规→大货区间内线性衰减去偏量。
_BIAS_TAPER_BOUNDS = {
    'vip': (7_200_000, 8_800_000),
    'mid': (3_600_000, 4_400_000),
    'low': (1_800_000, 2_200_000),
}
_NORMAL_BIAS_CEILING = {
    'vip': 7_800_000,
    'mid': 3_900_000,
    'low': 1_950_000,
}
_UNCERTAIN_BIAS_CAP_RATIO = 0.45


@dataclass(frozen=True)
class ZzzCalibration:
    """单场次 ZZZ 估价校准参数。"""

    sample_count: int = 0
    median_bias: int = 0
    median_total_cells: int | None = None
    active: bool = False


def _positive_int(value) -> int | None:
    if isinstance(value, bool) or value is None:
        return None
    try:
        num = int(value)
    except (TypeError, ValueError):
        return None
    return num if num > 0 else None


def _clamp_cells(value: int | None) -> int | None:
    if value is None or value <= 0:
        return None
    return max(MIN_TOTAL_CELLS, min(MAX_TOTAL_CELLS, int(value)))


def _read_match_raw_prediction(match_path: Path) -> int | None:
    if not match_path.is_file():
        return None
    try:
        data = json.loads(match_path.read_text(encoding='utf-8'))
    except (OSError, ValueError):
        return None
    history = data.get('valuation_history')
    if not isinstance(history, list) or not history:
        return None
    last = history[-1]
    if not isinstance(last, dict):
        return None
    hud = last.get('hud')
    if isinstance(hud, dict):
        raw_pred = _positive_int(hud.get('raw_prediction'))
        if raw_pred is not None:
            return raw_pred
    return _positive_int(last.get('prediction'))


def _load_cache(cache_path: Path) -> dict[str, dict]:
    if not cache_path.is_file():
        return {}
    try:
        raw = json.loads(cache_path.read_text(encoding='utf-8'))
    except (OSError, ValueError):
        return {}
    return raw if isinstance(raw, dict) else {}


def _save_cache(cache_path: Path, cache: dict[str, dict]) -> None:
    tmp_path = cache_path.with_suffix('.tmp')
    try:
        cache_path.parent.mkdir(parents=True, exist_ok=True)
        tmp_path.write_text(
            json.dumps(cache, ensure_ascii=False, separators=(',', ':')),
            encoding='utf-8',
        )
        tmp_path.replace(cache_path)
    except OSError:
        log.debug('写入 ZZZ 校准缓存失败：%s', cache_path, exc_info=True)
        try:
            if tmp_path.exists():
                tmp_path.unlink()
        except OSError:
            pass


def load_zzz_calibration(
    data_dir: Path | None,
    *,
    tier: str = 'vip',
    window: int = DEFAULT_WINDOW,
    min_samples: int = MIN_SAMPLES,
    write_cache: bool = True,
) -> ZzzCalibration:
    """从本地 dataset.jsonl 计算指定场次的滚动中位偏差与总格数先验。"""
    if data_dir is None:
        return ZzzCalibration()
    settlement_dir = Path(data_dir) / 'settlements'
    dataset_path = settlement_dir / 'dataset.jsonl'
    if not dataset_path.is_file():
        return ZzzCalibration()

    cache_path = settlement_dir / CACHE_FILENAME
    cache = _load_cache(cache_path)
    cache_dirty = False
    records: list[dict] = []

    try:
        lines = dataset_path.read_text(encoding='utf-8').splitlines()
    except OSError:
        return ZzzCalibration()

    for line in lines:
        line = line.strip()
        if not line:
            continue
        try:
            row = json.loads(line)
        except ValueError:
            continue
        if not isinstance(row, dict) or row.get('reconciled') is not True:
            continue
        actual = _positive_int(row.get('blind_box_value'))
        if actual is None:
            continue
        row_tier = str(row.get('zzz_tier') or 'vip')
        if row_tier != tier:
            continue
        # 跳过明确未进入终拍的异常局；历史数据无该字段（None）照常保留。
        if row.get('zzz_eval_final') is False:
            continue
        cells = _positive_int(row.get('total_cells'))
        raw_pred = _positive_int(row.get('zzz_raw_prediction'))
        if raw_pred is None:
            try:
                version_code = int(row.get('plugin_version_code') or 0)
            except (TypeError, ValueError):
                version_code = 0
            # v1.2.68+ 若未记录 zzz_raw_prediction 则跳过，防止误读已校准值形成闭环。
            if version_code >= CALIBRATION_INTRODUCED_VERSION_CODE:
                continue
            stamp = str(row.get('stamp') or '')
            if not stamp:
                continue
            cached = cache.get(stamp)
            if isinstance(cached, dict):
                raw_pred = _positive_int(cached.get('raw_pred'))
                if cells is None:
                    cells = _positive_int(cached.get('cells'))
            else:
                match_file = row.get('match_file')
                match_path = Path(str(match_file)) if match_file else None
                if match_path is None or not match_path.is_file():
                    match_path = Path(data_dir) / 'matches' / f'{stamp}.json'
                raw_pred = _read_match_raw_prediction(match_path)
                cache[stamp] = {
                    'raw_pred': raw_pred,
                    'actual': actual,
                    'cells': cells,
                    'tier': row_tier,
                }
                cache_dirty = True
        if raw_pred is None:
            continue
        records.append({
            'raw_pred': raw_pred,
            'actual': actual,
            'cells': cells,
        })

    if cache_dirty and write_cache:
        _save_cache(cache_path, cache)

    recent = records[-max(1, int(window)):] if window > 0 else records
    cell_values = [r['cells'] for r in recent if r['cells'] is not None]
    med_cells = _clamp_cells(int(round(median(cell_values)))) if cell_values else None
    count = len(recent)
    if count < max(1, int(min_samples)):
        return ZzzCalibration(
            sample_count=count,
            median_bias=0,
            median_total_cells=med_cells,
            active=False,
        )

    ceiling = _NORMAL_BIAS_CEILING.get(tier)
    if ceiling is not None:
        normal_recent = [r for r in recent if r['raw_pred'] < ceiling]
        bias_source = normal_recent if len(normal_recent) >= max(15, min_samples * 3 // 4) else recent
    else:
        bias_source = recent
    raw_bias = int(round(median(r['raw_pred'] - r['actual'] for r in bias_source)))
    clamped_bias = max(-MAX_ABS_BIAS, min(MAX_ABS_BIAS, raw_bias))
    if abs(clamped_bias) < MIN_EFFECTIVE_BIAS:
        clamped_bias = 0
    return ZzzCalibration(
        sample_count=count,
        median_bias=clamped_bias,
        median_total_cells=med_cells,
        active=True,
    )


def effective_calibration_bias(
    *,
    raw_ev: int,
    median_bias: int,
    tier: str = 'vip',
    exact_priced_sum: int = 0,
    whole_total: int | None = None,
) -> int:
    """按预测区间与已精确锁价占比计算当前帧实际去偏量。"""
    if whole_total is not None or median_bias == 0:
        return 0
    eff = int(median_bias)
    if eff > 0 and tier in _BIAS_TAPER_BOUNDS:
        lo, hi = _BIAS_TAPER_BOUNDS[tier]
        if raw_ev >= hi:
            eff = 0
        elif raw_ev > lo:
            eff = int(round(eff * (hi - raw_ev) / (hi - lo)))
    if eff > 0 and exact_priced_sum > 0:
        uncertain = max(0, int(raw_ev) - int(exact_priced_sum))
        eff = min(eff, int(round(_UNCERTAIN_BIAS_CAP_RATIO * uncertain)))
    return eff


def calibrated_margin_cap(
    *,
    cal_ev: int,
    raw_low: int,
    raw_upper: int,
    entry_fee: int,
    spend: int,
    start_bid: int,
    bid_step: int,
    risk_mode: str = 'balanced_agg',
) -> int:
    """结合校准预测与原始区间宽度计算向下对齐网格的安全限价。

    使用原始 ``raw_low`` 与 ``raw_upper - raw_low``，避免偏差单边截断后扭曲安全边际；
    随 ``risk_mode`` 联动调整安全边际系数与下界封顶策略。
    """
    step = max(1, int(bid_step))
    spread = max(0, int(raw_upper) - int(raw_low))
    if risk_mode == 'conservative':
        margin_bound = int(cal_ev) - int(round(0.45 * spread))
        safe_total = min(int(raw_low) - step // 2, margin_bound) if int(raw_low) > 0 else margin_bound
    elif risk_mode == 'aggressive':
        margin_bound = int(cal_ev) - int(round(0.22 * spread))
        safe_total = min(int(cal_ev) - step, margin_bound)
    else:
        margin_bound = int(cal_ev) - int(round(0.35 * spread))
        safe_total = min(int(raw_low), margin_bound) if int(raw_low) > 0 else margin_bound
    net_cap = safe_total - max(0, int(entry_fee)) - max(0, int(spend))
    if net_cap < int(start_bid):
        return 0
    return int(start_bid) + ((net_cap - int(start_bid)) // step) * step
