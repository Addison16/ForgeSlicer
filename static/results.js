// Outcomes of sent jobs, as recorded by the printer.
const LABELS = { printing: 'Printing', finished: 'Finished', cancelled: 'Cancelled', failed: 'Failed' }

export const resultLabel = (p) => LABELS[p.status]
const settled = (p) => p.status !== 'printing'
const plural = (n, noun) => n + ' ' + noun + (n === 1 ? '' : 's')

/** Prints of one job, newest first, with the transfer each belongs to. */
export const jobPrints = (j) =>
  j.history
    .flatMap((h) => (h.prints || []).map((p) => ({ ...p, printer: h.printer, name: h.name })))
    .sort((a, b) => b.started - a.started)

/** Weight from the measured length, using the ratio from this job's slice. */
export const printGrams = (j, p) =>
  j.metrics?.filament_mm > 0 ? (p.filament_mm * j.metrics.grams) / j.metrics.filament_mm : null

/** Measured weight for one transfer, or null until every print of it has ended. */
export function transferGrams(j, h) {
  const prints = h.prints || []
  if (!prints.length || !prints.every(settled)) return null
  const grams = prints.reduce((sum, p) => sum + printGrams(j, p), 0)
  return grams >= 0.001 ? +grams.toFixed(3) : null
}

/** Totals by material across every saved job. A running print is not counted. */
export function totals(jobs) {
  const rows = new Map()
  for (const j of jobs) {
    if (!j.metrics || j.kind === 'project') continue
    const material = j.metrics.effective?.filament || j.options.filament || 'PLA'
    for (const p of jobPrints(j).filter(settled)) {
      const row = rows.get(material) || {
        material, finished: 0, cancelled: 0, failed: 0, count: 0, grams: 0, seconds: 0, actual: 0, planned: 0,
      }
      row[p.status]++
      row.count++
      row.grams += printGrams(j, p) || 0
      row.seconds += p.seconds
      if (p.status === 'finished') {
        row.actual += p.seconds
        row.planned += j.metrics.time_seconds
      }
      rows.set(material, row)
    }
  }
  return [...rows.values()].sort((a, b) => b.count - a.count)
}

export function printResults(ui) {
  const { $, esc, btn, i, note, pairs, date, duration, fmt, sheet, db, find } = ui

  function row(j, p) {
    const grams = printGrams(j, p)
    // A deleted printer can no longer report how a running print ended.
    const lost = !settled(p) && !find('printers', p.printer)
    const label = lost ? 'Unknown' : resultLabel(p)
    return `<div class="print-result"><div class="headline minor"><span>${esc(date(p.started))}<small>${esc(p.name)}</small></span>
      <span class="pill ${lost ? '' : p.status === 'finished' ? 'complete' : esc(p.status)}">${label}</span></div>
      ${pairs([
        ['Print time', duration(p.seconds) + (p.status === 'finished' ? ' · estimated ' + duration(j.metrics.time_seconds) : '')],
        ['With heating and pauses', duration(p.total_seconds)],
        ['Filament used', (grams == null ? '' : fmt(grams) + ' g · ') + fmt(p.filament_mm / 1000) + ' m'],
      ])}</div>`
  }
  function panel(j) {
    const prints = jobPrints(j)
    if (!prints.length)
      return j.history.some((h) => ['started', 'start unconfirmed'].includes(h.state))
        ? note('No result yet. It appears here once the printer’s Moonraker history is available.', 'clock')
        : ''
    const [latest, ...older] = prints
    return `<section class="panel pad"><div class="headline minor"><h2>Print results</h2><small>${plural(prints.length, 'print')}</small></div>
      ${row(j, latest)}
      ${older.length ? `<details><summary>Earlier prints${i('chevron-down', 18)}</summary>${older.map((p) => row(j, p)).join('')}</details>` : ''}
    </section>`
  }
  let shown = ''
  /** Update only this panel, leaving the layer preview and any open form alone. */
  function draw(j) {
    const spot = $('#print-results')
    if (!spot || !j) return
    const html = panel(j)
    if (spot.childNodes.length && shown === html) return
    const open = $('details', spot)?.open
    spot.innerHTML = shown = html
    if (open && $('details', spot)) $('details', spot).open = true
    const button = $('[data-action="transfer"][data-v="start"] span')
    if (button) button.textContent = jobPrints(j).length ? 'Print again' : 'Print'
  }
  function summary() {
    const rows = totals(db().jobs)
    sheet(
      'Print results',
      rows.length
        ? rows
            .map((r) => {
              const drift = r.planned ? Math.round((r.actual / r.planned - 1) * 100) : null
              return `<section class="panel pad" data-material="${esc(r.material)}"><div class="headline minor"><h2>${esc(r.material)}</h2><strong>${Math.round((r.finished / r.count) * 100)}% finished</strong></div>
              ${pairs([
                ['Prints', r.count],
                ['Finished', r.finished],
                ['Cancelled', r.cancelled],
                ['Failed', r.failed],
                ['Filament used', fmt(r.grams) + ' g'],
                ['Time printing', duration(r.seconds)],
                ...(drift == null
                  ? []
                  : [['Compared with estimates', drift ? Math.abs(drift) + '% ' + (drift > 0 ? 'longer' : 'shorter') : 'On time']]),
              ])}</section>`
            })
            .join('') +
            '<p>Finished means the printer reached the end of the file. It can’t judge the quality of the part. Deleting a job removes its results.</p>'
        : '<p>Results appear after a print sent from ForgeSlice ends.</p>' + btn('close', 'Close', '', 'wide'),
    )
  }
  return { draw, actions: { 'print-totals': summary } }
}
