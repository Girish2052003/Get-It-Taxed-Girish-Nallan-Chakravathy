"""Generate schedules and outcomes without using product date math, models or scores."""
from __future__ import annotations

import calendar
from datetime import date, datetime, timedelta, timezone
from fractions import Fraction
from math import ceil
from pathlib import Path
import random
import tempfile
import unittest

from openpyxl import load_workbook

from getittaxed.forecast import forecast
from getittaxed.forecast_evidence import receipt


def dates(start, delta, n=120):
    return [(start + i * delta).isoformat() for i in range(n)]


def months(stride, n=120, *, year=1960, month=1, day=1):
    output = []
    for i in range(n):
        years, m = divmod(month - 1 + stride * i, 12)
        last = calendar.monthrange(year + years, m + 1)[1]
        output.append(date(year + years, m + 1, min(day, last)).isoformat())
    return output


def grids():
    base = date(2024, 1, 1)
    wall = datetime(2024, 1, 1, tzinfo=timezone(timedelta(hours=5, minutes=45)))
    for label, step in (("minutely", 1), ("hourly", 60)):
        yield label, {}, dates(wall, timedelta(minutes=step))
    for label, step in (("daily", 1), ("weekly", 7), ("fortnightly", 14)):
        yield label, {}, dates(base, timedelta(days=step))
    for label, stride in (("monthly", 1), ("quarterly", 3), ("half_yearly", 6), ("yearly", 12)):
        yield label, {}, months(stride)
    yield "financial_year", {"fiscal_month": 7}, months(12, month=7)
    yield "rolling", {"rolling_days": 5}, dates(base, timedelta(days=1))
    yield "custom", {"interval_size": 37, "interval_unit": "minute"}, dates(wall, timedelta(minutes=37))
    edges = [base]
    for i in range(120):
        edges.append(edges[-1] + timedelta(days=(4, 9, 3, 5)[i % 4]))
    boundaries = [d.isoformat() for d in edges]
    yield "custom", {"custom_boundaries": boundaries}, boundaries[:-1]


def points(keys, values):
    return [{"date": d, "value": str(v)} for d, v in zip(keys, values, strict=True)]


