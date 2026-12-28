"""Zero-dependency business data analytics atomics: dataset profiling, funnels, cohort retention & attribution."""

from __future__ import annotations

import math
import statistics
from typing import Any

from astronverse.actionlib.atomic import atomicMg


def _percentile(sorted_vals: list[float], pct: float) -> float:
    if not sorted_vals:
        return 0.0
    if len(sorted_vals) == 1:
        return sorted_vals[0]
    k = (len(sorted_vals) - 1) * pct
    f = math.floor(k)
    c = math.ceil(k)
    if f == c:
        return sorted_vals[int(k)]
    return sorted_vals[f] * (c - k) + sorted_vals[c] * (k - f)


class DataAnalysisExt:
    """Structured business analytics: profiling, IQR outliers, conversion funnels, cohorts & attribution."""

    @staticmethod
    @atomicMg.atomic(
        "DataAnalysisExt",
        inputList=[atomicMg.param("rows", types="List")],
        outputList=[atomicMg.param("profile", types="Dict")],
    )
    def profile_dataset(rows: list[dict[str, Any]]) -> dict[str, Any]:
        """Profile a list of row dicts: missing rates, distinct counts, numeric quantiles & IQR outliers."""
        if not isinstance(rows, list) or not rows:
            return {"row_count": 0, "columns": {}}

        col_names: list[str] = []
        seen: set[str] = set()
        for r in rows:
            if isinstance(r, dict):
                for k in r:
                    if k not in seen:
                        seen.add(k)
                        col_names.append(k)

        total = len(rows)
        cols: dict[str, Any] = {}
        for col in col_names:
            raw_vals = [r.get(col) if isinstance(r, dict) else None for r in rows]
            missing = sum(1 for v in raw_vals if v is None or v == "")
            non_null = [v for v in raw_vals if v is not None and v != ""]
            distinct = len({str(v) for v in non_null})

            nums: list[tuple[int, float]] = []
            for idx, v in enumerate(raw_vals):
                if isinstance(v, bool) or v is None or v == "":
                    continue
                try:
                    nums.append((idx, float(v)))
                except (TypeError, ValueError):
                    pass

            col_info: dict[str, Any] = {
                "non_null": len(non_null),
                "missing": missing,
                "missing_rate": round(missing / total, 4),
                "distinct": distinct,
            }
            if non_null and len(nums) == len(non_null):
                vals = sorted(x for _, x in nums)
                q1 = _percentile(vals, 0.25)
                q3 = _percentile(vals, 0.75)
                iqr = q3 - q1
                low, high = q1 - 1.5 * iqr, q3 + 1.5 * iqr
                outliers = [idx for idx, x in nums if x < low or x > high]
                col_info["numeric"] = {
                    "min": vals[0],
                    "max": vals[-1],
                    "mean": round(statistics.fmean(vals), 4),
                    "median": round(statistics.median(vals), 4),
                    "std": round(statistics.pstdev(vals), 4) if len(vals) > 1 else 0.0,
                    "q1": round(q1, 4),
                    "q3": round(q3, 4),
                    "outlier_count": len(outliers),
                    "outlier_indices": outliers[:50],
                }
            cols[col] = col_info

        return {"row_count": total, "column_count": len(col_names), "columns": cols}

    @staticmethod
    @atomicMg.atomic(
        "DataAnalysisExt",
        inputList=[
            atomicMg.param("events", types="List"),
            atomicMg.param("steps", types="List"),
            atomicMg.param("user_key", types="Str", required=False),
            atomicMg.param("step_key", types="Str", required=False),
        ],
        outputList=[atomicMg.param("funnel", types="Dict")],
    )
    def analyze_funnel(
        events: list[dict[str, Any]],
        steps: list[str],
        user_key: str = "user_id",
        step_key: str = "step",
    ) -> dict[str, Any]:
        """Compute sequential conversion funnel across ordered steps."""
        if not steps:
            raise ValueError("steps must be a non-empty list")

        user_steps: dict[str, set[str]] = {}
        for ev in events or []:
            if not isinstance(ev, dict):
                continue
            uid = str(ev.get(user_key, "")).strip()
            st = str(ev.get(step_key, "")).strip()
            if uid and st:
                user_steps.setdefault(uid, set()).add(st)

        # Sequential qualification: a user reaches step i only if they completed all prior steps 0..i
        qualified = set(user_steps.keys())
        stages: list[dict[str, Any]] = []
        first_count = 0
        prev_count = 0

        for idx, step_name in enumerate(steps):
            qualified = {u for u in qualified if step_name in user_steps[u]}
            cnt = len(qualified)
            if idx == 0:
                first_count = cnt
                step_conv = 1.0 if cnt > 0 else 0.0
                dropoff = 0
            else:
                step_conv = round(cnt / prev_count, 4) if prev_count > 0 else 0.0
                dropoff = max(0, prev_count - cnt)
            overall_conv = round(cnt / first_count, 4) if first_count > 0 else 0.0
            stages.append(
                {
                    "step": step_name,
                    "users": cnt,
                    "step_conversion": step_conv,
                    "overall_conversion": overall_conv,
                    "dropoff_users": dropoff,
                }
            )
            prev_count = cnt

        return {
            "total_unique_users": len(user_steps),
            "overall_conversion": stages[-1]["overall_conversion"] if stages else 0.0,
            "stages": stages,
        }

    @staticmethod
    @atomicMg.atomic(
        "DataAnalysisExt",
        inputList=[
            atomicMg.param("events", types="List"),
            atomicMg.param("user_key", types="Str", required=False),
            atomicMg.param("period_key", types="Str", required=False),
        ],
        outputList=[atomicMg.param("cohort_matrix", types="Dict")],
    )
    def analyze_cohort_retention(
        events: list[dict[str, Any]],
        user_key: str = "user_id",
        period_key: str = "period",
    ) -> dict[str, Any]:
        """Compute cohort retention matrix grouped by each user's first observed period."""
        user_periods: dict[str, set[str]] = {}
        all_periods: set[str] = set()
        for ev in events or []:
            if not isinstance(ev, dict):
                continue
            uid = str(ev.get(user_key, "")).strip()
            per = str(ev.get(period_key, "")).strip()
            if uid and per:
                user_periods.setdefault(uid, set()).add(per)
                all_periods.add(per)

        ordered_periods = sorted(all_periods)
        period_idx = {p: i for i, p in enumerate(ordered_periods)}

        cohorts: dict[str, set[str]] = {}
        for uid, pers in user_periods.items():
            first_p = min(pers, key=lambda x: period_idx[x])
            cohorts.setdefault(first_p, set()).add(uid)

        matrix: dict[str, dict[str, Any]] = {}
        for cohort_p in sorted(cohorts.keys(), key=lambda x: period_idx[x]):
            members = cohorts[cohort_p]
            base_idx = period_idx[cohort_p]
            size = len(members)
            retention: dict[str, float] = {}
            for offset in range(len(ordered_periods) - base_idx):
                target_p = ordered_periods[base_idx + offset]
                active = sum(1 for u in members if target_p in user_periods[u])
                retention[f"p+{offset}"] = round(active / size, 4) if size > 0 else 0.0
            matrix[cohort_p] = {"cohort_size": size, "retention": retention}

        return {"periods": ordered_periods, "cohorts": matrix}

    @staticmethod
    @atomicMg.atomic(
        "DataAnalysisExt",
        inputList=[
            atomicMg.param("before_rows", types="List"),
            atomicMg.param("after_rows", types="List"),
            atomicMg.param("dimension_key", types="Str"),
            atomicMg.param("metric_key", types="Str"),
        ],
        outputList=[atomicMg.param("attribution", types="Dict")],
    )
    def analyze_dimension_attribution(
        before_rows: list[dict[str, Any]],
        after_rows: list[dict[str, Any]],
        dimension_key: str,
        metric_key: str,
    ) -> dict[str, Any]:
        """Decompose overall metric change across dimension values to identify top positive/negative drivers."""
        agg_before: dict[str, float] = {}
        agg_after: dict[str, float] = {}

        for row in before_rows or []:
            if isinstance(row, dict) and dimension_key in row:
                dim = str(row[dimension_key])
                agg_before[dim] = agg_before.get(dim, 0.0) + float(row.get(metric_key) or 0.0)
        for row in after_rows or []:
            if isinstance(row, dict) and dimension_key in row:
                dim = str(row[dimension_key])
                agg_after[dim] = agg_after.get(dim, 0.0) + float(row.get(metric_key) or 0.0)

        total_before = sum(agg_before.values())
        total_after = sum(agg_after.values())
        total_delta = total_after - total_before

        dims = sorted(set(agg_before.keys()) | set(agg_after.keys()))
        breakdown: list[dict[str, Any]] = []
        for dim in dims:
            b = agg_before.get(dim, 0.0)
            a = agg_after.get(dim, 0.0)
            delta = a - b
            share = round(delta / total_delta, 4) if abs(total_delta) > 1e-12 else 0.0
            breakdown.append(
                {
                    "dimension": dim,
                    "before": round(b, 4),
                    "after": round(a, 4),
                    "delta": round(delta, 4),
                    "contribution_share": share,
                }
            )
        breakdown.sort(key=lambda x: abs(x["delta"]), reverse=True)

        return {
            "dimension_key": dimension_key,
            "metric_key": metric_key,
            "total_before": round(total_before, 4),
            "total_after": round(total_after, 4),
            "total_delta": round(total_delta, 4),
            "total_growth_rate": round(total_delta / total_before, 4) if abs(total_before) > 1e-12 else None,
            "breakdown": breakdown,
        }
