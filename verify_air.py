"""Independently check reported within-day estimates using an authorized zone-day panel."""
import argparse
import csv
import math
from collections import defaultdict
from pathlib import Path

def refit(rows):
    """Partial out the zone/month/weekday effects before estimating the calendar slope."""
    import numpy as np

    # All pollutants share the same design matrix. Columns after the intercept
    # are reference-coded indicators for each fixed effect.
    nuisance = [np.ones(len(rows))]
    for field in ("estacion", "mes", "dow"):
        categories = np.array([row[field] for row in rows])
        for level in np.unique(categories)[1:]:
            nuisance.append((categories == level).astype(float))
    design = np.column_stack(nuisance)
    term = np.array([float(row["clase"]) for row in rows])
    adjusted_term = term - design @ np.linalg.lstsq(design, term, rcond=None)[0]
    denominator = adjusted_term @ adjusted_term
    weeks = [row["wk"] for row in rows]
    group_count = len(set(weeks))
    n = len(rows)
    k = np.linalg.matrix_rank(np.column_stack((design, term)))
    correction = group_count / (group_count - 1) * (n - 1) / (n - k)
    estimates = {}
    for pollutant in ("CO", "NO2", "O3", "PM10", "PM2.5"):
        response = np.array([float(row["gap_" + pollutant]) for row in rows])
        adjusted = response - design @ np.linalg.lstsq(design, response, rcond=None)[0]
        beta = (adjusted_term @ adjusted) / denominator
        residual = adjusted - beta * adjusted_term
        scores = defaultdict(float)
        for week, score in zip(weeks, adjusted_term * residual):
            scores[week] += score
        se = math.sqrt(correction * sum(value**2 for value in scores.values())) / denominator
        estimates[pollutant] = [100 * math.expm1(coef) for coef in (beta, beta - 1.96 * se, beta + 1.96 * se)]
    return estimates, group_count


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("panel", type=Path, nargs="?", help="gaps_franjas_hibrido.csv from original notebook 01")
    args = parser.parse_args()
    source = Path(__file__).with_name("public_station_estimates.csv")
    with source.open(encoding="utf-8", newline="") as file:
        stations = list(csv.DictReader(file))
    if len({row["station"] for row in stations}) != len(stations):
        raise ValueError("The station table must have one row per monitor.")
    positive = sum(float(row["estimate_pct"]) > 0 for row in stations)
    above_zero = sum(float(row["ci_low_pct"]) > 0 for row in stations)
    print(f"Station-level CO point estimates above zero: {positive}/{len(stations)}")
    print(f"Station-level 95% intervals above zero: {above_zero}/{len(stations)}")
    if (len(stations), positive, above_zero) != (15, 15, 4):
        raise ValueError("The public station table differs from the pinned results.")
    if args.panel is None:
        return
    with args.panel.open(encoding="utf-8-sig", newline="") as file:
        rows = list(csv.DictReader(file))
    estimates, weeks = refit(rows)
    print(f"{len(rows):,} zone-days, {weeks} weekly clusters")
    expected_path = Path(__file__).with_name("public_estimates.csv")
    with expected_path.open(encoding="utf-8", newline="") as file:
        for row in csv.DictReader(file):
            key = row["pollutant"]
            result = estimates[key]
            expected = [float(row[name]) for name in ("estimate_pct", "ci_low_pct", "ci_high_pct")]
            if any(abs(actual - reference) > 0.005001 for actual, reference in zip(result, expected)):
                raise ValueError(f"{key} differs from the public estimate or confidence interval: {result}")
            print(f"{key:6} {result[0]:+.2f}%  95% CI [{result[1]:+.2f}%, {result[2]:+.2f}%]")
    print("All five estimates and confidence intervals agree at published precision.")


if __name__ == "__main__":
    main()
