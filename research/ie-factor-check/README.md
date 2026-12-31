# Ireland's 2022 direct emission factors

The increase reported in [#9054](https://github.com/electricitymaps/electricitymaps-contrib/issues/9054) also appears in the [impact tables from #8820](https://gist.github.com/PaulRoms/050244bcd9f230c7fc13b03f7f676ea9). This check requires no choice of external generation series.

| Irish production | Output (GWh) | Old direct (g/kWh) | New direct (g/kWh) | Old (Mt) | New (Mt) |
| ---------------- | -----------: | -----------------: | -----------------: | -------: | -------: |
| 2021             |    29,977.43 |             297.27 |             329.12 |    8.911 |    9.866 |
| 2022             |    31,824.31 |             327.47 |             509.03 |   10.422 |   16.200 |

One GWh times one g/kWh equals one tonne. The 2022 direct change is **181.56 g/kWh**, or **5.778 Mt** at the published output. The often quoted 184.54 g/kWh is the lifecycle change. The published lifecycle contributions are 127.47 for gas, 54.10 for coal and 2.97 for oil.

A useful next check would be to compare each year's matched plant IDs, verified tonnes, heat allocation and monthly MWh by fuel, starting with gas. The public weights describe the zone impact calculation. They do not identify which plant-months entered each factor.

## Reproduce the impact check

Run `python impact.py` in this directory with Python 3.11 or later. It uses the standard library and fetches the two pinned CSVs. The totals table covers only changes greater than 5%, so its Irish rows end in 2022. Dividing each lifecycle contribution by the change in its fuel factor estimates its generation share. The printed ranges allow for rounding each published input to the nearest 0.01.

## Independent check on three fossil fuels

[annual.csv](annual.csv) uses [observations.csv](observations.csv) and the [direct factors in IE.yaml](https://github.com/electricitymaps/electricitymaps-contrib/blob/bb16db2fe182439c50ec1ba90201a904831c2899/config/zones/IE.yaml). These figures apply to gas, bituminous coal and two oil products only. Each row uses the same year's output and fuel inputs.

| Year | Direct factors × gross output (Mt) | Fuel input × combustion factor (Mt CO2) | Public power and heat (Mt CO2e) |
| ---- | ---------------------------------: | --------------------------------------: | ------------------------------: |
| 2021 |                              9.411 |                                   8.740 |                           9.710 |
| 2022 |                             14.828 |                                   8.610 |                           9.528 |
| 2023 |                              8.254 |                                   6.587 |                           7.439 |
| 2024 |                              6.497 |                                   6.282 |                           6.847 |

- Eurostat `GEP_MAPE` and `TI_EHG_MAPE_E` cover main-activity electricity-only plants. Use GWh for gross generation and multiply fuel inputs in ktoe by 11.63 GWh/ktoe. The four products are `G3000`, `C0129`, `O4671XR5220B` and `O4680`. Apply separate SEAI combustion factors to the oil inputs. Substituting SEAI's public thermal plant inputs gives 8.614 Mt CO2 in 2022.
- At fixed 2022 gross output, the 2021 factors give 9.264 Mt. Gas accounts for 3.918 Mt of the 5.564 Mt difference. The 2023 gas factor also warrants a check. Its implied efficiency is 42.0%, compared with 53.4% from that year's gross output and input.
- Eurostat inventory categories `CRF1A1A` and `CRF1A1` cover public electricity and heat and energy-industry fuel combustion respectively. Their scope differs from generation-only estimates. The workbook factors are for CO2. Inventory columns distinguish CO2 from CO2 equivalents. The 2025 inventory is unavailable in this release.
- For the [CSO metered series](https://www.cso.ie/en/releasesandpublications/ep/p-meg/meteredelectricitygenerationdecember2023/backgroundnotes/), sum half-hour MWh once. Check each day against its total. Two slots are empty on 26 March 2023. Including distillate under oil gives 15.227 Mt in 2022. Excluding it gives 15.131 Mt. Plants grouped by main fuel can burn other fuels.
- The two ETS releases agree on Moneypoint, Irish installation 54, for 2017–2024. The 2022 station-wide total of 2,652,354 tonnes divided by 1,622.65 g/kWh gives a scale of 1,634.6 GWh. This ratio can exceed national coal generation in other years. Do not use it to infer coverage or missing months.

## Rebuild and test

`python analysis.py` checks the archived annual table offline. `python -m unittest test_analysis test_impact` uses only the standard library. For the full rebuild, use the repository's parser dependencies including openpyxl and ruamel.yaml.

```sh
python -m unittest
work=$(mktemp -d)
python collect.py "$work/sources" --download --output "$work/observations.csv"
cmp observations.csv "$work/observations.csv"
python analysis.py --observations "$work/observations.csv"
```

[sources.json](sources.json) records the URLs and checksums. If a publisher revises a file, the collector stops before caching it. Omit `--download` to use local copies. Blank fields mark years outside a series or comparison window. These checks leave the production configuration unchanged.

OpenAI Codex prepared the analysis, text and tests.
