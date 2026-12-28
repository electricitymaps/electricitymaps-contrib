# Emission factors sources

The emission factors used by Electricity Maps depends on the specific region.

Our default emission factors come from the [IPCC (2014) Fith Assessment Report](https://www.ipcc.ch/site/assets/uploads/2018/02/ipcc_wg3_ar5_annex-iii.pdf#page=7) report, and are fully described in our [wiki](https://github.com/electricitymaps/electricitymaps-contrib/wiki/Default-emission-factors).

For certain areas and zones (all of Europe and US, along with a few other countries), we have more specific emission factors.
The actual numbers used (as well as a link to the source) can be found in the [config/zones YAML file](https://github.com/electricitymaps/electricitymaps-contrib/tree/master/config/zones) for each specific zone.

For Europe, the methodology for calculating emission factors is detailed in our [wiki page for EU emission factors](https://github.com/electricitymaps/electricitymaps-contrib/wiki/EU-emission-factors). The same applies for [US emission factors](https://github.com/electricitymaps/electricitymaps-contrib/wiki/US-emission-factors).

For Switzerland, the lifecycle emission factors for hydro, nuclear and wind are computed from the Life Cycle Inventory database of the Swiss Federal Administration, BAFU:2026, published by the Swiss Federal Office for the Environment (FOEN/BAFU) and available on [openLCA Nexus](https://nexus.openlca.org/database/BAFU) under its [Terms of Use](https://www.bafu.admin.ch/dam/en/sd-web/-9ZObeMCZy8A/BAFU-20XY%20Terms%20of%20Use_EN%201.pdf).
Source: "Life Cycle Inventory database of the Swiss Federal Administration, BAFU:2026".

For Turkey, the geothermal emission factors come from plant measurements:

- 2015 onwards: the average of 12 geothermal power plants reported in Herrera Martinez, A., Groenenberg, H., Noothout, P., Koornneef, J., Baloğlu, T., Rencberoğlu, G., Ozbulak, O. and Akın, S. (2016), "Assessing the use of CO2 from natural sources for commercial purposes in Turkey", EBRD Report, as cited in the World Bank's [Live Wire 2021/118, "Understanding CO2 Emissions from Geothermal Power Generation in Turkey"](https://documents1.worldbank.org/curated/en/619321627632176391/pdf/Understanding-CO2-Emissions-from-Geothermal-Power-Generation-in-Turkey.pdf).
- 2019 onwards: the capacity-weighted average of 14 plants measured in August 2019 in Akın, S., Orucu, Y. and Fridriksson, T. (2020), ["Characterizing the Declining CO2 Emissions from Turkish Geothermal Power Plants"](https://pangea.stanford.edu/ERE/db/GeoConf/papers/SGW/2020/Akin.pdf), Proceedings, 45th Workshop on Geothermal Reservoir Engineering, Stanford University.

The lifecycle factors add the IPCC 2014 geothermal life-cycle median (38 gCO2eq/kWh) to these direct factors.

For New Zealand, [Table 1 of the New Zealand Geothermal Association's overview](https://www.nzgeothermal.org.nz/geothermal-in-nz/what-is-geothermal/)
reports weighted averages for 15 power stations in 2023. The direct factor is
58 gCO₂e per net kWh from CO₂ and methane released during operation. NZGA uses
a methane multiplier of 28. Its lifecycle estimate of 68 gCO₂e per net kWh
already includes the operational emissions and adds 10 gCO₂e per net kWh
for construction and decommissioning. The zone uses these factors from 2023
onwards and retains the global defaults for earlier years.