class CadenceProof(unittest.TestCase):
    def checked(self, **params):
        answer = forecast(params)
        self.assertEqual(answer["status"], "ok", answer["summary"])
        self.assertEqual(answer["receipt_sha256"], receipt(answer))
        return answer

    def test_external_holdouts_and_exact_calibration_at_every_frequency(self):
        # A fixed baseline makes each fold independently computable. Twenty
        # calibration targets and eight test targets never overlap. The next
        # eight observations are withheld even from the first service request.
        for index, (frequency, options, keys) in enumerate(grids()):
            rng = random.Random(7461 + index)
            values = [20 + i // 8 + rng.randrange(-18, 19) + (9 if i % 5 == 0 else 0)
                      for i in range(len(keys))]
            observed = ([sum(values[i-4:i+1]) for i in range(4, len(values))]
                        if frequency == "rolling" else values)
            params = dict(frequency=frequency, model="naive", metric="Service units",
                          horizon=8, confidence="0.8", selection_windows=5, calibration_windows=20,
                          backtest_windows=8, disabled_algorithms=["page_hinkley"], **options)
            data = points(keys, values)
            for cutoff in (64, 72, 80):
                with self.subTest(frequency=frequency, grid=index, cutoff=cutoff):
                    history = observed[:cutoff - (4 if frequency == "rolling" else 0)]
                    issued = self.checked(series=data[:cutoff], **params)
                    self.assertEqual(issued["observed"][-1]["date"], keys[cutoff - 1])
                    self.assertEqual(len(issued["backtest"]["by_lead"]), 8)
                    # Compare later observations only after locking the original receipt.
                    locked = issued["receipt_sha256"]
                    later = self.checked(series=data[:cutoff + 8], previous_forecast=issued, **params)
                    actuals = later["outcome"]
                    self.assertEqual(locked, actuals["previous_sha256"])
                    self.assertEqual(receipt(issued), locked)
                    self.assertEqual((actuals["windows"], actuals["pending"]), (8, 0))
                    hit_count, external_loss = 0, 0
                    for lead in range(1, 9):
                        score = issued["backtest"]["by_lead"][lead - 1]
                        errors = [abs(history[t] - history[t - lead]) for t in range(-28 + lead - 1, -8)]
                        rank = ceil(Fraction(4, 5) * (len(errors) + 1))
                        radius = sorted(errors)[rank - 1]
                        residuals = [history[t] - history[t - lead] for t in range(-8 + lead - 1, 0)]
                        count = len(residuals)
                        hits = sum(abs(error) <= radius for error in residuals)
                        self.assertEqual((score["lead"], score["calibration_count"], score["windows"]),
                                         (lead, len(errors), count))
                        self.assertEqual(Fraction(score["mae"]), round(Fraction(sum(map(abs, residuals)), count), 8))
                        self.assertEqual(Fraction(score["holdout_coverage"]), round(Fraction(hits, count), 8))
                        self.assertTrue(score["empirical_radius"])
                        point = issued["predictions"][lead - 1]
                        self.assertEqual(point["date"], keys[cutoff + lead - 1])
                        self.assertEqual(tuple(int(point[k]) for k in ("lower", "value", "upper")),
                                         (history[-1] - radius, history[-1], history[-1] + radius))
                        actual = observed[len(history) + lead - 1]
                        error = actual - history[-1]
                        check = actuals["by_lead"][lead - 1]
                        self.assertEqual((check["date"], check["lead"], int(check["actual"]), int(check["error"])),
                                         (keys[cutoff + lead - 1], lead, actual, error))
                        self.assertEqual(check["covered"], abs(error) <= radius)
                        hit_count += abs(error) <= radius
                        external_loss += abs(error)
                    self.assertEqual(Fraction(actuals["coverage"]), Fraction(hit_count, 8))
                    self.assertEqual(Fraction(actuals["mae"]), Fraction(external_loss, 8))
                    self.assertEqual(actuals["mae"], actuals["baseline"]["mae"])

    def test_nonstandard_week_closures_and_cycle_overrides(self):
        rng = random.Random(989)
        # Monday and Friday can both be nonworking. The independent
        # enumerator knows no holiday rules beyond the declared closures.
        for week in ([1, 2, 3, 4], [2, 3, 4, 6, 7], [4, 5, 6], [7]):
            first = date(2098, 12, 31)
            closing = {first + timedelta(days=rng.randrange(1, 1100)) for _ in range(125)}
            days = [first + timedelta(days=i) for i in range(1200)]
            open_days = [d.isoformat() for d in days if d.isoweekday() in week and d not in closing]
            for cycle in (3, 5, 11):
                values = [int(i % cycle) ** 2 for i in range(85)]
                options = dict(working_days=week, holidays=sorted(d.isoformat() for d in closing),
                               model="seasonal", season_length=cycle, horizon=40, learning_enabled=False)
                with self.subTest(week=week, cycle=cycle):
                    ans = self.checked(series=points(open_days[:85], values), frequency="daily", **options)
                    self.assertEqual(ans["backtest"]["mae"], "0")
                    self.assertEqual(ans["predictions"], [
                        dict(date=open_days[i], value=str((i % cycle)**2),
                             lower=str((i % cycle)**2), upper=str((i % cycle)**2))
                        for i in range(85, 125)])

    def test_auto_clamped_month_days_and_missing_custom_slots(self):
        for day in (29, 30, 31):
            for year in (1999, 2099):
                for stride in (1, 2, 7):
                    keys = months(stride, 69, year=year, month=2, day=day)
                    args = dict(series=points(keys[:60], range(60)), model="naive", horizon=9)
                    result = self.checked(**args)
                    self.assertEqual(result["frequency"], "monthly" if stride == 1 else "custom")
                    self.assertEqual([r["date"] for r in result["predictions"]], keys[60:])
        keys = dates(date(2024, 1, 1), timedelta(days=5))
        with tempfile.TemporaryDirectory() as raw:
            source = Path(raw) / "dispatch.csv"
            source.write_text("Date,Units\n" + "".join(f"{d},{i}\n" for i, d in enumerate(keys) if i != 75))
            from getittaxed.analytics import analyze
            profile = analyze({"source": str(source), "frequency": "auto"})["temporal_profile"]
            self.assertEqual(profile["recommended_frequency"], "custom")
            self.assertEqual(profile["recommendation"]["interval_size"], 5)
            self.assertEqual(profile["missing_source_periods"], 1)
            blocked = forecast({"source": str(source), "metric": "Units"})
            self.assertEqual(blocked["status"], "insufficient_evidence")
            self.assertEqual(blocked["predictions"], [])

    def test_auto_discovery_on_regular_grids_without_calendar_hints(self):
        for label, config, keys in grids():
            opts = {"fiscal_month": config["fiscal_month"]} if label == "financial_year" else {}
            with self.subTest(frequency=label):
                result = forecast(dict(series=points(keys[:64], range(64)), model="naive", horizon=6, **opts))
                if "custom_boundaries" in config:
                    self.assertEqual(result["status"], "insufficient_evidence")
                    self.assertEqual(result["predictions"], [])
                    continue
                self.assertEqual(result["status"], "ok", result["summary"])
                # Rolling durations describe a calculation. The timestamp
                # cadence of the supplied daily observations remains daily.
                self.assertEqual(result["frequency"], "daily" if label == "rolling" else label)
                self.assertEqual([p["date"] for p in result["predictions"]], keys[64:70])

    def test_whole_period_precision_and_overlap_refusals(self):
        compact = [d[:7] for d in months(1, 36)]
        simple = points(compact, range(36))
        result = self.checked(series=simple, horizon=1, model="naive")
        self.assertEqual(result["frequency"], "monthly")
        for freq in ("daily", "minutely", "weekly", "rolling"):
            answer = forecast(dict(series=simple, frequency=freq, horizon=2))
            self.assertNotEqual(answer["status"], "ok")
            self.assertFalse(answer["predictions"])
        with tempfile.TemporaryDirectory() as raw:
            source = Path(raw) / "detail.csv"
            source.write_text("Date,Units\n" + "".join(f"{d},1\n" for d in compact)
                              + compact[8] + "-09,3\n")
            for extra in ({}, {"frequencies": ["monthly", "quarterly"]}):
                answer = forecast(dict(source=str(source), metric="Units", frequency="monthly",
                                       export_path=str(source.with_suffix(".xlsx")), **extra))
                self.assertEqual(answer["status"], "insufficient_evidence", answer["summary"])
                self.assertIn("overlap", answer["summary"])
                self.assertFalse(answer["predictions"])
                self.assertFalse(source.with_suffix(".xlsx").exists())

    def test_prior_calendar_and_intervals_are_checked_even_when_pending(self):
        keys = dates(date(2024, 1, 1), timedelta(days=1), 35)
        params = dict(series=points(keys, range(len(keys))), frequency="daily", model="naive", horizon=5)
        old = self.checked(**params)
        self.assertEqual(self.checked(previous_forecast=old, **params)["outcome"]["pending"], 5)
        for field, value in (("date", keys[-1]), ("lower", "99"), ("upper", "0"), ("upper", "1e90")):
            bad = {**old, "predictions": [*old["predictions"][:-1], {**old["predictions"][-1], field: value}]}
            bad["receipt_sha256"] = receipt(bad)
            result = forecast({**params, "previous_forecast": bad})
            self.assertEqual(result["status"], "invalid")
            self.assertFalse(result["predictions"])

    def test_published_intervals_can_exceed_input_magnitude(self):
        labels = months(1, 53)
        history = points(labels, [10**48 - 1 if i % 2 else 1 for i in range(len(labels))])
        first = self.checked(series=history[:-1], model="naive", horizon=3)
        self.assertEqual(len(first["predictions"][0]["upper"]), 49)
        result = self.checked(series=history, model="naive", horizon=3, previous_forecast=first)
        self.assertEqual(result["outcome"]["covered"], 1)
        self.assertEqual(result["outcome"]["pending"], 2)

    def test_later_observations_are_read_back_and_prior_windows_remain_frozen(self):
        keys = dates(date(2023, 1, 2), timedelta(days=1), 365)
        series = points(keys, [i % 31 for i in range(len(keys))])
        request = dict(model="naive", frequency="daily", frequencies=["daily", "weekly"], horizon=3)
        prior = self.checked(series=series[:323], **request)
        with tempfile.TemporaryDirectory() as raw:
            output = Path(raw) / "measurements.xlsx"
            result = self.checked(series=series, previous_forecast=prior, export_path=str(output), **request)
            rows = {r["frequency"]: r["outcome"] for r in result["multiresolution"]["results"]}
            self.assertEqual([r["lead"] for r in rows["weekly"]["by_lead"]], [2, 3, 4])
            self.assertEqual([r["lead"] for r in rows["daily"]["by_lead"]], [1, 2, 3])
            book = load_workbook(output, read_only=True)
            try:
                reloaded = list(book["Later observations"].values)
                self.assertEqual(len(reloaded), 7)
                for data in reloaded[1:]:
                    expected = next(r for r in rows[data[0]]["by_lead"] if r["date"] == data[2])
                    self.assertEqual(data[1:], tuple(str(expected[k]) for k in reloaded[0][1:]))
            finally:
                book.close()
