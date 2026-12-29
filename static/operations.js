// Host diagnostics never include filenames, printer addresses or account material.
export function operations(ui) {
  const { api, $, esc, btn, sheet, pairs, link, note, date, find, duration, getLS, saveLS } = ui
  const guide = 'https://github.com/Addison16/ForgeSlicer/blob/main/docs/updates.md'
  const bytes = (n) =>
    n >= 1024 ** 3 ? (n / 1024 ** 3).toFixed(1) + ' GB' : Math.round(n / 1024 ** 2) + ' MB'
  async function health(_, button) {
    const d = await api('system')
    if (!button.isConnected) return
    const { used, total, free } = d.storage
    const alerts = []
    if (!d.orca) alerts.push('OrcaSlicer is missing. Rebuild the Docker image before slicing.')
    if (free < 300 * 1024 ** 2)
      alerts.push('Too little storage for a new job. Delete old exports or free space on the host.')
    if (d.locked) alerts.push('An image switch or backup is in progress.')
    if (!window.isSecureContext)
      alerts.push('Use a private HTTPS address for account sign-in and remote desktop.')
    const label = { daily: 'Daily in-app notice', manual: 'Manual', auto: 'Automatic when idle' }
    sheet(
      'Workshop health',
      `<div class="version-card"><small>DATA VOLUME</small><h2>${bytes(free)} free</h2>
       <progress max="${total}" value="${used}" aria-label="Used space"></progress><small>${bytes(used)} used of ${bytes(total)} · Includes other files on this volume</small></div>` +
        alerts.map((text) => note(esc(text), 'triangle-alert', 'warn')).join('') +
        pairs([
          ['ForgeSlice', d.version],
          ['OrcaSlicer', d.orca || 'Missing'],
          ['Plug-in runtime', d.python ? 'Python ' + d.python : 'Unknown'],
          ['Desktop', d.connected ? 'In use' : d.desktop ? 'Online' : 'Off'],
          [
            'Host timer',
            d.timer ? 'Online' : d.heartbeat ? 'Last seen ' + date(d.heartbeat) : 'Not connected',
          ],
          ['Update policy', label[d.policy]],
          ['Models', d.models],
          ['Ready slices', d.slices],
          ['3MF projects', d.projects],
          ['Active jobs', d.queue],
          ['Failed jobs', d.failed],
        ]) +
        (d.printers
          ? btn('probe-printers', 'Check printers (' + d.printers + ')', 'radio', 'wide') +
            '<div id="probe-results" aria-live="polite"></div>'
          : note('Add a printer in Settings to check its connection.')) +
        btn('system-report', 'Save private diagnostics', 'download', 'wide') +
        '<p>Report excludes model names, camera URLs, addresses and access keys.</p>' +
        btn('system', 'Refresh status', 'refresh-cw', 'wide') +
        link(guide + '#unraid-commands', 'Backup and setup guide'),
    )
    $('#sheet .sheethead').report = {
      ...d,
      generated: new Date().toISOString(),
      secureContext: window.isSecureContext,
    }
  }
  async function probe() {
    const output = $('#probe-results'),
      sheetHead = $('#sheet .sheethead')
    output.textContent = 'Reading printer status…'
    const rows = await api('system/printers', {})
    if (!output.isConnected) return
    sheetHead.report.status = rows.map(({ state, ready, queue }) => ({ state, ready, queue }))
    output.innerHTML =
      rows
        .map(
          (
            r,
          ) => `<div class="row divided"><span class="grow">${esc(find('printers', r.id)?.name || 'Printer')}<small>${r.queue ? 'Queued · ' + Number(r.queue) : ''}</small></span>
     <span class="pill ${r.ready ? 'ready' : r.state === 'offline' ? 'failed' : ''}">${esc(r.state)}</span></div>`,
        )
        .join('') +
      (rows.some((r) => !r.ready)
        ? note(
            'A busy or unreachable printer postpones a Docker switch. Check Live and remove old simulator entries.',
            'clock',
          )
        : '')
  }
  function download(filename, body, type) {
    const url = URL.createObjectURL(new Blob([body], { type }))
    const a = document.createElement('a')
    a.href = url
    a.download = filename
    document.body.appendChild(a)
    a.click()
    a.remove()
    setTimeout(() => URL.revokeObjectURL(url), 60000)
  }
  const eventDetails = (e) => [
    e.reason, e.route && `${e.route} · port ${e.port}`, e.status && `HTTP ${e.status}`,
    e.bytes != null ? `${e.bytes.toLocaleString()}${e.total ? ' / ' + e.total.toLocaleString() : ''} bytes`
      : e.total && `${e.total.toLocaleString()} bytes`,
    e.block && `${e.block / 1024} KiB blocks`, e.attempt > 1 && `attempt ${e.attempt}`,
    e.ms != null && `${e.ms} ms`, e.line && `line ${e.line}`, e.exit != null && `exit ${e.exit}`,
  ].filter(Boolean).join(' · ')

  async function bugLogs(_, button) {
    const { events, limit, version } = await api('system/logs')
    if (!button.isConnected) return
    const failed = events.filter((e) => e.result === 'Failed').length
    const rows = events.map((e) =>
      `<li><div class="row"><strong class="grow">${esc(e.stage)}</strong>
        <span class="pill ${e.result === 'OK' ? 'ready' : e.result === 'Failed' ? 'failed' : ''}">${esc(e.result)}</span></div>
        <small>${esc(new Date(e.at * 1000).toLocaleString())}${e.ref ? ' · #' + esc(e.ref) : ''}</small>
        <p>${esc(eventDetails(e))}</p></li>`,
    ).join('')
    sheet(
      'Bug logs',
      `<div class="version-card"><small>FORGESLICE ${esc(version)}</small>
       <h3>${events.length} events · ${failed} failed</h3>
       <p>Up to ${limit} recent events stay on this server. Reports exclude names, addresses, keys and G-code.</p></div>` +
      (events.length
        ? '<div class="row equal gap">' + btn('copy-logs', 'Copy report', 'copy', 'primary') +
          btn('save-logs', 'Save', 'download') + '</div><div id="copy-status" role="status"></div>'
        : note('No events yet. A transfer or error will appear here.')) +
      '<div class="row gap">' + btn('bug-logs', 'Refresh', 'refresh-cw', 'link') +
      (events.length ? btn('clear-logs', 'Clear logs', 'trash-2', 'link') : '') + '</div>' +
      `<ol id="bug-events">${rows}</ol>`,
    )
    $('#bug-events').report = 'ForgeSlice ' + version + ' · ' + new Date().toISOString() + '\n' +
      events.map((e) => {
        const { at, ...details } = e
        return new Date(at * 1000).toISOString() + ' ' + JSON.stringify(details)
      }).join('\n')
  }

  async function copyLogs() {
    const text = $('#bug-events').report
    const status = $('#copy-status')
    try {
      await navigator.clipboard.writeText(text)
      status.textContent = 'Report copied.'
    } catch {
      // A phone on plain LAN HTTP may not have clipboard access.
      status.innerHTML = '<label>Copy the selected report<textarea rows="4" readonly></textarea></label>'
      const field = $('textarea', status)
      field.value = text
      field.focus()
      field.select()
      if (document.execCommand?.('copy')) status.textContent = 'Report copied.'
    }
  }

  const money = (value) => '$' + value.toFixed(2)
  function estimate(id) {
    const job = find('jobs', id)
    const stats = job.metrics
    const copies = job.options.copies || 1
    const saved = getLS('rates', {})
    const control = (name, label, max = 100000, initial = 0) =>
      `<label>${label}<input type="number" inputmode="decimal" min="0" max="${max}" step="0.01" value="${esc(saved?.[name] ?? initial)}" name="${name}" required></label>`
    sheet(
      'Plate cost',
      `<div class="version-card estimate"><small>ESTIMATE · ${copies} ${copies === 1 ? 'COPY' : 'COPIES'}</small>
      <div class="row"><strong id="quote-total" class="grow"></strong><span id="unit-cost"></span></div>
      <small>${stats.grams} g · ${duration(stats.time_seconds)} · ${money(stats.cost)} material</small></div>
      <div id="price-fields" class="fields gap">
       ${control('machine', 'Machine $/hour') + control('labor', 'Labor $/hour') + control('minutes', 'Labor minutes', 10000) + control('extras', 'Other costs $') + control('waste', 'Material waste %', 100) + control('margin', 'Target margin %', 99)}
      </div>
      <div id="cost-lines"></div>
      <p>Machine time uses Orca’s estimate. Labor and extras apply once to the plate. Margin is a share of the suggested price. Taxes and shipping are excluded.</p>
      ${btn('save-price', 'Save estimate', 'download', 'wide primary') + btn('save-rates', 'Remember rates on this phone', 'save', 'wide')}`,
    )
    const fields = $('#price-fields')
    const calculate = () => {
      const values = {}
      let valid = true
      for (const el of fields.querySelectorAll('input')) {
        valid = valid && el.validity.valid && Number.isFinite(el.valueAsNumber)
        values[el.name] = el.valueAsNumber
      }
      for (const b of $('#sheet').querySelectorAll('button[data-action^="save-"]')) b.disabled = !valid
      if (!valid) {
        $('#quote-total').textContent = '—'
        $('#unit-cost').textContent = ''
        $('#cost-lines').textContent = 'Check the values above.'
        return
      }
      // Round each charge to the displayed cents before adding the margin.
      const cents = (n) => Math.round(n * 100 + 1e-8) / 100
      const material = cents(stats.cost * (1 + values.waste / 100))
      const machine = cents((stats.time_seconds * values.machine) / 3600)
      const labor = cents((values.minutes * values.labor) / 60)
      const total = cents(material + machine + labor + values.extras)
      const suggested = Math.ceil((total / (1 - values.margin / 100)) * 100 - 1e-8) / 100
      const rows = [
        ['Material with waste', money(material)],
        ['Machine time', money(machine)],
        ['Labor', money(labor)],
        ['Other', money(values.extras)],
        ['Plate cost', money(total)],
        ['Estimated profit', money(cents(suggested - total))],
        ['Suggested price', money(suggested)],
      ]
      const each = money(suggested / copies) + ' each'
      $('#quote-total').textContent = money(suggested)
      $('#unit-cost').textContent = each
      $('#cost-lines').innerHTML = pairs(rows)
      fields.values = values
      fields.export = [
        'ForgeSlice · Plate estimate',
        job.title,
        date(job.created),
        copies + ' × ' + (stats.effective?.filament || job.options.filament || 'PLA'),
        stats.grams + ' g · ' + duration(stats.time_seconds),
        ...rows.map((r) => r.join('  ')),
        each,
        'Target margin ' + values.margin + '%',
        'Estimate in USD. Excludes taxes and shipping.',
      ].join('\n')
    }
    fields.addEventListener('input', calculate)
    calculate()
  }
  return {
    system: health,
    'bug-logs': bugLogs,
    'copy-logs': copyLogs,
    'save-logs': () => download('ForgeSlice-bug-report.txt', $('#bug-events').report, 'text/plain'),
    'clear-logs': () => ui.confirmAction(
      'Clear bug logs?', 'Delete the local diagnostic events? Job and transfer history will stay intact.',
      'Clear logs', async () => {
        const heading = $('#sheet .sheethead')
        await api('system/logs', undefined, 'DELETE')
        if (heading.isConnected) await bugLogs('', heading)
      }, 'danger',
    ),
    'probe-printers': probe,
    'system-report': () =>
      download(
        'ForgeSlice-health.json',
        JSON.stringify($('#sheet .sheethead').report, null, 2),
        'application/json',
      ),
    estimate,
    'save-price': () => download('ForgeSlice-estimate.txt', $('#price-fields').export, 'text/plain'),
    'save-rates': () => {
      const { machine, labor, waste, margin } = $('#price-fields').values
      saveLS('rates', { machine, labor, waste, margin })
      ui.toast('Saved hourly rates, waste and margin')
    },
  }
}
