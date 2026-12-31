# Distinguishing storage levels from power flows

Evidence for [electricitymaps-contrib #8712](https://github.com/electricitymaps/electricitymaps-contrib/issues/8712). This is an independent source check on a personal fork. It does not change the app, a parser or the calculation of emissions.

Three operators publish useful information about stored energy. The meaning of a value depends on the assets included, whether the figure is a measurement or a dispatch result, its unit, and the time it describes. The input files were retrieved on 31 December 2026 UTC.

| Operator                                                                              | What the source supplies                                                               | What to retain                                                                   |
| ------------------------------------------------------------------------------------- | -------------------------------------------------------------------------------------- | -------------------------------------------------------------------------------- |
| [CAISO](https://www.caiso.com/documents/daily-energy-storage-report-dec-14-2026.html) | System battery state of charge in MWh under the real-time dispatch (RTD) series        | Report date, display position, market series, resource scope and missing markers |
| [AEMO](https://www.nemweb.com.au/Reports/CURRENT/Next_Day_Dispatch/)                  | Unit energy at the start of a dispatch interval and a separate projection, both in MWh | Unit, interval, run, intervention flag and whether each field is present         |
| [ONS](https://dados.ons.org.br/dataset/ear-diario-por-subsistema)                     | Daily reservoir energy, daily maximum in MW-months and a published percentage          | Subsystem, reference date, maximum for that date and the original percentage     |

**Explore the results.** [Download the standalone HTML report](report.html) and open it locally with JavaScript enabled. It includes all six derived tables. Choose a CAISO date or model, change the AEMO sample or inspect individual ONS years. The report works offline except for links to the operators’ sites.

**A practical first step** is to show the published quantity, scope and date, with a clear label for projections. Display a percentage only where capacity and energy have compatible definitions for the same assets and date. Leave duration unspecified when deliverable energy, discharge conditions or the covered assets are unknown.

## 1. California · comparing two ways to estimate change

The [Daily Energy Storage Report](https://www.caiso.com/documents/daily-energy-storage-report-dec-15-2026.html) separates the battery and hybrid sections. The battery charts plot total state of charge in MWh and energy awards in MW. We read the RTD series on each chart and keep it distinct from the hourly and fifteen-minute series. Its status as a dispatch series matters. This analysis makes no claim that the chart is a meter reading or a real-time feed.

The [historical storage CSV](https://www.caiso.com/outlook/history/20261215/storage.csv) contains power columns for total, stand-alone and hybrid batteries. In 9,263 of 10,068 slots with all three values, the total differs from the sum of the other two by more than 1 MW. Different coverage or aggregation could matter. The sources establish neither a common fleet denominator nor an explanation for the difference.

### Calendar and gaps

The sample covers 7–9 March, 31 October–2 November and 1–29 December 2026. The 35 reports contain 10,066 numeric RTD storage entries in 10,080 display positions.

- [8 March](https://www.caiso.com/documents/daily-energy-storage-report-mar-08-2026.html) has 12 `NA` positions from 02:00 to 02:55.
- [1 November](https://www.caiso.com/documents/daily-energy-storage-report-nov-01-2026.html) has 288 display positions on a local day with 300 five-minute intervals. These labels alone cannot identify both occurrences of the repeated hour.
- [15 December](https://www.caiso.com/documents/daily-energy-storage-report-dec-15-2026.html) has no RTD storage value at 23:50 or 23:55. The comparison ends at 23:45 that day.

We use positions within the displayed day. The chart exposes a fixed plotting axis without an offset for each observation. We exclude both clock-change days from integration. No UTC timestamps are assigned. [Coverage by day](data/battery-coverage.csv).

### Anchored integration

For each of the other 33 days, start at the published 00:00 state. Integrate net power for each five-minute step, taking positive MW to mean discharge. Stop at the first gap in a required input or the reference series. Never clip the result, reset within a day or extend past the last paired reading. Each sensitivity case covers 9,469 steps.

```text
change in MWh = (efficiency × max(−MW, 0) − max(MW, 0) / efficiency) / 12
```

The two efficiency assumptions are illustrative, with the same value in each direction. A one-way value of 0.95 implies 0.9025 round-trip efficiency. For the trapezoid case we average rates after applying the efficiency to each endpoint. The exact interval convention may vary between feeds, so we compare both endpoints and the trapezoid.

| MW input held at the left endpoint | Median absolute difference at the last usable slot, lossless | With 0.95 each way |
| ---------------------------------- | -----------------------------------------------------------: | -----------------: |
| Report RTD energy award            |                                                5,191.833 MWh |        663.780 MWh |
| Historical stand-alone batteries   |                                                6,321.500 MWh |      1,255.471 MWh |
| Historical total batteries         |                                                6,875.083 MWh |      1,768.309 MWh |

Each day has equal weight. The comparison uses the daily endpoint differences rounded to 0.001 MWh. This precision keeps the calculation reproducible and does not describe source accuracy.

**End-of-day agreement can hide large deviations.** On 14 December, using stand-alone power, the left endpoint and a one-way efficiency of 0.95, the final difference was 107.901 MWh. The largest difference within the same day was 4,818.392 MWh.

These are differences between representations. Coverage, timing, aggregation, simultaneous charging and discharging within a fleet, efficiency and dispatch conventions can all matter. The sample cannot distinguish these effects or estimate a fleet's true efficiency. [All 594 daily comparisons](data/battery-comparisons.csv) · [18 sensitivity summaries](data/battery-sensitivity.csv).

## 2. Australian National Electricity Market · initial and projected levels

The [AEMO data model](https://www.nemweb.com.au/Reports/CURRENT/MMSDataModelReport/Electricity/ElectricityDataModelReport_files/Elec20_1.htm) distinguishes `INITIAL_ENERGY_STORAGE` at the start of the interval from `ENERGY_STORAGE` projected using energy and regulation FCAS dispatch. We preserve both fields. [Table and dispatch keys](https://www.nemweb.com.au/Reports/CURRENT/MMSDataModelReport/Electricity/ElectricityDataModelReport_files/Elec20.htm#135).

The three Next Day Dispatch files dated 27–29 December 2026 contain 507,360 unit rows. The selected `UNIT_SOLUTION` tables have run 1 and intervention 0 throughout. The dispatch identifiers span 001 through 288 per batch, with time labels from 04:05 through 04:00 the following day. We keep the market's ordering without converting labels into another timezone.

- 64,527 unit rows contain both energy fields. Both are blank in the other 442,833 rows. Blank and zero remain distinct.
- The number of units reporting both values varies between 64 and 75 per interval. Of 75 identifiers with a pair at least once, 60 have a pair in every interval. The fixed sample is a coverage check and should not be presented as national capacity.
- For 64,433 consecutive pairs on the same unit, the median absolute difference between the projection and the next initial value is 0.07493 MWh. Of those 64,433 pairs, 150 span the two file boundaries. The absolute difference exceeds 1 MWh in 5,656 cases across the full sample. We never link readings across missing intervals.

[Coverage and adjacent differences](data/dispatch-intervals.csv). The bottom row recomputes the continuous sample across all three batches. The daily fixed panels can have different members. The rows above it must not be added to that row. No unit type is inferred from the presence of energy fields.

## 3. Brazil · use the dated reservoir denominator

ONS publishes [daily EAR by subsystem](https://dados.ons.org.br/dataset/ear-diario-por-subsistema) under a Creative Commons attribution licence. EAR represents electricity associated with stored water, accounting for downstream generation in the cascade. The [ONS field dictionary](https://ons-aws-prod-opendata.s3.amazonaws.com/dataset/ear_subsistema_di/DicionarioDados_EarPorSubsistema.pdf) specifies MW-months and percent. We retain those units and the subsystem boundary defined by ONS.

The CSV and Parquet values agree for all 39,440 subsystem-days from 1 January 2000 through 29 December 2026. All four regions have a record each day. The percentage calculated from the same dated numerator and denominator differs from the published value by at most 0.00005 percentage points. There are 51 changes to the maximum across consecutive days within the same subsystem.

**Keep the reported values above 100%.** There are 2,390 such rows. For example, the [2011 CSV](https://ons-aws-prod-opendata.s3.amazonaws.com/dataset/ear_subsistema_di/EAR_DIARIO_SUBSISTEMA_2011.csv) shows 14,376.317 MW-months and a stated maximum of 12,779.301 for the North on 29 May. The published 112.4969% agrees with their ratio. Clipping would lose information. The data alone cannot establish why the reference maximum was exceeded.

[108 yearly records](data/hydro-annual.csv) · [Last common date](data/hydro-latest.csv). We strip padding on the subsystem identifiers and require unique keys. We do not convert MW-months using an assumed month length or treat the EAR percentage as a battery charge fraction.

## Verification

The [source inventory](data/source-files.json) records public URLs, byte lengths and SHA-256 digests. It covers 35 CAISO reports and 35 CSVs, 3 AEMO ZIPs, 27 ONS CSVs, 27 Parquet files, the ONS catalogue response and its field dictionary. Data operators can revise earlier files. A different digest should prompt a source comparison.

Use Python 3.11 or later with a local time zone database for the offline checks. The archived verification was also run on Linux with Python 3.12.14.

```sh
python -B verify.py
python -B -m unittest -q test_sources
python -B dashboard.py
```

To reproduce the tables, prepare a clean environment with PyArrow 26.0.1 and timezone data. The following commands download the public sources to an untracked directory. AEMO may move older files to its archive. If so, use the original filenames and check the digests before comparing. A changed catalogue alone can cause a source digest difference.

```sh
python -m pip install -r requirements.txt
python -B sources.py intermediate --fetch
python -B compile_data.py intermediate --compare data
```

`compile_data.py intermediate --output new-results` writes to a new directory for investigating revisions. `dashboard.py` regenerates the report from the verified CSVs with the standard library. The offline audit rechecks checksums, coverage, cross-table relationships and the sensitivity summaries. Recomputing all steps from raw inputs requires the separate source download.

Thanks to CAISO, AEMO and ONS for the public information. The [GridStatus CAISO implementation](https://github.com/gridstatus/gridstatus/blob/main/gridstatus/caiso/daily_energy_storage.py) helped locate the daily reports. The calculations here use the operators' files. The code is distributed under AGPL-3.0-or-later. Source data retain their original terms. OpenAI Codex prepared the code, tests, calculations and text.
