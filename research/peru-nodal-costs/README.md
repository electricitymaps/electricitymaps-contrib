# Peru’s 220 kV marginal costs

[Electricity Maps #8701](https://github.com/electricitymaps/electricitymaps-contrib/issues/8701) suggests using the average cost at Peru’s 220 kV buses. The answer depends on **which bus names, which publication, and which half-hour** enter the calculation. This study measures those effects and provides a small offline calculator. It makes no changes to the zone configuration.

[Download the standalone report](report.html) to inspect all 46 sampled days offline. The CSV tables are readable without JavaScript.

## Coverage

COES publishes marginal costs by bus in **PEN/MWh**. Three default bulk downloads cover 1,943 of 2,208 expected half-hours. Of those observed half-hours, 129 have only a subset of the 73 distinct 220 kV names found in each export. The matching revised workbooks have the same 86 distinct names at all 2,208 times.

| Operating dates in 2026, Lima | Expected | Bulk available | All 73 bulk names present | All 86 revised names present | Revised source           |
| ----------------------------- | -------: | -------------: | ------------------------: | ---------------------------: | ------------------------ |
| 1–30 November                 |    1,440 |          1,263 |                     1,156 |                        1,440 | Monthly final            |
| 1–15 December                 |      720 |            636 |                       614 |                          720 | First preliminary report |
| 29 December                   |       48 |             44 |                        44 |                           48 | Daily IEOD               |

These are three non-overlapping samples. The archive was checked on 31 December 2026 UTC. The results describe the retrieved files. The original availability and latency at dispatch time cannot be inferred from later downloads.

- **Clock.** [COES procedure 07](https://www.coes.org.pe/Portal/MarcoNormativo/Procedimientos/Tecnicos), sections 3.1.1 and 5, defines 30-minute CMgCP intervals and separate publications. The observed end labels run from 00:30 to 23:30, then 23:59. We interpret that last label as the slot ending at the next midnight. The CSV timestamps give the **start** in America/Lima. The 29 December process index also agrees with the displayed local clock and minute indicator.
- **Selection.** Select names ending in the voltage token 220, including joined suffixes such as `CHIRIBAMBA220`. The separate EMD code can omit the voltage. Preserve exact labels after trimming outer whitespace. Unmatched names may include aliases. The bulk and revised rosters have 66 exact names in common overall.
- **Repeated names.** Use the published total. For the comparison, take the mean of repeated rows under each name within one interval, then the mean across distinct names. This is a sensitivity check. Repeated names can carry different costs. Weighting every row individually changes one November mean by 4.38 PEN/MWh.
- **Values.** Verify that energy plus congestion agrees with the total within 0.000002 PEN/MWh, allowing for rounding. Preserve zero and negative values. At the 8 December 12:00 end label, the bulk export for CARHUAQUERO 220 reports 112.423549 plus −113.153575, or −0.730026. The later first-half workbook gives 7.882381.

## Why the publication stage matters

The November first preliminary file covers 1–15 November. The second preliminary file covers **the entire month**. Appending them would count the first half twice. From the monthly preliminary to the final report, 1,462 of 123,840 matched values change across 17 half-hours. The largest absolute change in the 86-name mean is 353.729 PEN/MWh at 18:30 on 25 November, local start time.

The 29 December [interval picker](https://www.coes.org.pe/Portal/MercadoMayorista/CostosMarginales/Index) lists all 48 labels. Both the default and all-bus bulk exports omit **14:30, 15:30, 18:00 and 20:00** (source end labels). The detailed page for 14:30 returns costs. Treat such a gap as missing coverage in this export.

| 29 December end label | Detail, 67 names | Daily IEOD, 86 names | Default bulk, 73 names |
| --------------------- | ---------------: | -------------------: | ---------------------: |
| 00:30                 |           91.964 |               92.392 |                 91.867 |
| 14:30                 |           92.762 |               93.029 |                Missing |
| 23:59                 |           95.132 |               95.642 |                 93.759 |

Across these three checks the detail and daily tables agree on all 189 shared name–time pairs after grouping. Their equal-name means differ because the sets of names differ. The checks are illustrative and cannot establish a general alias or deduplication rule.

## Reproduce

Use Python 3.11 or 3.12. From this directory, the first two commands use only the standard library and the included tables.

```sh
python verify.py
python report.py
python -m pip install -r requirements.txt
python -m unittest -q
```

Optional fresh download from [COES](https://www.coes.org.pe/Portal/mercadomayorista/costosmarginales/revisados) (13 requests, about 33 MiB in this sample). Use an empty private cache. Existing files are reused. Run the remaining commands offline.

```sh
python sources.py raw
python build.py raw work
python verify.py --rebuild work
python reference.py raw day-ieod.zip > work/daily-example.csv
python reference.py raw day-bulk.xlsx > work/bulk-example.csv
```

The calculator fixes the roster to the 86 names in the November final file. It returns an experimental equal-weight mean only for a complete slot with each name exactly once. Missing bulk times, repeated names and different rosters have an explicit status and a blank mean. Incomplete or inconsistent revised workbooks fail validation. The 29 December daily example produces 48 means. The bulk example withholds all 48. This diagnostic roster applies only to the sample.

## Evidence and checks

- [Source manifest](data/sources.json) records the request URLs, public form fields, retrieval times from cached file timestamps and byte hashes. Separate digests cover sorted selected observations, including repeats, independent of workbook metadata. Source files can be revised, so an exact replay may change. The original workbooks and operator archives are excluded.
- [Coverage](data/coverage.csv), [calendar](data/availability.csv) and [name counts](data/rosters.csv) distinguish absent half-hours, missing names within an observed half-hour and extra rows under one name.
- [Comparisons](data/comparisons.csv) and [paired intervals](data/intervals.csv) use only times present on both sides. Differences are right minus left. Each mean change is split into moving the left mean to shared names, changing costs on those names, then moving to the right roster. Count a matched cost as changed when the absolute difference, rounded to nine decimals, exceeds 0.000001. Cost-level statistics weight each shared name–time pair equally. Mean-level statistics weight each paired interval equally.
- [Spot checks](data/spot-checks.csv) compare the three detailed tables with the daily and bulk sources. The same date can appear in different comparisons. Do not sum their denominators as unique times.

An arithmetic mean is a possible indicator, with no load weighting. The choice of a national reference and of a revision policy needs an explicit definition. The tool keeps the source stage visible and does not splice the series.

Analysis, code and tests prepared with OpenAI Codex. The code follows the [repository license](LICENSE.md). COES retains its rights in the original materials.
