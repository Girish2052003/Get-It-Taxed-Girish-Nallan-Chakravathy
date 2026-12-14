# Forecast calendars and later observations

The [forecast amendments](v07-amendments.md) require independent measurements at each frequency. The tests below use generated observations. They measure arithmetic, chronology and the behavior of the engine on known inputs. Accuracy on a new business series still needs a separate evaluation.

## Reproduce the checks

From the repository root with the engine environment active, run the following command.

```sh
PYTHONPATH=engine python -B -m unittest -v \
  engine.tests.test_forecast_cadence_proof \
  engine.tests.test_forecast_calendar_cover \
  engine.tests.test_forecast_period_precision \
  engine.tests.test_multiresolution
```

These tests generate dates with the standard library and compare independently computed totals and scores with the engine responses. The multiple resolution tests also exercise the workspace protocol, including three modes with a local test provider.

## Frequency, horizon and source precision

**FREQ-01, FREQ-02 and FREQ-03.** The cadence tests cover minutes, hours, days, weeks, fortnights, months, quarters, half years, calendar years, July financial years, five-day trailing totals, a 37-minute step and an irregular sequence of explicit boundaries. The subday schedules use a fixed offset of UTC+05:45. A custom grid needs its final exclusive boundary. Dates must fit the supported Gregorian calendar and calculations must fit the available memory and training time.

A repeated day such as the 30th may move to the last available February day. The detector checks the entire observed sequence, even if it starts in February. Tests cross 2000 and 2100. A recurring custom day interval with a missing slot can be recognized when at least two direct steps cover at least half the gaps. A skipped slot remains missing. Sparse observations can have more than one interpretation. Confirm uncertain sampling, fiscal and holiday conventions with the data owner.

**FREQ-06.** Independent day enumeration checks four workweeks including a Sunday-only calendar, 125 seeded closure draws per calendar and cycles of 3, 5 and 11 open periods. Closures are explicit inputs. The tests do not establish national holiday law, daylight saving transitions or future changes to a workweek.

**FREQ-10.** Compact year and month labels represent entire periods. Splitting a supplied monthly total into daily values is refused. A source containing a whole month and finer observations inside that month could double count activity. Forecasting stops until the data are separated or reconciled. The same guard applies before a multiple resolution request. A date printed on a row cannot reveal every possible subtotal or reporting convention.

A series containing January, April, July and October totals still has eight missing months each year. Supply each month before combining them into quarters. When a file switches from annual to monthly amounts, check that each later year contains twelve months. When it switches to individual transactions, the forecast requires observations on each open day of those finer months. The working week and holidays come from the selected calendar. These checks identify missing dates. They cannot establish that every transaction was recorded.

**FREQ-07.** In a forecast by group, a missing monthly total for one group can be hidden when another group has records for that month. The forecast checks each group's component periods before using its combined amounts. A gap withholds the affected group's estimate and the sum of group estimates. Review the direct estimate separately. It describes only the recorded population.

## Complete calendar reconciliation

**FREQ-04 and FREQ-05.** Each resolution keeps its own fitted predictions, backtests and intervals. Pairwise comparisons show the sum of complete child periods against a direct estimate. The separate nested view first uses a complete single calendar. If none covers the parent, a backward search looks for adjacent whole periods drawn from several finer calendars. It can discard an overlapping day to use a full week beginning that day. It checks every boundary and verifies the sum again using exact rational arithmetic.

For a directly supplied series of hourly amounts starting at 00:30, the final hour crosses midnight. Those amounts can fill custom days beginning at 00:30. Civil days remain unavailable because splitting an hour would require knowing the amount in each half.

For 2028, two initial days and 52 full weeks cover the year. One initial day leaves a gap. A rolling sum reuses dates, so it cannot close that gap. The tests also cover 2017, 2023 and a month starting on Friday. The mixed result records the first and last child label, period count and subtotal of each segment in JSON and the **Mixed calendar coverage** sheet.

Only compatible additive totals can be combined this way. Incomplete parents retain a direct estimate. Crossing intervals are never split. Alternative partitions can disagree. The engine reports one ordered nested view and preserves direct estimates separately. Point reconciliation does not supply a joint error distribution or calibrated bounds for the mixed sum.

## Evaluate a forecast against later observations

**FREQ-09.** With learning enabled, pass the original successful result as `previous_forecast` with the same scope and a strictly extended observed series. Workspace tracking also requires the tracking preference. A changed historical prefix or receipt is rejected. A receipt detects changes relative to a retained digest. It does not authenticate the issuer.

The new `outcome` records the fixed training cutoff, forecast receipt, pending count and each available target. Each row retains the original interval, estimate, new observation, signed error, last-observation baseline and whether the displayed bounds cover the actual. A second check joins by date and recomputes errors, coverage and mean interval width with fractions. The **Prior forecast evaluation** and **Later observations** workbook sheets preserve available results across fitted resolutions. A pending prediction contributes no error or coverage observation.

For each of 13 schedules, the independent test issues a naive forecast after 64, 72 and 80 source observations. At each origin it withholds the next eight targets before running the first fit. It computes the empirical interval rank at 80 percent requested confidence, checks each lead's calibration and test counts and checks all 312 later outcomes. The generator recomputes rolling sums separately. Overlapping trailing totals share source observations. The tests also check that the first weekly lead is two when a partial week was withheld.

These are disjoint future target blocks with expanding historical prefixes. The deterministic baseline makes every expected error independently computable. Neither the requested confidence nor measured coverage on generated observations guarantees future coverage. Long leads without enough calibration use explicitly marked approximations. A separate study is needed for other models, real populations and structural changes.

**FREQ-07 and FREQ-08.** The published checks do not establish support for all non-additive measures, sparse dimension hierarchies, live providers or every installed operating system. See [the forecasting acceptance guide](ufe-acceptance.md) for additional model and deployment limitations.
