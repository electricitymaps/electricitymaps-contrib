# Can hourly plant data split Brazil’s thermal generation by fuel?

An independent check for [Electricity Maps issue 9045](https://github.com/electricitymaps/electricitymaps-contrib/issues/9045). It covers 1 January 2022 through **29 December 2026**, the last full day in this snapshot. The December 2026 file is partial. The results concern two historical ONS series. This study leaves the live parser and the official regional labels unchanged.

**The fuel labels are useful, but a fixed split can produce a negative remainder.** In 5,946 of 175,104 subsystem-hours, the four candidate fuel categories plus nuclear exceed the regional thermal balance by more than 1 MW. In 5,919 of those hours every reported thermal and nuclear row has a value. Dropping biomass still leaves 2,839 such hours. In contrast, the last 29 days of available data have no overage above 1 MW. A test using December alone would miss this failure.

## What matches

The calculation pairs native ONS `din_instante` and trimmed `id_subsistema` fields. It makes no time zone assumption. The four regions contain 43,776 hourly labels each. The consolidated `SIN` row is excluded. The 60 monthly plant files contain 29,171,219 rows. All four regional hours matched in the balance data at every timestamp.

| Zone             | Plant thermal vs balance | Thermal + nuclear vs balance | Four fuels / observed thermal | Hours with an overage > 1 MW |
| ---------------- | -----------------------: | ---------------------------: | ----------------------------: | ---------------------------: |
| BR-CS (SE)       |                  29.225% |                       0.385% |                        57.22% |                            0 |
| BR-N (N)         |                   6.643% |                       6.643% |                        89.50% |                        5,919 |
| BR-NE (NE)       |                   0.054% |                       0.054% |                        62.35% |                            0 |
| BR-S (S)         |                   1.543% |                       1.543% |                        86.31% |                           27 |
| All four regions |                  19.570% |                       1.714% |                        69.68% |                        5,946 |

The two discrepancy columns use weighted absolute percentage error (WAPE). Divide the sum of absolute hourly differences by the sum of `val_gertermica` and multiply by 100. The pooled row takes absolute values before adding regions and hours, so opposite discrepancies cannot cancel. Hourly means in MW contribute one MWh per MW over each hour.

- [Monthly comparisons](data/months.csv) and [time windows](data/windows.csv) include both unsigned WAPE and signed bias. The sign is plant sum minus balance. For BR-N on 1–20 December 2026, bias is +0.490% and WAPE is 0.575%. Both are consistent with the same data.
- [Observed fuel categories](data/by-fuel.csv) reproduce the December 1–21 mix in the original issue. Gas supplied 59.14% and coal 11.86% of reported thermal output across the regions.
- [Feasibility checks](data/residual-windows.csv) use `balance − nuclear − candidate fuels`. This is how much would remain for `unknown` under an exact-total constraint. Clamping a negative remainder to zero alone would overstate the total. The 1 MW cutoff is a diagnostic. Counts for 0.01 and 10 MW are also included.

## What changes over time

In BR-N the largest monthly WAPE was **19.239% in March 2024**. The difference between the plant subtotal and the balance matched thermal rows tagged `id_estado = RR` to within 0.01 MW in all 744 hours. By July 2025 that was true in only 288 of 744 hours. From August 2025 through the end of the sample there were **zero matches in 12,384 hours**. Subtracting those rows across that later interval would raise WAPE from 0.643% to 4.650%.

In BR-S, adding the output reported under `CJU_MSIVI2` in SE reduced the absolute residual below 0.01 MW in all 13,426 informative hours from June 2023 through December 2024. In June 2025 it did so in zero of 720 informative hours. The opposite comparison in BR-CS works less consistently. These exploratory comparisons measure agreement. They cannot establish the cause or justify a permanent change to regional boundaries.

[Monthly probes](data/boundary-months.csv) and [longer windows](data/boundary-windows.csv) show the counts. The signed residual starts at thermal + nuclear − regional balance. The BR-N and BR-CS probes subtract the indicated plant output. The BR-S probe adds it. The main comparison excludes absent records, missing measurements and output at or below 0.01 MW. It rounds absolute residuals to 9 decimal places in MW before testing the strict 0.01 MW threshold. Fields prefixed `all_` keep all hours for the CSV replay, including hours when a probe contributes nothing. The matching threshold is an analytical choice.

### Two hours worth checking at source

| Native clock label | Zone | Classified + nuclear (MW) | Balance (MW) | Excess (MW) | One contributing plant row (MW) |
| ------------------ | ---- | ------------------------: | -----------: | ----------: | ------------------------------- |
| 2024-02-08 10:00   | BR-N |                 3,360.795 |    2,792.938 |     567.857 | RRUTNP · 1,274.587              |
| 2026-11-23 12:00   | BR-S |                 2,214.402 |    1,476.681 |     737.721 | SCTRO1 · 929.7215               |

The [February 2024](data/fuel-check-2024-02.json) and [November 2026](data/fuel-check-2026-11.json) CSV files reproduce the Parquet overages. The RRUTNP reading was its only positive hour in that month. SCTRO1 was the only positive oil row in its region in that hour. Three required plant values in that BR-S hour were missing.

A [register cross-check](data/register-check.json) matched the plant CEGs. The installed-capacity register lists a single unit at 20.075 MW for the first plant, in service on the observation date. The operation-mode register lists 28.023 MW of authorized nominal capacity for the second. The registers are separate snapshots with different definitions. This comparison flags values for review. It cannot supply a conversion factor or establish the correct readings. The calculations keep the source values.

## How to interpret the data

1. Nuclear is reported as a separate plant type. Include it once when reconciling the historical thermal balance in SE. Leave it out of the denominator for shares of thermal plant output.
2. Candidate mappings use `Gás`, `Carvão`, `Biomassa`, plus `Óleo Diesel`, `Óleo Combustível` and `Multi-Combustível Diesel/Óleo` grouped as oil. Industrial waste and other multi-fuel entries remain unresolved. No estimate from a previous day is used.
3. The plant dictionary describes `Pequenas Usinas (Tipo III)` as a forecast group. Its contribution is 20.41% of the observed thermal subtotal. The separate `TIPO III` label is kept distinct. The exact forecast-group label has no overlap with the four mapped fuels in this snapshot.
4. Blank numeric text and nulls are tracked. The observed subtotal sums only available values. An empty subtotal carries missing-record counts. No value is inferred for an absent plant. Of the 486,274 blank or null values, 313,632 are thermal or nuclear. The 33 negative readings are wind or solar. [Temporal coverage](data/coverage.csv) measures the availability of grouped hours. A complete set of hours can still contain missing plant measurements.
5. A production decision needs an explicit rule for source precedence, missing values and any negative residual. The analysis cannot establish whether historical refetches happen, whether current signals share these boundaries, or how to interpret local timestamps in the live endpoint.

## Reproduce

From this directory, a standard Python 3.11+ interpreter is enough to verify the committed summaries and eight independent CSV receipts. The verifier reads local files only.

```sh
python3 -B verify.py
```

For a full rebuild, use a fresh output path. The scripts were tested with Python 3.12.14 and Polars 2.1.0 on Linux. They need no API key. The primary Parquet inputs total about 277 MB. Downloading all eight CSV months requires additional bandwidth.

```sh
python3 -m venv .venv
. .venv/bin/activate
python -m pip install -r requirements.txt
python -B -m unittest -q test_inputs
python -B rebuild.py work --also-csv
python -B replay.py work/tables
```

Omit `--also-csv` to reuse the archived CSV receipts. The primary inputs still come from the public URLs. Supply `--cache DIR` for a source directory containing files by original name. Two register metadata requests can be served from `capacidade-geracao.json` and `modalidade-usina.json` in the cache. `replay.py` verifies local hourly tables without downloading anything. The portable review archive includes the hourly files under `data/`. They are omitted from the small Git distribution.

ONS can revise or extend historical files. [Input receipts](data/inputs.json) and the register and CSV receipts record URLs, byte counts and SHA-256 hashes. The rebuild stops on a mismatch. To study a new vintage, use a separate directory, collect new inputs with `collect.py`, run `aggregate.py` and regenerate all summaries against those inputs. The offline checks on this snapshot cannot certify a newer vintage.

## Sources and reuse

Data published by **Operador Nacional do Sistema Elétrico (ONS)**, retrieved 31 December 2026 UTC. The [catalog](catalog.json) and register receipts record the author, dates and Creative Commons Attribution designation supplied by ONS. The derived tables group, sum, join and compare values as explained above. This is an independent analysis.

| ONS dataset                                                                                       | Documentation                                                                                                                                                      |
| ------------------------------------------------------------------------------------------------- | ------------------------------------------------------------------------------------------------------------------------------------------------------------------ |
| [Geração por Usina em Base Horária](https://dados.ons.org.br/dataset/geracao-usina-2)             | [Plant dictionary, pp. 1–2](https://ons-aws-prod-opendata.s3.amazonaws.com/dataset/geracao_usina_2_ho/DicionarioDados_GeracaoPorUsina.pdf)                         |
| [Balanço de Energia nos Subsistemas](https://dados.ons.org.br/dataset/balanco-energia-subsistema) | [Regional balance dictionary](https://ons-aws-prod-opendata.s3.amazonaws.com/dataset/balanco_energia_subsistema_ho/DicionarioDados_Balanco_Energia_Subsistema.pdf) |
| [Capacidade Instalada de Geração](https://dados.ons.org.br/dataset/capacidade-geracao)            | [Installed capacity, p. 3](https://ons-aws-prod-opendata.s3.amazonaws.com/dataset/capacidade-geracao/DicionarioDados_Capacidade_Instalada_Geracao.pdf)             |
| [Modalidade de Operação de Usinas](https://dados.ons.org.br/dataset/modalidade-usina)             | [Nominal authorization, p. 1](https://ons-aws-prod-opendata.s3.amazonaws.com/dataset/modalidade_usina/DicionarioDados_Modalidade_Operacao_Usina.pdf)               |

The analysis code uses the [GNU AGPL v3 or later](LICENSE.md). The ONS data and dictionaries retain their source terms. OpenAI Codex prepared this study, wrote the code and ran the checks.
