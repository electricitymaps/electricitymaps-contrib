<!DOCTYPE html>
<!-- SPDX-License-Identifier: AGPL-3.0-or-later -->
<html lang="en">
  <head>
    <meta charset="utf-8" />
    <title>Stored energy · Three public data sources</title>
    <meta name="viewport" content="width=device-width, initial-scale=1" />
    <meta name="color-scheme" content="light" />
    <style>
      :root {
        --paper: #f5f5ed;
        --ink: #162f37;
        --blue: #184257;
        --teal: #086659;
        --ochre: #994117;
        --muted: #425d62;
        --rule: #c2d0c9;
        --white: #fffefa;
      }
      * {
        box-sizing: border-box;
        min-width: 0;
      }
      body {
        color: var(--ink);
        background: var(--paper);
        font: 1rem/1.55 system-ui, sans-serif;
        font-variant-numeric: tabular-nums;
        margin: 0;
        overflow-wrap: anywhere;
      }
      header {
        background: var(--ink);
        color: var(--white);
        padding: 2.2rem 0 2.5rem;
        border-top: 6px solid #96d2b1;
      }
      .wrap {
        width: min(1040px, 92%);
        margin: auto;
      }
      .tag,
      .kicker {
        font-weight: 750;
        font-size: 0.76rem;
        text-transform: uppercase;
        letter-spacing: 0.115em;
        color: #afe5cf;
      }
      h1,
      h2,
      h3,
      p {
        margin: 0;
      }
      h1,
      h2,
      .figure {
        font-family: Georgia, 'Times New Roman', serif;
        font-weight: 400;
        line-height: 1.06;
        letter-spacing: -0.025em;
      }
      h1 {
        font-size: clamp(2.4rem, 5vw, 4.2rem);
        margin: 0.5rem 0 0.7rem;
      }
      h2 {
        font-size: clamp(1.9rem, 3.35vw, 2.95rem);
        margin: 0.42rem 0 0.7rem;
      }
      h3 {
        font-size: 1.12rem;
        line-height: 1.4;
      }
      header p {
        max-width: 63ch;
        color: #e4eee9;
        font-size: 1.08rem;
      }
      nav {
        display: flex;
        flex-wrap: wrap;
        gap: 0.25rem 1.5rem;
        margin-top: 1.25rem;
      }
      a {
        color: var(--teal);
        text-underline-offset: 0.22em;
        text-decoration-thickness: 1px;
      }
      nav a {
        font-size: 0.93rem;
        font-weight: 640;
        color: #c9edda;
        padding: 0.38rem 0;
      }
      a:hover {
        text-decoration-thickness: 3px;
      }
      :focus-visible {
        outline: 3px solid #1474c4;
        outline-offset: 3px;
      }
      header a:focus-visible {
        outline-color: #fce68e;
      }
      section {
        padding: 2.25rem 0 2.5rem;
        scroll-margin-top: 0.6rem;
      }
      section + section,
      footer {
        border-top: 1px solid #a4b8b2;
      }
      .kicker {
        color: var(--teal);
      }
      .lead {
        max-width: 73ch;
        font-size: 1.03rem;
      }
      .controls,
      .readings {
        display: grid;
        grid-template-columns: repeat(auto-fit, minmax(min(100%, 12.25rem), 1fr));
        gap: 1rem;
      }
      .controls {
        margin: 1.45rem 0 1rem;
      }
      label {
        display: block;
        font-weight: 680;
        font-size: 0.88rem;
      }
      select {
        display: block;
        width: 100%;
        font: inherit;
        font-size: 1rem;
        font-weight: 500;
        color: var(--ink);
        padding: 0.62rem 0.5rem;
        background: var(--white);
        border: 1px solid #688180;
        border-radius: 0.35rem;
        margin-top: 0.3rem;
        min-height: 2.85rem;
        cursor: pointer;
      }
      .panel {
        background: var(--white);
        border: 1px solid var(--rule);
        border-radius: 0.65rem;
        padding: clamp(0.85rem, 2.6vw, 1.7rem);
      }
      .split {
        display: grid;
        grid-template-columns: minmax(0, 1.25fr) minmax(0, 1fr);
        gap: clamp(1rem, 4vw, 3rem);
      }
      .minor,
      .note,
      footer,
      .num,
      summary {
        color: var(--muted);
        font-size: 0.92rem;
      }
      .minor {
        margin-top: 0.3rem;
      }
      .readings {
        margin: 1.1rem 0;
      }
      .readings > div {
        border-left: 3px solid var(--teal);
        padding-left: 0.7rem;
      }
      .figure {
        display: block;
        font-size: clamp(1.82rem, 3vw, 2.42rem);
        margin: 0.3rem 0;
        font-variant-numeric: tabular-nums;
      }
      small,
      .unit {
        font: 500 0.88rem/1.35 system-ui, sans-serif;
        color: var(--muted);
        letter-spacing: normal;
      }
      .chart {
        padding-top: 0.65rem;
      }
      .item {
        margin: 0.65rem 0;
      }
      .row {
        display: flex;
        justify-content: space-between;
        align-items: baseline;
        flex-wrap: wrap;
        gap: 0.1rem 0.4rem;
        font-size: 0.94rem;
      }
      .track {
        position: relative;
        background: #e7eee9;
        height: 0.84rem;
        margin-top: 0.32rem;
        border-radius: 0.15rem;
      }
      .fill {
        position: absolute;
        height: 100%;
        background: var(--teal);
        border-radius: 0.15rem;
        left: 0;
      }
      .fill.amber {
        background: var(--ochre);
      }
      .fill.blue {
        background: var(--blue);
      }
      .emphasis {
        color: var(--ochre);
        font-weight: 680;
      }
      .selected {
        font-weight: 750;
        color: var(--teal);
      }
      .note {
        margin-top: 1rem;
        max-width: 83ch;
      }
      .notice {
        background: #f8efda;
        padding: 1rem;
        border-left: 4px solid var(--ochre);
        margin-top: 1rem;
      }
      details {
        margin-top: 1rem;
        max-width: 80ch;
      }
      summary {
        cursor: pointer;
        text-decoration: underline;
        text-underline-offset: 0.2em;
        color: var(--teal);
        font-weight: 660;
        padding: 0.4rem 0;
      }
      details p {
        margin: 0.5rem 0;
      }
      .refs {
        display: flex;
        gap: 0.25rem 1.5rem;
        flex-wrap: wrap;
        font-size: 0.9rem;
        margin-top: 1.05rem;
      }
      .refs a {
        padding: 0.22rem 0;
      }
      .slices {
        display: grid;
        grid-template-columns: repeat(27, minmax(0, 1fr));
        position: relative;
        gap: clamp(1px, 0.42vw, 0.35rem);
        height: 12.25rem;
        margin-top: 1.15rem;
        border-bottom: 1px solid var(--rule);
        background: linear-gradient(
          to top,
          transparent calc(83.3333% - 1px),
          #6c7a74 calc(83.3333% - 1px),
          #6c7a74 83.3333%,
          transparent 83.3333%
        );
      }
      .slice {
        position: relative;
      }
      .slice.active {
        background: rgba(8, 102, 89, 0.095);
        outline: 1px solid #376b5c;
      }
      .span {
        position: absolute;
        left: 16%;
        width: 68%;
        background: var(--teal);
      }
      .high {
        background: var(--ochre);
      }
      .axis {
        display: flex;
        justify-content: space-between;
        color: var(--muted);
        font-size: 0.82rem;
        margin-bottom: 0.7rem;
      }
      .scale {
        display: grid;
        grid-template-columns: 2.75rem 1fr;
        column-gap: 0.3rem;
      }
      .ticks {
        position: relative;
        font-size: 0.78rem;
        color: var(--muted);
        margin-top: 1.15rem;
      }
      .ticks span {
        position: absolute;
        right: 0;
        transform: translateY(50%);
      }
      .tabular {
        display: grid;
        grid-template-columns: repeat(auto-fit, minmax(min(100%, 12rem), 1fr));
        gap: 0.7rem;
        margin-top: 1rem;
        padding-top: 1rem;
        border-top: 1px solid var(--rule);
      }
      .tabular strong {
        font-size: 1.2rem;
        display: block;
      }
      footer {
        padding: 1.5rem 0 2.5rem;
      }
      [hidden] {
        display: none !important;
      }
      @media (max-width: 48rem) {
        .split {
          grid-template-columns: 1fr;
        }
        .controls,
        .readings {
          grid-template-columns: repeat(auto-fit, minmax(min(100%, 10.7rem), 1fr));
        }
        .figure {
          font-size: 2.04rem;
        }
      }
      @media (max-width: 29rem) {
        nav {
          gap: 0.15rem 1rem;
        }
        header {
          padding: 1.4rem 0;
        }
        section {
          padding: 1.6rem 0;
        }
        .controls {
          gap: 0.65rem;
        }
        h2 {
          font-size: 1.85rem;
        }
        .readings {
          gap: 0.7rem;
        }
        .panel {
          padding: 0.96rem;
        }
      }
      @media print {
        body,
        .panel,
        header {
          background: white;
        }
        header,
        header p,
        .tag {
          color: var(--ink);
        }
        nav {
          display: none;
        }
        .panel,
        .readings {
          break-inside: avoid;
        }
        section {
          break-before: page;
        }
        section:first-of-type {
          break-before: auto;
        }
        * {
          print-color-adjust: exact;
        }
      }
    </style>
  </head>
  <body>
    <header>
      <div class="wrap">
        <div class="tag">Energy data · 31 December 2026</div>
        <h1>How much energy is stored?</h1>
        <p>
          Compare a battery dispatch series, a unit-level projection and a reservoir
          measure. Each answers a different question about available energy.
        </p>
        <nav aria-label="Report sections">
          <a href="#california">01 &nbsp; California</a
          ><a href="#australia">02 &nbsp; Australia</a
          ><a href="#brazil">03 &nbsp; Brazil</a>
        </nav>
      </div>
    </header>
    <main class="wrap">
      <noscript
        ><p class="notice">
          Open this report with JavaScript enabled to use the interactive figures. The
          accompanying README and CSV files contain the results.
        </p></noscript
      >
      <section id="california">
        <div class="kicker">01 &nbsp; CAISO · Battery dispatch</div>
        <h2>Can power tell us the stored energy?</h2>
        <p class="lead">
          Start at the reported midnight state of charge. Integrate five-minute power
          values and compare the result with the real-time dispatch (RTD) series. With the
          starting settings for 14 December, the final gap is about 108 MWh. Earlier in
          the day it reaches 4,818 MWh.
        </p>
        <div class="controls">
          <label>Report day · 2026<select id="day"></select></label>
          <label
            >Power input<select id="power">
              <option value="standalone">Stand-alone</option>
              <option value="award">RTD award</option>
              <option value="total">Battery total</option>
            </select></label
          >
          <label
            >Interval method<select id="method">
              <option value="left">Left endpoint</option>
              <option value="right">Right endpoint</option>
              <option value="trapezoid">Trapezoid</option>
            </select></label
          >
          <label
            >Efficiency each way<select id="eta">
              <option value="0.95">95%</option>
              <option value="1">100%</option>
            </select></label
          >
        </div>
        <div class="panel" aria-live="polite" aria-atomic="true">
          <h3 id="ca-heading"></h3>
          <p id="coverage" class="minor"></p>
          <p id="clock" class="notice" hidden></p>
          <div id="comparison">
            <div class="readings" id="delta"></div>
            <div class="split">
              <div class="chart">
                <h3 id="end-title"></h3>
                <div id="bars"></div>
                <p class="minor" id="times"></p>
              </div>
              <div class="chart">
                <h3>Median absolute endpoint gap</h3>
                <p class="minor">
                  33 comparable days, with the same method and efficiency for all three
                  power inputs.
                </p>
                <div id="typical"></div>
              </div>
            </div>
          </div>
        </div>
        <p class="note">
          An RTD value is a dispatch figure. The historical CSV can cover a different set
          of batteries. Fleet coverage, timing and concurrent charging and discharging can
          all affect the result.
        </p>
        <details>
          <summary>How the comparison works</summary>
          <p>
            Positive MW denotes discharge. Multiply charging power by the selected
            efficiency and divide discharging power by it. Apply the rate for one twelfth
            of an hour. The trapezoid uses the average of the two converted rates.
          </p>
          <p>
            We use the first displayed value as the only anchor, stop at the first missing
            input and leave any negative estimates intact. Times follow the chart labels.
            The two local clock changes are excluded from all 18 model summaries. Daily
            differences are rounded to 0.001 MWh before taking a median.
          </p>
          <p>
            The reported battery series is distinct from the hybrid section in the daily
            report. These assumptions illustrate sensitivity. They do not establish an
            actual fleet efficiency or meter reading.
          </p>
        </details>
        <div class="refs">
          <a id="daily-link">Daily storage report</a
          ><a id="csv-link">Historical power CSV</a>
        </div>
      </section>
      <section id="australia">
        <div class="kicker">02 &nbsp; AEMO · National Electricity Market</div>
        <h2>Where does the next interval start?</h2>
        <p class="lead">
          AEMO publishes an initial energy value and a projection for each reporting unit.
          Compare the projection with the next initial value for that same unit, skipping
          gaps.
        </p>
        <div class="controls">
          <label
            >Next Day Dispatch batches<select id="batch">
              <option value="3">27–29 December 2026</option>
              <option value="0">27 December 2026</option>
              <option value="1">28 December 2026</option>
              <option value="2">29 December 2026</option>
            </select></label
          >
        </div>
        <div class="panel" aria-live="polite" aria-atomic="true">
          <h3 id="au-title"></h3>
          <p class="minor" id="au-coverage"></p>
          <div id="au-stats" class="readings"></div>
          <div class="split">
            <div>
              <h3>Data coverage by unit</h3>
              <div id="au-bars"></div>
            </div>
            <div>
              <h3>Adjacent intervals</h3>
              <div id="au-pairs"></div>
              <p id="au-gap" class="minor"></p>
            </div>
          </div>
        </div>
        <p class="note">
          The complete set can change when the time range changes. The combined sample
          includes 150 pairs across file boundaries. Empty fields remain missing. This
          sample does not measure national storage capacity.
        </p>
        <div class="refs">
          <a href="https://www.nemweb.com.au/Reports/CURRENT/Next_Day_Dispatch/"
            >Dispatch files</a
          ><a
            href="https://www.nemweb.com.au/Reports/CURRENT/MMSDataModelReport/Electricity/ElectricityDataModelReport_files/Elec20_1.htm"
            >AEMO field definitions</a
          >
        </div>
      </section>
      <section id="brazil">
        <div class="kicker">03 &nbsp; ONS · Brazilian reservoirs</div>
        <h2>Why keep values above 100%?</h2>
        <p class="lead">
          Brazil’s daily EAR series relates stored water to electricity generation along a
          cascade. The published maximum can change. In 2,390 of 39,440 subsystem-days the
          reported percentage exceeds 100%. Capping it would hide part of the record.
        </p>
        <div class="controls">
          <label
            >ONS subsystem<select id="region">
              <option value="N">North</option>
              <option value="NE">Northeast</option>
              <option value="SE">Southeast</option>
              <option value="S">South</option>
            </select></label
          >
          <label>Year<select id="year"></select></label>
        </div>
        <div class="panel" aria-live="polite" aria-atomic="true">
          <h3 id="br-title"></h3>
          <p class="minor" id="br-through"></p>
          <div id="br-summary" class="readings"></div>
          <div class="split">
            <div>
              <h3>Annual range, 2000–2026</h3>
              <div class="scale" aria-hidden="true">
                <div class="ticks">
                  <span style="bottom: 100%">120%</span
                  ><span style="bottom: 83.3333%">100%</span
                  ><span style="bottom: 50%">60%</span><span style="bottom: 0">0%</span>
                </div>
                <div class="slices" id="annual"></div>
                <div></div>
                <div class="axis">
                  <span>2000</span><span>2013</span><span>2026</span>
                </div>
              </div>
              <p class="minor">
                Each bar spans the lowest to the highest reported daily percentage. The
                brown section lies above the 100% rule. Use the year selector for exact
                values.
              </p>
            </div>
            <div>
              <h3 id="br-reference"></h3>
              <p id="br-capacity" class="minor"></p>
              <p id="br-peak" class="notice"></p>
            </div>
          </div>
          <div id="latest" class="tabular"></div>
        </div>
        <p class="note">
          ONS records the energy and its reference maximum in MW-months. The ratio uses
          values for the same date and subsystem. These figures alone cannot explain why a
          reference is exceeded.
        </p>
        <div class="refs">
          <a id="year-link">Yearly CSV</a
          ><a href="https://dados.ons.org.br/dataset/ear-diario-por-subsistema"
            >ONS open data</a
          ><a
            href="https://ons-aws-prod-opendata.s3.amazonaws.com/dataset/ear_subsistema_di/DicionarioDados_EarPorSubsistema.pdf"
            >Field dictionary (PDF)</a
          >
        </div>
      </section>
    </main>
    <footer class="wrap">
      <p>
        Independent data review for
        <a href="https://github.com/electricitymaps/electricitymaps-contrib/issues/8712"
          >Electricity Maps discussion #8712</a
        >. The figures are bundled locally. Source links open the operators’ websites.
      </p>
      <p>
        Sources include CAISO, AEMO and ONS. OpenAI Codex prepared the analysis, code and
        text. See the accompanying README for methods and reproduction steps.
      </p>
    </footer>
    <!-- Keep the generated JSON compact so the offline report can be rebuilt with Python alone. -->
    <!-- prettier-ignore -->
    <script type="application/json" id="input">@@PAYLOAD@@</script>
    <script>
      'use strict';
      {
        const $ = (id) => document.getElementById(id);
        const { tables, urls } = JSON.parse($('input').textContent);
        function read(name) {
          const [keys, ...rows] = tables[name];
          return rows.map((values) =>
            Object.fromEntries(keys.map((k, i) => [k, values[i]]))
          );
        }
        const coverage = read('battery-coverage'),
          metrics = read('battery-comparisons');
        const typical = read('battery-sensitivity'),
          batches = read('dispatch-intervals');
        const yearly = read('hydro-annual'),
          latest = read('hydro-latest');
        const nameOf = (id, key) =>
          Array.from($(id).options).find((o) => o.value === key).text;
        const val = (id) => $(id).value;
        const show = (id, text) => {
          $(id).textContent = text;
        };
        const qty = (val, decimals = 3) =>
          Number(val).toLocaleString('en-US', { maximumFractionDigits: decimals });
        const pct = (n) => qty(n, 4) + '%';
        function dateLabel(s, year = false) {
          const [y, m, d] = s.split('-');
          const month = 'Jan Feb Mar Apr May Jun Jul Aug Sep Oct Nov Dec'.split(' ')[
            Number(m) - 1
          ];
          return Number(d) + ' ' + month + (year ? ' ' + y : '');
        }
        function el(tag, text = '', kind = '') {
          const node = document.createElement(tag);
          node.textContent = text;
          if (kind) node.className = kind;
          return node;
        }
        function reading(label, value, caption, kind = '') {
          const container = el('div');
          container.append(
            el('div', label, 'num'),
            el('span', value, 'figure ' + kind),
            el('small', caption)
          );
          return container;
        }
        function bar(label, value, max, units = '', style = '', active = false) {
          const item = el('div', '', 'item');
          const row = el('div', '', 'row');
          row.append(
            el('span', label, active ? 'selected' : ''),
            el('b', qty(value) + units)
          );
          const track = el('div', '', 'track');
          track.setAttribute('aria-hidden', 'true');
          const fill = el('div', '', 'fill ' + style);
          fill.style.width = (100 * Number(value)) / max + '%';
          track.append(fill);
          item.append(row, track);
          return item;
        }
        function ca() {
          const day = val('day'),
            power = val('power'),
            method = val('method'),
            eta = val('eta');
          const date = dateLabel(day, true),
            c = coverage.find((r) => r.day === day);
          show(
            'ca-heading',
            date + ' · ' + Number(c.civil_minutes) / 60 + ' hours on the local clock'
          );
          const n = Number(c.state_numeric);
          show(
            'coverage',
            qty(n) +
              ' of ' +
              c.display_positions +
              ' RTD storage values present. ' +
              'The displayed range is ' +
              qty(c.min_MWh) +
              ' to ' +
              qty(c.max_MWh) +
              ' MWh.'
          );
          $('daily-link').href = urls['caiso-' + day + '.html'];
          $('csv-link').href = urls['caiso-' + day + '.csv'];
          const ordinary = c.compare === 'True';
          $('comparison').hidden = !ordinary;
          $('clock').hidden = ordinary;
          if (!ordinary) {
            show(
              'clock',
              Number(c.civil_minutes) < 1440
                ? 'Spring clock change. The twelve positions from 02:00 to 02:55 are missing. This day is excluded from integration.'
                : 'Autumn clock change. The chart shows 288 positions for 300 five-minute intervals. The repeated hour is ambiguous, so this day is excluded from integration.'
            );
            return;
          }
          const aligned = (r) => r.method === method && r.one_way_efficiency === eta;
          const m = metrics.find((r) => r.day === day && r.power === power && aligned(r));
          const delta = Number(m.signed_end_difference_MWh);
          const sign = delta < 0 ? '−' : delta > 0 ? '+' : '';
          const direction = delta < 0 ? 'below' : delta > 0 ? 'above' : 'equal to';
          $('delta').replaceChildren(
            reading(
              'Signed endpoint gap',
              sign + qty(Math.abs(delta)),
              'MWh · estimate ' + direction + ' RTD'
            ),
            reading(
              'Largest absolute gap',
              qty(m.largest_abs_difference_MWh),
              'MWh · within the day',
              'emphasis'
            ),
            reading(
              'Median absolute gap',
              qty(m.median_abs_difference_MWh),
              'MWh · within the day'
            )
          );
          show('end-title', 'Stored energy at ' + m.last_label);
          const limit = Math.max(m.reported_end_MWh, m.integrated_end_MWh);
          $('bars').replaceChildren(
            bar('Reported RTD', m.reported_end_MWh, limit, ' MWh', 'blue'),
            bar('Integrated', m.integrated_end_MWh, limit, ' MWh')
          );
          show(
            'times',
            'Start at ' +
              qty(c.start_MWh) +
              ' MWh at 00:00. Use ' +
              m.steps +
              ' five-minute steps.' +
              (c.missing_labels
                ? ' RTD values are missing at ' +
                  c.missing_labels.split(' ').join(' and ') +
                  '.'
                : '')
          );
          const choices = typical.filter(aligned);
          const upper = Math.max(...choices.map((r) => r.median_abs_end_difference_MWh));
          $('typical').replaceChildren(
            ...choices.map((r) =>
              bar(
                nameOf('power', r.power) + (r.power === power ? ' (selected)' : ''),
                r.median_abs_end_difference_MWh,
                upper,
                ' MWh',
                r.power === power ? '' : 'blue',
                r.power === power
              )
            )
          );
        }
        function au() {
          const b = batches[Number(val('batch'))],
            total = Number(b.consecutive_unit_pairs),
            exceed = Number(b.over_1_MWh);
          const units = Number(b.units_with_any_pair),
            complete = Number(b.complete_units);
          show(
            'au-title',
            nameOf('batch', val('batch')) +
              ' · ' +
              qty(b.intervals) +
              ' dispatch intervals'
          );
          show(
            'au-coverage',
            qty(b.both_energy_fields) +
              ' of ' +
              qty(b.unit_rows) +
              ' unit rows report both energy fields. ' +
              'The other ' +
              qty(b.neither_energy_field) +
              ' have neither.'
          );
          $('au-stats').replaceChildren(
            reading(
              'Median absolute gap',
              qty(b.median_abs_gap_MWh, 6),
              'MWh · projection to next start'
            ),
            reading(
              'Gaps above 1 MWh',
              qty(exceed),
              qty((100 * exceed) / total, 2) + '% of adjacent pairs',
              'emphasis'
            ),
            reading(
              'Complete units',
              complete + ' / ' + units,
              'Report both fields in every interval'
            )
          );
          $('au-bars').replaceChildren(
            bar('Any interval', units, units, '', 'blue'),
            bar('Every interval', complete, units),
            el(
              'p',
              b.min_units_per_interval +
                ' to ' +
                b.max_units_per_interval +
                ' units report both fields per interval.',
              'minor'
            )
          );
          $('au-pairs').replaceChildren(
            bar('At most 1 MWh', total - exceed, total),
            bar('Above 1 MWh', exceed, total, '', 'amber')
          );
          show(
            'au-gap',
            qty(total) +
              ' consecutive pairs. Largest absolute gap ' +
              qty(b.max_abs_gap_MWh, 6) +
              ' MWh.'
          );
        }
        function br() {
          const region = val('region'),
            year = val('year');
          const items = yearly.filter((r) => r.subsystem === region),
            r = items.find((row) => row.year === year);
          const end = latest.find((d) => d.subsystem === region);
          show('br-title', nameOf('region', region) + ' · ' + year);
          show(
            'br-through',
            dateLabel(r.start, true) +
              ' to ' +
              dateLabel(r.through, true) +
              ' · ' +
              r.days +
              ' daily records'
          );
          $('br-summary').replaceChildren(
            reading('Lowest share', pct(r.min_pct), dateLabel(r.min_on, true)),
            reading(
              'Highest share',
              pct(r.max_pct),
              dateLabel(r.max_on, true),
              Number(r.max_pct) > 100 ? 'emphasis' : ''
            ),
            reading(
              'Days above 100%',
              qty(r.out_of_bounds),
              'Of ' + r.days + ' days in this sample'
            )
          );
          $('annual').replaceChildren(
            ...items.map((t) => {
              const slice = el('div', '', t.year === year ? 'slice active' : 'slice');
              function span(lo, hi, kind) {
                const v = el('div', '', 'span ' + kind);
                v.style.bottom = (100 * lo) / 120 + '%';
                v.style.height = (100 * (hi - lo)) / 120 + '%';
                slice.append(v);
              }
              span(Number(t.min_pct), Math.min(Number(t.max_pct), 100), '');
              if (Number(t.max_pct) > 100) span(100, Number(t.max_pct), 'high');
              return slice;
            })
          );
          show('br-reference', 'Reference maximum in ' + year);
          const count = Number(r.changes_in_maximum);
          show(
            'br-capacity',
            'First day ' +
              qty(r.first_capacity_MW_month) +
              ' MW-months. Last day ' +
              qty(r.last_capacity_MW_month) +
              ' MW-months. The series records ' +
              count +
              ' ' +
              (count === 1 ? 'change' : 'changes') +
              ' from the preceding day during this period.'
          );
          const peak = items.reduce((a, b) =>
            Number(a.max_pct) >= Number(b.max_pct) ? a : b
          );
          show(
            'br-peak',
            'Across the whole sample, ' +
              nameOf('region', region) +
              ' reached ' +
              pct(peak.max_pct) +
              ' on ' +
              dateLabel(peak.max_on, true) +
              '. ' +
              (Number(peak.max_pct) > 100
                ? 'This value uses the maximum for that date.'
                : 'The series stayed within the stated maximum.')
          );
          $('latest').replaceChildren(
            reading(
              'Last common date',
              dateLabel(end.date, true),
              'Same subsystem, across all years'
            ),
            reading('Recorded energy', qty(end.reported_MW_month), 'MW-months'),
            reading('Dated maximum', qty(end.maximum_MW_month), 'MW-months'),
            reading('Reported share', pct(end.reported_percent), 'As published by ONS')
          );
          $('year-link').href = urls['EAR_DIARIO_SUBSISTEMA_' + year + '.csv'];
          show('year-link', year + ' CSV');
        }
        coverage.forEach((d) =>
          $('day').add(
            new Option(
              dateLabel(d.day) + (d.compare === 'False' ? ' · clock change' : ''),
              d.day
            )
          )
        );
        yearly
          .filter((r) => r.subsystem === 'N')
          .forEach((d) => $('year').add(new Option(d.year, d.year)));
        $('day').value = '2026-12-14';
        $('year').value = '2011';
        for (const [fields, run] of [
          [['day', 'power', 'method', 'eta'], ca],
          [['batch'], au],
          [['region', 'year'], br],
        ]) {
          for (const id of fields) $(id).addEventListener('change', run);
          run();
        }
      }
    </script>
  </body>
</html>
