<!DOCTYPE html>
<html lang="en">
  <head>
    <meta charset="utf-8" />
    <meta name="viewport" content="width=device-width,initial-scale=1" />
    <title>Peru’s 220 kV marginal costs · COES source comparison</title>
    <style>
      :root {
        --ink: #112f35;
        --slate: #425d63;
        --mist: #e6eeea;
        --line: #c5d4cf;
        --green: #08584b;
        --teal: #0b6758;
        --soft: #dbf0e8;
        --amber: #f7e2a3;
        --rose: #ffded2;
        --paper: #f4f6f3;
        --white: #fff;
        --accent: #9c3917;
      }
      * {
        box-sizing: border-box;
      }
      body {
        margin: 0;
        background: var(--paper);
        color: var(--ink);
        font: 1rem/1.55 system-ui, -apple-system, BlinkMacSystemFont, 'Segoe UI',
          sans-serif;
        font-variant-numeric: tabular-nums;
        overflow-wrap: anywhere;
      }
      a {
        color: var(--green);
        text-underline-offset: 0.2em;
        text-decoration-thickness: 0.085em;
      }
      h1,
      h2,
      h3,
      p,
      figure,
      dl,
      dd {
        margin: 0;
      }
      h1,
      h2,
      h3 {
        line-height: 1.15;
        text-wrap: balance;
      }
      h1 {
        font-weight: 650;
        letter-spacing: -0.045em;
        font-size: clamp(2rem, 5.1vw, 3.8rem);
        max-width: 18em;
      }
      h2 {
        font-size: clamp(1.4rem, 3vw, 1.95rem);
        letter-spacing: -0.035em;
      }
      h3 {
        font-size: 1.08rem;
      }
      p + p {
        margin-top: 0.7rem;
      }
      .wrap {
        width: min(100% - 2rem, 1060px);
        margin: auto;
      }
      .mast {
        background: var(--ink);
        color: white;
        border-top: 5px solid #f6bc6c;
      }
      .mast a {
        color: #c7f2df;
      }
      .kicker,
      .label {
        font-size: 0.76rem;
        letter-spacing: 0.09em;
        font-weight: 750;
        text-transform: uppercase;
      }
      .kicker {
        color: #c7f2df;
        display: flex;
        gap: 1rem;
        flex-wrap: wrap;
        align-items: center;
        justify-content: space-between;
        padding: 1.15rem 0;
        border-bottom: 1px solid #456266;
      }
      .tag {
        display: inline-flex;
        gap: 0.6rem;
        align-items: center;
      }
      .tag svg {
        flex-shrink: 0;
      }
      .intro {
        padding: clamp(1.5rem, 4vw, 2.8rem) 0;
      }
      .lead {
        font-size: clamp(1rem, 2vw, 1.16rem);
        color: #e0eeee;
        max-width: 72ch;
        margin-top: 0.85rem;
      }
      .metrics {
        display: grid;
        grid-template-columns: repeat(3, minmax(0, 1fr));
        border-top: 1px solid #456266;
      }
      .metrics > div {
        padding: 1.25rem 0;
        min-width: 0;
      }
      .metrics strong {
        display: block;
        color: #edfff8;
        letter-spacing: -0.025em;
        font-size: clamp(1.7rem, 3.1vw, 2.3rem);
        line-height: 1.12;
      }
      .metrics .highlight {
        color: #ffc481;
      }
      .metrics span {
        display: block;
        color: #e5f3f0;
        font-size: 0.93rem;
        padding-top: 0.35rem;
        padding-right: 0.4rem;
      }
      main {
        padding: 1.4rem 0 0;
      }
      section,
      .notes {
        background: white;
        border: 1px solid var(--line);
        border-radius: 1.05rem;
        padding: clamp(1rem, 3.3vw, 2rem);
        margin-bottom: 1.3rem;
      }
      .heading {
        display: flex;
        align-items: flex-end;
        gap: 1rem;
        flex-wrap: wrap;
        justify-content: space-between;
      }
      .heading > * {
        min-width: 0;
      }
      .label {
        display: block;
        color: var(--green);
        margin-bottom: 0.52rem;
      }
      .summary {
        margin: 0.75rem 0;
        color: var(--slate);
        max-width: 76ch;
      }
      .source {
        font-size: 0.9rem;
        color: var(--slate);
      }
      label {
        font-size: 0.9rem;
        font-weight: 650;
        display: block;
        margin-bottom: 0.3rem;
      }
      input,
      select,
      button {
        font: inherit;
        color: inherit;
        border-radius: 0.42rem;
        min-width: 0;
      }
      button,
      select,
      summary {
        cursor: pointer;
      }
      button:focus-visible,
      select:focus-visible,
      a:focus-visible,
      summary:focus-visible {
        outline: 3px solid #8b3900;
        outline-offset: 4px;
      }
      select {
        display: block;
        max-width: 100%;
        width: 100%;
        background: var(--white);
        padding: 0.55rem 0.68rem;
        border: 1px solid #5f7c79;
        min-height: 2.65rem;
      }
      .pick {
        flex: 0 1 16rem;
        max-width: 100%;
      }
      .legend {
        display: flex;
        gap: 0.5rem 1rem;
        flex-wrap: wrap;
        list-style: none;
        padding: 0;
        margin: 1rem 0;
        font-size: 0.9rem;
      }
      .legend li {
        display: flex;
        align-items: center;
        gap: 0.45rem;
      }
      .dot {
        width: 1.15rem;
        height: 1.15rem;
        border: 1px solid #5c7474;
        display: inline-grid;
        place-items: center;
        line-height: 0.88;
        font-weight: 700;
        border-radius: 0.24rem;
      }
      .grid {
        display: grid;
        grid-template-columns: repeat(12, minmax(0, 1fr));
        gap: 0.38rem;
      }
      .cell {
        min-height: 3.3rem;
        display: grid;
        place-items: center;
        border: 1px solid transparent;
        padding: 0.42rem 0.08rem;
        font-size: 0.85rem;
        line-height: 1.3;
        font-weight: 650;
      }
      .cell span {
        font-size: 0.81rem;
        font-weight: 500;
        display: block;
      }
      .full {
        background: var(--soft);
        color: #064d43;
      }
      .part {
        background: var(--amber);
        color: #654507;
      }
      .empty {
        background: var(--rose);
        color: #832e15;
      }
      .cell[aria-pressed='true'] {
        box-shadow: inset 0 0 0 2px currentColor;
        border-color: currentColor;
      }
      .cell:hover {
        border-color: currentColor;
      }
      .pane {
        margin-top: 1rem;
        background: var(--paper);
        border-left: 0.28rem solid var(--teal);
        padding: 1rem 1.1rem;
        border-radius: 0.3rem;
        display: grid;
        gap: 0.35rem;
      }
      .num {
        color: var(--green);
        font-weight: 700;
      }
      .paircontrols {
        margin: 1.25rem 0;
        display: grid;
        gap: 0.6rem;
        grid-template-columns: repeat(auto-fit, minmax(min(100%, 15rem), 1fr));
      }
      .paircontrols button {
        padding: 0.66rem 0.9rem;
        border: 1px solid #9cb5b1;
        background: var(--white);
        text-align: left;
        line-height: 1.3;
        font-size: 0.95rem;
        min-height: 3.4rem;
      }
      .paircontrols button[aria-pressed='true'] {
        color: white;
        background: var(--green);
        border-color: var(--green);
      }
      .paircontrols button:hover {
        text-decoration: underline;
        text-underline-offset: 0.2rem;
      }
      .stats,
      .steps {
        display: grid;
        grid-template-columns: repeat(3, minmax(0, 1fr));
        gap: 1rem;
        margin-top: 1rem;
      }
      .stats > div {
        padding: 1rem 0;
        border-top: 1px solid var(--line);
      }
      .stats dt,
      .steps dt {
        color: var(--slate);
        font-size: 0.93rem;
      }
      .stats dd {
        font-weight: 660;
        font-size: 1.5rem;
        line-height: 1.4;
      }
      .breakdown {
        background: var(--paper);
        padding: 1rem 1.2rem;
        border-radius: 0.7rem;
        margin-top: 1.1rem;
      }
      .steps {
        gap: 1rem;
        margin: 0.9rem 0;
      }
      .steps dd {
        font-weight: 700;
        font-size: 1.15rem;
        color: var(--green);
      }
      .total {
        display: flex;
        align-items: baseline;
        justify-content: space-between;
        gap: 0.2rem 0.7rem;
        flex-wrap: wrap;
        border-top: 1px solid var(--line);
        padding-top: 0.6rem;
      }
      .total b {
        color: var(--accent);
        font-size: 1.45rem;
      }
      details {
        border-top: 1px solid var(--line);
        padding-top: 0.8rem;
        margin-top: 1rem;
      }
      summary {
        font-weight: 650;
        color: var(--green);
        padding: 0.2rem 0;
      }
      details p {
        margin-top: 0.6rem;
      }
      .samples {
        margin: 1rem 0;
        display: grid;
        grid-template-columns: repeat(3, minmax(0, 1fr));
        gap: 0.8rem;
      }
      .sample {
        padding: 1rem;
        border: 1px solid var(--line);
        border-radius: 0.65rem;
      }
      .sample h3 {
        margin-bottom: 0.65rem;
      }
      .sample div {
        display: flex;
        justify-content: space-between;
        flex-wrap: wrap;
        gap: 0.12rem 0.6rem;
        margin: 0.2rem 0;
        font-size: 0.92rem;
      }
      .sample dd {
        font-weight: 650;
      }
      .note {
        color: var(--accent);
      }
      footer {
        padding: 0 0 2.2rem;
        font-size: 0.92rem;
        color: var(--slate);
      }
      ul {
        padding-left: 1.2rem;
        margin-bottom: 0;
      }
      li + li {
        margin-top: 0.35rem;
      }
      .legend li {
        margin: 0;
      }
      [hidden] {
        display: none !important;
      }
      @media (max-width: 890px) {
        .grid {
          grid-template-columns: repeat(8, minmax(0, 1fr));
        }
        .samples {
          grid-template-columns: repeat(auto-fit, minmax(min(100%, 13rem), 1fr));
        }
      }
      @media (max-width: 650px) {
        .grid {
          grid-template-columns: repeat(6, minmax(0, 1fr));
          gap: 0.26rem;
        }
        .metrics {
          grid-template-columns: 1fr;
          padding: 0.65rem 0;
          gap: 0.2rem;
        }
        .metrics > div {
          display: flex;
          gap: 0.72rem;
          align-items: baseline;
          padding: 0.2rem 0;
        }
        .metrics strong {
          font-size: 1.4rem;
          min-width: 3.85rem;
        }
        .metrics span {
          padding-top: 0;
        }
        .pick {
          flex: auto;
        }
        .stats,
        .steps {
          grid-template-columns: 1fr;
          gap: 0.35rem;
        }
        .stats > div,
        .steps > div {
          display: flex;
          flex-wrap: wrap;
          justify-content: space-between;
          align-items: center;
          gap: 0.25rem 0.6rem;
        }
        .stats > div {
          padding: 0.6rem 0;
        }
        .stats dd {
          font-size: 1.28rem;
        }
      }
      @media (max-width: 425px) {
        .grid {
          grid-template-columns: repeat(4, minmax(0, 1fr));
        }
        .kicker {
          gap: 0.6rem;
        }
        .wrap {
          width: calc(100% - 1.35rem);
        }
        .breakdown,
        .pane {
          padding: 0.86rem;
        }
        .cell {
          font-size: 0.8rem;
        }
        .tag {
          gap: 0.35rem;
        }
      }
      @media (max-width: 340px) {
        .grid {
          grid-template-columns: repeat(3, minmax(0, 1fr));
        }
      }
      @media print {
        body {
          background: white;
        }
        section {
          break-inside: avoid;
        }
        .mast,
        .mast a,
        .lead,
        .metrics strong,
        .metrics span,
        .kicker,
        .metrics .highlight {
          color: var(--ink);
          background: white;
        }
        .paircontrols button[aria-pressed='false'] {
          display: none;
        }
      }
    </style>
  </head>
  <body>
    <header class="mast">
      <div class="wrap">
        <div class="kicker">
          <span class="tag"
            ><svg
              aria-hidden="true"
              width="32"
              height="23"
              viewBox="0 0 32 23"
              fill="none"
              stroke="currentColor"
              stroke-width="2.3"
            >
              <path d="M1 17h6V7h6v12h6V3h6v10h6" /></svg
            >COES · 220 kV · Peru</span
          ><a
            href="https://github.com/electricitymaps/electricitymaps-contrib/issues/8701"
            >Issue #8701</a
          >
        </div>
        <div class="intro">
          <h1>Peru’s half-hourly marginal costs</h1>
          <p class="lead">
            An average depends on which buses enter it. The bulk exports contained up to
            73 distinct 220 kV names per interval. The revised reports covered the same 86
            names throughout the sample.
          </p>
        </div>
        <div class="metrics">
          <div><strong>2,208</strong><span>half-hours across 46 sampled days</span></div>
          <div>
            <strong class="highlight">265</strong
            ><span>missing from the bulk exports</span>
          </div>
          <div>
            <strong class="highlight">129</strong
            ><span>more with fewer than 73 names</span>
          </div>
        </div>
      </div>
    </header>
    <main class="wrap">
      <section aria-labelledby="coverage">
        <div class="heading">
          <div>
            <span class="label">01 / Bulk exports</span>
            <h2 id="coverage">Which half-hours are present?</h2>
          </div>
          <div class="pick" data-dynamic hidden>
            <label for="day">Sample day in Lima</label
            ><select id="day"></select>
          </div>
        </div>
        <p class="summary">
          The sample covers November, 1–15 December and 29 December 2026. The clock shows
          interval starts in Peru (UTC−5). Each cell counts distinct bus names.
        </p>
        <noscript
          ><p>
            Of 1,440 November intervals, 1,263 were present. The first half of December
            had 636 of 720, and 29 December had 44 of 48. Enable JavaScript to inspect the
            interval grid and compare editions.
          </p></noscript
        >
        <div data-dynamic hidden>
          <ul class="legend" aria-label="Coverage key">
            <li><span class="dot full" aria-hidden="true">●</span>All 73 names</li>
            <li><span class="dot part" aria-hidden="true">◐</span>Partial roster</li>
            <li><span class="dot empty" aria-hidden="true">–</span>Missing interval</li>
          </ul>
          <div
            class="grid"
            id="slots"
            role="group"
            aria-label="Select a half-hour. Use the arrow keys to move."
          ></div>
          <div class="pane" aria-live="polite" aria-atomic="true">
            <h3 id="window"></h3>
            <p id="slotText"></p>
            <p id="dayText" class="source"></p>
          </div>
        </div>
        <details>
          <summary>How the coverage check works</summary>
          <p>
            A bus is a connection point in the power network. Each bulk workbook contained
            73 distinct 220 kV display names overall. A full cell means all 73 occur
            together. It does not establish complete national coverage.
          </p>
          <p>
            The grouped cost gives one vote to each displayed name, averaging repeated
            rows under that name first. The comparison with the simple row mean isolates
            the effect of duplicate weighting. The largest absolute shift in these exports
            was 4.38 PEN/MWh.
          </p>
          <p>
            COES labels the first half-hour 00:30 and the final one 23:59. The grid
            displays those slots at 00:00 and 23:30 respectively. Missing slots stay
            empty.
          </p>
        </details>
      </section>
      <section aria-labelledby="editions">
        <span class="label">02 / Matched times</span>
        <h2 id="editions">How much do editions differ?</h2>
        <p class="summary">
          Between the November preliminary and final reports, 1,462 of 123,840 matched
          costs changed. The changes were concentrated in 17 half-hours. All amounts are
          in Peruvian soles per MWh.
        </p>
        <div data-dynamic hidden>
          <div
            class="paircontrols"
            id="pairs"
            role="group"
            aria-label="Choose a comparison"
          ></div>
          <div aria-live="polite" aria-atomic="true">
            <h3 id="pairTitle"></h3>
            <dl class="stats">
              <div>
                <dt>Paired half-hours</dt>
                <dd id="paired"></dd>
              </div>
              <div>
                <dt>Average absolute gap</dt>
                <dd id="avg"></dd>
              </div>
              <div>
                <dt>Median absolute gap</dt>
                <dd id="median"></dd>
              </div>
            </dl>
            <p id="changeNote"></p>
            <div class="breakdown">
              <h3 id="peak"></h3>
              <p class="source" id="path"></p>
              <dl class="steps">
                <div>
                  <dt>First roster to shared names</dt>
                  <dd id="c0"></dd>
                </div>
                <div>
                  <dt>Cost change on shared names</dt>
                  <dd id="c1"></dd>
                </div>
                <div>
                  <dt>Shared names to second roster</dt>
                  <dd id="c2"></dd>
                </div>
              </dl>
              <div class="total">
                <strong>Signed change in the mean</strong><b id="gap"></b>
              </div>
            </div>
          </div>
        </div>
        <details>
          <summary>Reading the differences</summary>
          <p>
            Each gap compares the two means for a half-hour present on both sides. The
            largest absolute gap is shown with its sign, calculated as the second mean
            minus the first. The three steps separate the effects of name selection and
            cost changes. Display rounding may affect the sum.
          </p>
          <p>
            For a row-by-row comparison, only exact display names shared at a given start
            time are paired. A difference above 0.000001 PEN/MWh counts as a change. Name
            matching does not settle questions about aliases or physical identity. The two
            November preliminary files span 1–15 and 1–30 November, so their overlap
            covers 15 days.
          </p>
        </details>
      </section>
      <section aria-labelledby="detail">
        <span class="label">03 / 29 December 2026</span>
        <h2 id="detail">The same time, three different views</h2>
        <p class="summary">
          At these three checks, the detailed page and daily report agreed on all 189
          shared name–time pairs after duplicate rows were averaged. Their means still
          differed because their rosters differed.
        </p>
        <div class="samples">
          <article class="sample">
            <h3>00:00–00:30</h3>
            <dl>
              <div>
                <dt>Detail · 67</dt>
                <dd>91.964</dd>
              </div>
              <div>
                <dt>Daily · 86</dt>
                <dd>92.392</dd>
              </div>
              <div>
                <dt>Bulk · 73</dt>
                <dd>91.867</dd>
              </div>
            </dl>
          </article>
          <article class="sample">
            <h3>14:00–14:30</h3>
            <dl>
              <div>
                <dt>Detail · 67</dt>
                <dd>92.762</dd>
              </div>
              <div>
                <dt>Daily · 86</dt>
                <dd>93.029</dd>
              </div>
              <div>
                <dt>Bulk</dt>
                <dd class="note">Missing</dd>
              </div>
            </dl>
          </article>
          <article class="sample">
            <h3>23:30–00:00</h3>
            <dl>
              <div>
                <dt>Detail · 67</dt>
                <dd>95.132</dd>
              </div>
              <div>
                <dt>Daily · 86</dt>
                <dd>95.642</dd>
              </div>
              <div>
                <dt>Bulk · 73</dt>
                <dd>93.759</dd>
              </div>
            </dl>
          </article>
        </div>
        <p class="source">
          The labels give the number of distinct 220 kV names. The values are equal-name
          means in PEN/MWh. The detailed tables were retrieved after the operating day.
          They cannot establish what was available at dispatch time.
        </p>
      </section>
      <section aria-labelledby="choice">
        <span class="label">04 / Interpretation</span>
        <h2 id="choice">Keep each publication stage visible</h2>
        <p class="summary">
          The proposed 220 kV average is an experimental indicator. It gives every name
          the same weight, regardless of load. COES publishes costs at individual buses.
          An official national price would need its own definition.
        </p>
        <p>
          For a reproducible comparison, keep separate series for real-time publications,
          daily reports, preliminary reports and final reports. The accompanying
          calculator withholds a mean whenever the set of names differs from the November
          final roster.
        </p>
        <ul>
          <li>
            <a
              href="https://www.coes.org.pe/Portal/MercadoMayorista/CostosMarginales/Index"
              >COES real-time marginal costs</a
            >
            — interval tables and bulk downloads
          </li>
          <li>
            <a
              href="https://www.coes.org.pe/Portal/mercadomayorista/costosmarginales/revisados"
              >COES revised marginal costs</a
            >
            — daily and monthly workbooks
          </li>
          <li>
            <a
              href="https://www.coes.org.pe/Portal/MarcoNormativo/Procedimientos/Tecnicos"
              >COES technical procedure 07</a
            >
            — sections 3.1.1 and 5 on timing and publications
          </li>
        </ul>
      </section>
    </main>
    <footer class="wrap">
      Source snapshot collected on 31 December 2026 UTC. Analysis and tests prepared with
      OpenAI Codex. This report runs offline.
    </footer>
    <!-- Keep the generated JSON compact so the offline report can be rebuilt with Python alone. -->
    <!-- prettier-ignore -->
    <script id="reportData" type="application/json">@@PAYLOAD@@</script>
    <script>
      'use strict';
      const report = JSON.parse(document.getElementById('reportData').textContent);
      const el = (id) => document.getElementById(id);
      const text = (id, value) => {
        el(id).textContent = value;
      };
      const count = (x) => x.toLocaleString('en-US');
      const amount = (x) =>
        x.toLocaleString('en-US', { minimumFractionDigits: 3, maximumFractionDigits: 3 });
      const signed = (x) =>
        (Math.abs(x) < 0.0005 ? '' : x < 0 ? '−' : '+') + amount(Math.abs(x));
      const clock = (i) =>
        String(Math.floor((i % 48) / 2)).padStart(2, '0') + (i % 2 ? ':30' : ':00');
      const currentDay = () => report.days[el('day').value];
      function selectSlot(index, focus = false) {
        const items = el('slots').children;
        const info = currentDay();
        for (let i = 0; i < items.length; i++) {
          items[i].setAttribute('aria-pressed', String(index === i));
          items[i].tabIndex = i === index ? 0 : -1;
        }
        const [names, rows, change] = info[index];
        const endLabel = index === 47 ? '23:59' : clock(index + 1);
        text(
          'window',
          clock(index) + '–' + clock(index + 1) + ' · COES label ' + endLabel
        );
        let note;
        if (!names) {
          note =
            'No 220 kV rows in this bulk export. The comparison leaves this interval empty.';
          if (el('day').value === '2026-12-29' && index === 28)
            note =
              'The bulk export omits this half-hour. The interval table has 67 distinct 220 kV names and the daily report has 86.';
        } else {
          note =
            rows +
            ' rows cover ' +
            names +
            ' distinct names. Averaging by name shifts the row mean by ' +
            signed(change) +
            ' PEN/MWh.';
        }
        text('slotText', note);
        const full = info.filter((d) => d[0] === 73).length;
        const absent = info.filter((d) => !d[0]).length;
        text(
          'dayText',
          el('day').selectedOptions[0].text +
            ' · ' +
            full +
            ' full, ' +
            (48 - full - absent) +
            ' partial, ' +
            absent +
            ' missing.'
        );
        if (focus) items[index].focus();
      }
      function drawDay() {
        const cells = el('slots');
        cells.replaceChildren();
        const day = currentDay();
        day.forEach(([n], i) => {
          const button = document.createElement('button');
          const details = document.createElement('span');
          details.textContent = n ? (n === 73 ? '● ' : '◐ ') + n : '–';
          button.className = 'cell ' + (n === 73 ? 'full' : n ? 'part' : 'empty');
          button.textContent = clock(i);
          button.appendChild(details);
          button.setAttribute(
            'aria-label',
            clock(i) + ' start, ' + (n ? n + ' distinct names' : 'missing interval')
          );
          button.type = 'button';
          button.onclick = () => selectSlot(i);
          button.onkeydown = (e) => {
            const cols = getComputedStyle(cells).gridTemplateColumns.split(' ').length;
            const jump = {
              ArrowRight: i + 1,
              ArrowLeft: i - 1,
              ArrowUp: i - cols,
              ArrowDown: i + cols,
              Home: 0,
              End: 47,
            }[e.key];
            if (typeof jump === 'number') {
              e.preventDefault();
              selectSlot(Math.max(0, Math.min(47, jump)), true);
            }
          };
          cells.appendChild(button);
        });
        selectSlot(
          Math.max(
            0,
            day.findIndex((d) => !d[0])
          )
        );
      }
      function compare(index) {
        const c = report.pairs[index];
        Array.from(el('pairs').children).forEach((button, i) =>
          button.setAttribute('aria-pressed', String(i === index))
        );
        text('pairTitle', c.label);
        text('paired', count(c.slots));
        text('avg', amount(c.mad));
        text('median', amount(c.median));
        text(
          'changeNote',
          count(c.changed) +
            ' of ' +
            count(c.costs) +
            ' shared name–time pairs differed across ' +
            count(c.count) +
            ' half-hours.'
        );
        text('peak', 'Largest absolute gap · ' + c.time + ' in Lima');
        text(
          'path',
          c.names[0] +
            ' names in the first source, ' +
            c.names[1] +
            ' shared, ' +
            c.names[2] +
            ' in the second.'
        );
        c.components.forEach((x, i) => text('c' + i, signed(x)));
        text('gap', signed(c.gap) + ' PEN/MWh');
      }
      const picker = el('day');
      for (const key of Object.keys(report.days)) {
        const date = new Date(key + 'T12:00:00Z');
        const name = date.toLocaleDateString('en-GB', {
          timeZone: 'UTC',
          day: 'numeric',
          month: 'long',
          year: 'numeric',
        });
        picker.add(new Option(name, key));
      }
      picker.value = '2026-12-29';
      picker.onchange = drawDay;
      drawDay();
      report.pairs.forEach((pair, i) => {
        const b = document.createElement('button');
        b.type = 'button';
        b.textContent = pair.label;
        b.onclick = () => compare(i);
        el('pairs').appendChild(b);
      });
      compare(1);
      document.querySelectorAll('[data-dynamic]').forEach((x) => {
        x.hidden = false;
      });
    </script>
  </body>
</html>
