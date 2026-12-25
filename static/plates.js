// A printable slice and an editable project are distinct queue results.
import { jobPrints, resultLabel } from './results.js'

export function plates(ui) {
  const {
    api,
    $,
    esc,
    btn,
    i,
    size,
    note,
    toast,
    sheet,
    close,
    selectedDraft,
    settings,
    db,
    find,
    save,
    pairs,
    thumb,
    submit,
    date,
  } = ui
  let filters = 'all',
    term = ''
  const kind = (j) => j.kind === 'project'
  const working = (j) => ['queued', 'slicing'].includes(j.state)
  const source = () => selectedDraft()
  const picker = (m) =>
    m.format === '3MF'
      ? `<section class="panel pad choice"><div>${i('file-box')}<strong>3MF project</strong></div>
 <p>Start with geometry only or review supported print settings. Machine commands and plug-ins stay out of the mobile queue.</p>
 ${btn('review-controls', 'Compare settings', 'sliders-horizontal', 'wide', m.id)}</section>`
      : ''
  async function review(id) {
    const draft = source()
    const changes = await api('models/' + id + '/controls')
    if (draft !== source() || !$('#slice-form') || draft.model !== id) return
    const now = settings()
    const diff = Object.entries(changes).filter(([k, v]) => now[k] !== v)
    if (!diff.length) {
      sheet(
        'Project settings',
        note(
          Object.keys(changes).length
            ? 'The supported settings already match your plate.'
            : 'No compatible process settings found. Choose the print settings in Prepare.',
        ),
      )
      return
    }
    const rows = diff
      .map(
        ([k, v]) => `<label class="checkchange"><input type="checkbox" data-change="${esc(k)}" checked>
        <span>${esc(db().options[k].label)}<small>${esc(now[k])} → <strong>${esc(v)}</strong></small></span></label>`,
      )
      .join('')
    sheet(
      'Compare settings',
      `<p>Choose what to apply to this plate. Your nozzle, material, temperatures and printer macros stay unchanged.</p><div id="setting-list">${rows}</div>
       ${btn('use-controls', 'Apply selected settings', 'check', 'primary wide')}`,
    )
    const list = $('#setting-list')
    list.changes = changes
  }
  function useControls() {
    const list = $('#setting-list')
    const chosen = Object.fromEntries(
      [...list.querySelectorAll('input:checked')].map((el) => [
        el.dataset.change,
        list.changes[el.dataset.change],
      ]),
    )
    if (!Object.keys(chosen).length) throw Error('Choose at least one setting.')
    const { layer, nozzle } = { ...settings(), ...chosen }
    if (layer < +(nozzle * 0.2).toFixed(2) || layer > +(nozzle * 0.7).toFixed(2))
      throw Error(
        'Layer height is incompatible with this nozzle. Deselect it or choose the installed nozzle in Prepare.',
      )
    Object.assign(source().options, chosen)
    save()
    close()
    toast('Applied selected print settings')
  }
  function exportOffer() {
    const form = $('#slice-form')
    if (!form.reportValidity()) return
    const opt = settings()
    const draft = source()
    sheet(
      'Editable Orca project',
      `<div class="version-card"><small>3MF EXPORT</small><h3>${esc(find('models', draft.model).title)}</h3>
    ${pairs([
      ['Material', opt.filament],
      ['Nozzle', opt.nozzle + ' mm'],
      ['Layer height', opt.layer + ' mm'],
      ['Copies', opt.copies],
    ])}</div>
    <p>Save this plate and its SimpleAF settings for OrcaSlicer. Download it to your phone or copy it to the Orca desktop. No print will start.</p>
    ${btn('create-project', 'Build 3MF', 'file-box', 'wide primary')}`,
    )
  }
  function projectCard(j, del, retry) {
    const e = j.metrics.effective
    const folder = db().updates.studio
    return `<section class="project-review">
    <div class="project-cover">
      ${thumb(j)}<div class="grow"><span class="eyebrow">EDITABLE 3MF</span>
      <h2>Project ready</h2><small>${size(j.metrics.bytes)} · OrcaSlicer ${esc(j.orca_version)}</small></div>
    </div>
    <div class="row equal gap">
       <a class="button primary" href="/api/jobs/${j.id}/project" download>${i('download')} Save 3MF</a>
       ${btn(folder ? 'copy-project' : 'studio', folder ? 'To desktop' : 'Desktop status', 'monitor', '', j.id)}
    </div>
    <div class="panel pad"><h2>Project details</h2>
      ${pairs([
        ['Printer', find('machines', j.machine)?.name || j.machine],
        ['Material', e.filament],
        ['Nozzle', e.nozzle + ' mm'],
        ['Layer', e.layer + ' mm'],
        ['Infill', e.infill + '%'],
        ['Copies', e.copies],
        ['Dimensions', j.metrics.dimensions.map((n) => +n.toFixed(1)).join(' × ') + ' mm'],
      ])}
      </div>
      <p>Open this project in Orca to edit it or use a desktop plug-in. Return to Prepare to slice for the printer.</p>
      <div class="row gap">${retry}${del}</div>
    </section>`
  }
  async function copyProject(id) {
    const path = location.hash
    const result = await api('jobs/' + id + '/desktop', {})
    if (path !== location.hash) return
    sheet(
      'Copied to Orca desktop',
      `<p>In Orca, choose File → Open. Enter this path or use the folder button in the desktop toolbar.</p>
       <pre class="setup-line">/exchange/${esc(result.name)}</pre>
       ${btn('visit-project', 'Open desktop', 'monitor', 'wide primary', result.name)}`,
    )
  }
  function controls() {
    return `<div class="searchbar">${i('search')}<input type="search" id="job-search" value="${esc(term)}" placeholder="Find a job or material" aria-label="Search jobs"></div>
   <div class="rail" id="job-tabs">${[
     ['all', 'All'],
     ['active', 'In progress'],
     ['ready', 'Ready to print'],
     ['printed', 'Printed'],
     ['project', '3MF projects'],
     ['issues', 'Stopped'],
   ]
     .map(([key, label]) =>
       btn(
         'job-filter',
         label,
         '',
         'chip' + (filters === key ? ' selected' : ''),
         key,
         'aria-pressed="' + (filters === key) + '"',
       ),
     )
     .join('')}</div>`
  }
  function filtered(jobs) {
    const q = term.toLowerCase().trim()
    if (!q && filters === 'all') return jobs
    return jobs.filter(
      (j) =>
        (filters === 'all' ||
          (filters === 'active' && working(j)) ||
          (filters === 'ready' && !kind(j) && j.state === 'ready') ||
          (filters === 'printed' && jobPrints(j).some((p) => p.status === 'finished')) ||
          (filters === 'project' && kind(j)) ||
          (filters === 'issues' && ['failed', 'cancelled'].includes(j.state))) &&
        [
          j.title,
          find('machines', j.machine)?.name,
          j.metrics?.effective?.filament || j.options.filament || 'PLA',
          j.orca_version,
          ...j.history.map((h) => h.name),
          ...jobPrints(j).map(resultLabel),
        ]
          .join(' ')
          .toLowerCase()
          .includes(q),
    )
  }
  function recent() {
    const d = source()
    const m = d && find('models', d.model)
    const job = db().jobs.find(working) || db().jobs.find((j) => j.state === 'ready')
    if (!m && !job) return ''
    return `<div class="headline minor"><h2>Pick up where you left off</h2></div><div class="panel continue">
     ${m ? btn('prepare', thumb(m) + '<span class="grow"><small>Current plate</small><strong class="truncate">' + esc(m.title) + '</strong></span>' + i('chevron-right'), '', 'listbtn') : ''}
     ${job ? btn('job', i(kind(job) ? 'file-box' : 'layers') + '<span class="grow"><small>' + esc(kind(job) ? '3MF project' : 'Print job') + ' · ' + date(job.created) + '</small><strong class="truncate">' + esc(job.title) + '</strong></span>' + i('chevron-right'), '', 'listbtn', job.id) : ''}
   </div>`
  }
  return {
    picker,
    projectCard,
    controls,
    filtered,
    recent,
    reset() {
      filters = 'all'
      term = ''
    },
    query(q) {
      term = q
      ui.redraw()
    },
    actions: {
      'review-controls': review,
      'use-controls': useControls,
      'export-project': exportOffer,
      'create-project': () => submit('project'),
      'copy-project': copyProject,
      'job-filter': (v) => {
        filters = v
        for (const button of $('#job-tabs').querySelectorAll('button')) {
          button.classList.toggle('selected', button.dataset.v === v)
          button.setAttribute('aria-pressed', button.dataset.v === v)
        }
        ui.redraw()
      },
      'clear-jobs': () => {
        term = ''
        filters = 'all'
        ui.renderJobs()
      },
    },
  }
}
