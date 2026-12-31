# Can Costa Rica's geothermal inventory be reproduced?

[Electricity Maps #9056](https://github.com/electricitymaps/electricitymaps-contrib/issues/9056) asks about direct geothermal emission factors. Costa Rica's 2021 inventory implies **69.21 g CO₂/kWh** of geothermal production. Four flash plants alone give **153.62 Gg** under the published method, exceeding the **110.85 Gg** national inventory entry. The underlying activity split needs checking before that ratio can support a configuration change. This directory leaves the zone and default factors unchanged.

## Two ways to check 2021

| Inventory year | Geothermal CO₂ (Gg) | Geothermal production (MWh) | Implied g CO₂ per geothermal kWh | Contribution per kWh of all domestic generation (g CO₂) |
| -------------- | ------------------: | --------------------------: | -------------------------------: | ------------------------------------------------------: |
| 2020           |              119.13 |                1,689,173.52 |                            70.53 |                                                   10.33 |
| 2021           |              110.85 |                1,601,729.16 |                            69.21 |                                                    8.84 |

1. **Start from the inventory.** The [national inventory](https://cglobal.imn.ac.cr/documentos/publicaciones/InventariosGEI/InventarioGEI-2021/offline/ingei1990-2021.pdf#page=50) lists category 1.B.3 in CO₂ equivalents in Table 3.2. Section 3.3.2.1 and Table 3.37 on PDF page 74 identify this category as fugitive geothermal CO₂ and report it to one decimal place. Use the more precise 110.85 Gg from Table 3.2. Divide by geothermal MWh and multiply by one million to obtain g/kWh. The [2021 operator report](https://apps.grupoice.com/CenceWeb/documentos/3/3008/16/Informe%20%20Anual%20CENCE%202021.pdf#page=8) and [2022 report](https://apps.grupoice.com/CenceWeb/documentos/3/3008/19/Informe%20Anual%20DOCSE%202022.pdf#page=8) agree on the 2021 geothermal and national totals.
2. **Start from the plants.** Equation 3.4 and Table 3.39 on inventory PDF page 75 specify generation by technology times an emission factor. Flash uses a global average of 122.0 tonnes CO₂/GWh. The binary entry is 4.13, based on ICE measurements at Pailas I. The text reports no CO₂ emissions at Miravalles V. The four-row subtotal below needs neither a binary factor nor a decision about the backpressure unit.

| Operator row, 2021 report p. 23 |         MWh | Used in the four-row subtotal |
| ------------------------------- | ----------: | ----------------------------- |
| Miravalles I                    | 360,031.360 | Yes                           |
| Miravalles II                   | 337,290.051 | Yes                           |
| Miravalles III                  | 157,214.323 | Yes                           |
| Las Pailas II                   | 404,642.371 | Yes                           |
| Boca de Pozo 1                  |  29,840.652 | Omitted, wellhead unit        |
| Miravalles V                    |   6,254.235 | Omitted, binary               |
| Pailas                          | 306,456.168 | Omitted, binary Pailas I      |

The four rows sum to **1,259.178105 GWh**. Multiplying by 122.0 t/GWh gives 153,619.72881 tonnes. Assigning all of the reported national CO₂ to these four rows would allow at most 88.03 t/GWh at the displayed central values. Even moving each printed generation figure down by 0.0005 MWh, the flash factor down by 0.05 t/GWh and the inventory up by 0.005 Gg leaves a gap above 42.70 Gg.

**Scope matters.** This checks arithmetic under an assumed classification. Physical emissions could differ substantially. Inventory Annex II, Tables II.1 and II.2 (PDF pp. 295 and 299), lists 5% uncertainty for activity, 100% for the factor and 100.12% combined. Those entries show 110.90 Gg for 2021, consistent with the one-decimal Table 3.37. The rounding check does not quantify measurement uncertainty or establish a lower bound on actual emissions.

## Plant mapping and controls

- The [2023 ICE report](https://worldgeothermal.org/cpdb2027/paper.php?id=37108) and [2026 ICE report](https://worldgeothermal.org/cpdb2027/paper.php?id=1002354), both in section 3.2 on page 5, describe Pailas I as binary and Pailas II as a flash plant commissioned in 2019. The 2026 report groups four Miravalles installations as flash. The [2024 technical review](https://doi.org/10.1186/s40517-024-00290-w) distinguishes three flash-condensing units and a backpressure unit there. The calculation retains only the shared flash-condensing group plus Pailas II.
- Page 14 of the review lists 1,258 GWh of flash generation in Table 4. This gives **153.476 Gg** at the same factor. Its overall generation total differs from the operator's by 2.72916 GWh. Keep the two sources separate. Use the review's generation column only.
- The operator lists seven station rows and eight units, with two units in the Pailas row. Page 29 totals 258,840 kW of generator nameplate capacity. The calculation uses generation, never capacity multiplied by hours. The seven annual rows sum to 1,601,729.160 MWh, 0.001 MWh above the displayed subtotal. The script also checks all 84 monthly cells. Dashes are stored as nulls and contribute zero only when reproducing sums.
- The [earlier inventory](https://cambioclimatico.minae.go.cr/wp-content/uploads/2022/06/InventarioGEI2017.pdf#page=332) provides historical activity by technology in Table B.1.6. Its “NO” entries contribute zero. The displayed rates reproduce the 1995, 2000, 2005, 2010 and 2015 totals in Table 3.2 and the 2017 base-year value in Annex II within the precision of the activity and emissions tables. The 2017 calculation gives 93.225472 Gg against 93.23 Gg reported.
- The repository's fallback mixes differ from the operator's generation mix. At the checked revision, applying 69.21 instead of the direct default of 0 to the 2024 fallback share of 11.898% would add **8.23 g/kWh** to that mix. This is a sensitivity calculation only. It provides no 2024 measurement and no lifecycle estimate.

## Which activity split would be worth checking?

The [2015 operator report](https://apps.grupoice.com/CenceWeb/documentos/3/3008/7/Informe%20Anual%202015.pdf#page=19) and the [2017 report](https://apps.grupoice.com/CenceWeb/documentos/3/3008/10/Informe%20Anual%202017.pdf#page=21) provide a check before Pailas II entered service. In the ICE Geo block, group Miravalles I–III with Boca de Pozo 1 and keep Pailas I separate. At the precision of inventory Table B.1.6, those groups reproduce both reported activity series.

| Year | Three Miravalles rows plus wellhead (GWh) | Inventory flash (GWh) | Pailas I (GWh) | Inventory binary (GWh) |
| ---- | ----------------------------------------: | --------------------: | -------------: | ---------------------: |
| 2015 |                                948.060548 |                 948.1 |     332.886955 |                  332.9 |
| 2017 |                                753.455578 |                 753.5 |     314.387254 |                  314.4 |

The [2019 report](https://apps.grupoice.com/CenceWeb/documentos/3/3008/12/Bolet%C3%83%C2%ADn%20Anual%202019.pdf#page=20) lists Las Pailas II separately. Hold the two older groups fixed at 122.0 and 4.13 t/GWh respectively. Leave Miravalles V at zero and use only ICE Geo rows. Change the rate on Pailas II alone. The last two columns are scenarios. They include the wellhead and Pailas I. The independent four-station subtotal excludes both.

| Year                                                                                                    | Inventory (Gg) | Four flash rows only (Gg) | Pailas II at 122.0 (Gg) | Pailas II at 4.13 (Gg) |
| ------------------------------------------------------------------------------------------------------- | -------------: | ------------------------: | ----------------------: | ---------------------: |
| 2019                                                                                                    |           ~123 |                    137.24 |                  143.05 |                 122.86 |
| [2020](https://apps.grupoice.com/CenceWeb/documentos/3/3008/13/Bolet%C3%ADn%20CENCE%202020.pdf#page=21) |         119.13 |                    161.71 |                  167.50 |                 119.11 |
| 2021                                                                                                    |         110.85 |                    153.62 |                  158.53 |                 110.83 |

The 2019 inventory entry is a visual reading of [Figure 3.23](https://cglobal.imn.ac.cr/documentos/publicaciones/InventariosGEI/InventarioGEI-2021/offline/ingei1990-2021.pdf#page=74). It is excluded from exact comparisons. The lower-rate scenario is 0.022 Gg below the 2020 value and 0.019 Gg below the 2021 value. This numerical agreement suggests checking how the two Pailas rows entered the activity data. It cannot establish the inventory's classification, and ICE describes Pailas II as flash. The binary rate here is a diagnostic assumption only.

The extraction checks each monthly row against its annual total and the ICE Geo block against its subtotals. In 2015 a separate BOT entry also contributed to national geothermal generation. The historical comparison uses only the ICE Geo block.

The next useful evidence would be the 2020 and 2021 generation splits used in Equation 3.4, including the assigned technology of Pailas II, the treatment of the wellhead unit and the generation boundary. This check cannot identify which input accounts for the gap.

## Reproduce

Use Python 3.11 or later. From this directory, the core calculation works offline with the standard library. PyYAML from the project environment enables the optional fallback check.

```sh
python audit.py
python -m unittest -v
check_dir="$(mktemp -d)"
python audit.py --repository ../.. --output "$check_dir/calculated.json"
cmp results.json "$check_dir/calculated.json"
```

To repeat the source extraction, install Poppler's `pdftotext` and run the following commands. The first downloads missing public PDFs, about 93 MiB. Use a directory outside the repository. The second reads only those files. Both verify SHA-256 checksums and compare the extracted values with [observations.json](observations.json).

```sh
cache="$(mktemp -d)"
python collect.py "$cache" --download
python collect.py "$cache"
```

[sources.json](sources.json) lists the original URLs, PDF page numbers, byte counts and checksums. [results.json](results.json) records the full calculations with decimal strings to preserve precision. The observation file contains transcribed numeric data. The 2019 chart reading is included only in this note. No source PDFs are bundled.

OpenAI Codex prepared and tested this analysis.
