import { printMonitor } from './monitor.js'
import { makerLink } from './plugin-guide.js'
import { printerConsole } from './console.js'
import { bambuPrinters, isBambu } from './bambu-printer.js'
import { printCodeUI } from './print-code.js'
import { manyfoldBrowser } from './manyfold.js'
import { catalogConnections } from './connections.js'
import { featuredModels } from './featured.js'
import { operations } from './operations.js'
import { progressPanel, uploadForm, watchTransfer } from './transfer-progress.js'
import { plates } from './plates.js'
import { workshop } from './workshop.js'
import { mountModel, mountLayer } from './viewer.js'
import { createNexprint, nexModel } from './nexprint.js'

// The callback page first drops its single-use query. Finish using the same
// authenticated POST as the phone flow, keeping the workshop cookie Strict.
const planReturn = location.pathname === '/auth/callback' ? location.href : ''
if (planReturn) history.replaceState(null, '', '/#settings')

const $ = (s, el = document) => el.querySelector(s)
const $$ = (s, el = document) => [...el.querySelectorAll(s)]
const page = $('#page'),
  modal = $('#sheet'),
  nav = $('nav'),
  header = $('header')
const esc = (v) =>
  String(v ?? '').replace(
    /[&<>"']/g,
    (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' })[c],
  )
const safeUrl = (v) => (/^https?:\/\//i.test(v) || /^\/(?:api|static)\//.test(v) ? esc(v) : '')
const i = (name, size = 20) =>
  `<svg class="ic" width="${size}" height="${size}" aria-hidden="true"><use href="/static/icons.svg#${name}"/></svg>`
const btn = (action, label, glyph = '', cls = '', val = '', attrs = '') =>
  `<button type="button" class="${cls}" data-action="${action}" data-v="${esc(val)}" ${attrs}>${glyph ? i(glyph) : ''}${label}</button>`
const ib = (action, glyph, label, val = '', cls = 'icon') =>
  btn(action, '', glyph, cls, val, `aria-label="${esc(label)}" title="${esc(label)}"`)
const opt = (value, label, selected) =>
  `<option value="${esc(value)}" ${String(value) === String(selected) ? 'selected' : ''}>${esc(label)}</option>`
const fmt = (n) => (Number.isFinite(n) ? +n.toFixed(2) : '–')
const dimensions = (d) => d?.map(fmt).join(' × ') + ' mm'
const size = (n) => (n >= 1048576 ? fmt(n / 1048576) + ' MB' : n ? Math.ceil(n / 1024) + ' KB' : '')
const duration = (sec) =>
  sec == null
    ? '–'
    : sec >= 3600
      ? `${Math.floor(sec / 3600)}h ${Math.floor((sec % 3600) / 60)}m`
      : sec >= 60
        ? Math.round(sec / 60) + 'm'
        : Math.round(sec) + 's'
const dateFormat = new Intl.DateTimeFormat(undefined, {
  month: 'short',
  day: 'numeric',
  hour: 'numeric',
  minute: '2-digit',
})
const date = (t) => dateFormat.format(new Date(t * 1000))
const params = (obj) => new URLSearchParams(obj).toString()
const logo = `<img src="/static/mark.svg" width="32" height="32" alt="">Forge<span>Slice</span>`
const spinner = `<span class="spinner" aria-label="Loading"></span>`
const tabs = [
  ['discover', 'compass', 'Discover'],
  ['library', 'library', 'Library'],
  ['prepare', 'layers', 'Prepare'],
  ['jobs', 'history', 'Jobs'],
  ['live', 'radio', 'Live'],
]
const getLS = (k, fallback = '') => {
  try {
    return JSON.parse(localStorage.getItem('forge.' + k)) ?? fallback
  } catch {
    return fallback
  }
}
const saveLS = (k, v) => {
  try {
    localStorage.setItem('forge.' + k, JSON.stringify(v))
  } catch {}
}
let db,
  route = '',
  routeId = '',
  userFilter = 'all',
  category = '',
  localQ = '',
  query = '',
  source = 'all',
  searchPage = 1,
  entries = [],
  savedSearch = null
let selected = getLS('printer'),
  draft = getLS('draft', null),
  viewer,
  layerView,
  status,
  liveStream = true,
  layerSeq = 0
let toastTimer,
  answer,
  activeRemote,
  currentLayer = 0,
  lastSense = 0,
  searchSeq = 0,
  pageCycle = 0,
  busy = false
const find = (name, id) => db[name].find((x) => x.id === id)
const printer = () => find('printers', selected)
const machine = (id) => find('machines', id) || db.machines[0]
const deviceName = (p) => (isBambu(p) ? p.model : machine(p.machine).name + ' · SimpleAF')
// Prepare slices for SimpleAF machines only. Bambu prints go through Orca desktop.
const slicerPrinters = () => db.printers.filter((p) => !isBambu(p))
const defaults = () => Object.fromEntries(Object.entries(db.options).map(([k, v]) => [k, v.default]))
const dOptions = () => ({ ...defaults(), ...draft.options })
const navTo = (path) => {
  if (location.hash === '#' + path) render()
  else location.hash = path
}
const title = (text, side = '') => `<div class="headline"><h1>${esc(text)}</h1>${side}</div>`
const note = (text, glyph = 'info', cls = '') =>
  `<div class="note ${cls}">${i(glyph, 18)}<div>${text}</div></div>`
const empty = (glyph, text, sub, actions = '') =>
  `<section class="empty">${i(glyph, 38)}<h2>${text}</h2><p>${sub}</p><div class="row center">${actions}</div></section>`
const uploadBtn = (label = 'Upload file', cls = 'primary') => btn('upload', label, 'upload', cls)
const formBtn = (label, icon = 'check') =>
  `<button type="submit" class="primary wide">${i(icon)}${label}</button>`
const statusLabel = (s) =>
  ({
    standby: 'Ready',
    complete: 'Complete',
    printing: 'Printing',
    paused: 'Paused',
    offline: 'Offline',
    error: 'Error',
    shutdown: 'Shutdown',
    busy: 'Busy',
    startup: 'Starting',
    cancelled: 'Cancelled',
  })[s] || 'Connecting'
const link = (url, label) =>
  safeUrl(url)
    ? `<a class="link" href="${safeUrl(url)}" target="_blank" rel="noopener noreferrer">${esc(label)} ${i('arrow-up-right', 16)}</a>`
    : ''
function toast(text, error = false) {
  clearTimeout(toastTimer)
  const t = $('#toast')
  t.className = 'show' + (error ? ' err' : '')
  t.innerHTML = i(error ? 'circle-alert' : 'circle-check') + `<span>${esc(text)}</span>`
  toastTimer = setTimeout(() => (t.className = ''), error ? 6500 : 3100)
}
function report(e) {
  if (e?.status === 401) {
    login()
    return
  }
  const msg = e?.message || String(e)
  if (modal.open) {
    const problem = $('.problem', modal)
    if (problem) {
      problem.innerHTML = note(esc(msg), 'triangle-alert', 'warn')
      problem.scrollIntoView({ block: 'nearest' })
      return
    }
  }
  toast(msg, true)
}
async function api(path, body, method, signal, onUpload) {
  const options = {
    method: method || (body === undefined ? 'GET' : 'POST'),
    signal,
    headers: { 'X-ForgeSlice': '1' },
    cache: 'no-store',
  }
  if (body instanceof FormData) options.body = body
  else if (body !== undefined) {
    options.headers['Content-Type'] = 'application/json'
    options.body = JSON.stringify(body)
  }
  let res
  try {
    res = onUpload
      ? await uploadForm('/api/' + path, options, onUpload)
      : await fetch('/api/' + path, options)
  } catch {
    throw Error('Server unreachable. Check Wi-Fi or your VPN, then check job status before resending.')
  }
  if (res.ok && res.headers.get('content-type') === 'application/octet-stream') return res.arrayBuffer()
  const result = await res.json().catch(() => null)
  if (!res.ok) {
    const detail = result?.detail
    const msg = Array.isArray(detail)
      ? detail.map((x) => x.loc.slice(1).join(' ') + ' ' + x.msg).join(' · ')
      : detail
    throw Object.assign(Error(msg || `Server error (${res.status}). Please retry.`), { status: res.status })
  }
  return result
}
function phoneError(reason, detail = {}) {
  if (db) api('system/logs', { reason, ...detail }).catch(() => {})
}
let scriptErrors = 0
window.addEventListener('error', (e) => {
  if (e.filename?.startsWith(location.origin + '/static/') && scriptErrors++ < 5)
    phoneError('Script error', { line: e.lineno })
})
async function refresh() {
  db = await api('state')
  if (!printer()) selected = db.printers[0]?.id || ''
}
function close() {
  modal.close()
  modal.replaceChildren()
  answer = null
}
function sheet(heading, content) {
  modal.innerHTML = `<div class="handle"></div><div class="sheethead"><h2>${esc(heading)}</h2>${ib('close', 'x', 'Close')}</div>${content}<div class="problem" role="alert"></div>`
  if (!modal.open) modal.showModal()
  modal.scrollTop = 0
}
function confirmAction(heading, text, ok, fn, cls = 'primary') {
  sheet(
    heading,
    `<p>${esc(text)}</p><div class="row equal">${btn('close', 'Go back') + btn('confirm', ok, '', cls)}</div>`,
  )
  answer = fn
}
async function task(button, fn) {
  if (button?.disabled) return
  if (button) {
    button.disabled = true
    button.classList.add('loading')
  }
  try {
    await fn()
  } catch (e) {
    report(e)
  } finally {
    if (button) {
      button.disabled = false
      button.classList.remove('loading')
    }
  }
}
const workshopUser = '<input type="hidden" autocomplete="username" value="ForgeSlice">'
function passwordField(name, label, fresh = false) {
  return `<div class="password-field">
    <label for="auth-${name}">${label}</label>
    <div><input id="auth-${name}" type="password" name="${name}" autocomplete="${fresh ? 'new-password' : 'current-password'}" autocapitalize="none" spellcheck="false" ${fresh ? 'minlength="12" maxlength="512"' : ''} required>
    ${ib('reveal-password', 'eye', 'Show password', name, 'icon plain')}</div></div>`
}
const passwordPair = (name) =>
  passwordField(name, 'New password', true) + passwordField('confirm_password', 'Confirm password', true)
const resetHelp = `<p>In Unraid, open the ForgeSlice web container’s <strong>Console</strong> and run <code>python -m app.password</code>. Choose a new password there, then refresh this page.</p>`
const managedHelp = `<p>Your server sets this password. Edit <code>FORGESLICE_PASSWORD</code> in your web container’s settings and apply the change.</p>`
function passwordButton() {
  const [text, hint] = db.password_mode === 'legacy'
    ? ['Set password', 'Replace your sign-in key on all devices']
    : db.password_mode === 'managed'
      ? ['Workshop password', 'Managed in Docker']
      : ['Change password', 'Use one password across your browsers']
  return `<section class="panel workshop-password">${btn('password', `<span class="grow">${text}<small>${hint}</small></span>${i('chevron-right', 16)}`, 'lock-keyhole', 'listbtn')}</section>`
}
function passwordSheet() {
  if (db.password_mode === 'managed') return sheet('Workshop password', managedHelp)
  const change = db.password_mode === 'password'
  sheet(change ? 'Change password' : 'Set password',
    `<form id="password-form" method="post">${workshopUser}
    <p>${change ? 'Use a new password with at least 12 characters.' : 'Choose at least 12 characters. This replaces your sign-in key on every device.'}</p>
    ${change ? passwordField('current_password', 'Current password') : ''}
    ${passwordPair('new_password')}
    <p class="annotation">You’ll stay signed in here. Other browsers will sign out.</p>
    ${formBtn('Save password', 'lock-keyhole')}</form>`)
}
function checkPair(value, confirmation) {
  if (value !== confirmation) throw Error('Passwords don’t match. Please enter them again.')
}
async function login() {
  clean()
  db = null
  if (modal.open) close()
  header.innerHTML = nav.innerHTML = ''
  document.body.className = 'login'
  const cycle = pageCycle
  let mode
  try {
    mode = (await api('login')).mode
  } catch (e) {
    if (cycle === pageCycle) page.innerHTML = empty('wifi-off', 'Server unavailable', esc(e.message), btn('refresh', 'Retry', 'refresh-cw'))
    return
  }
  if (cycle !== pageCycle) return
  const setup = mode === 'setup'
  const legacy = mode === 'legacy'
  const help = mode === 'managed' ? managedHelp : resetHelp
  page.innerHTML = `<form id="login" method="post" class="signin${setup ? ' first-run' : ''}">
    <div class="brand">${logo}</div>${workshopUser}
    <div class="still"><img src="/static/gallery/hero.webp" alt=""></div>
    ${setup ? `<h1>Set your password</h1>
      <p>Use the one-time code from your server, then choose at least 12 characters.</p>
      <label>Setup code<input name="setup_code" inputmode="numeric" autocomplete="one-time-code" placeholder="10 digits" pattern="[0-9]{10}" required></label>
      ${passwordPair('password')}
      ${formBtn('Save and sign in', 'arrow-right')}
      <details><summary>Where’s my setup code?</summary><p>In Unraid, open the ForgeSlice web container’s <strong>Console</strong> and run <code>cat /data/setup-code</code>. You only need it once.</p></details>` :
    `<h1>Open your workshop</h1>
    <p>${legacy ? 'Sign in once with your existing key, then choose your own password.' : 'Sign in with your workshop password.'}</p>
    ${passwordField('password', legacy ? 'Existing sign-in key' : 'Password')}
    ${formBtn('Sign in', 'arrow-right')}
    <details><summary>${legacy ? 'Don’t have your key?' : 'Forgot password?'}</summary>${help}</details>`}
    </form>`
}
function clean() {
  consoleView.unmount()
  manyfold.unmount()
  studio.unmount()
  nex.unmount()
  viewer?.dispose()
  viewer = null
  clearTimeout(layerTimer)
  layerRequest?.abort()
  stackRequest?.abort()
  layerView?.dispose()
  layerView = null
  layerSeq++
  searchSeq++
  pageCycle++
  const cam = $('#camera')
  if (cam) {
    cam.onerror = null
    cam.removeAttribute('src')
  }
}
function chrome() {
  document.body.className = route
  if (route !== 'desktop') document.body.classList.add('app-shell')
  header.innerHTML = `<div class="top"><a href="#discover" class="brand">${logo}</a>
  <div class="row">${btn('pick-printer', `<span class="dot"></span><span class="truncate">${esc(printer()?.name || 'Add printer')}</span>${i('chevron-down', 14)}`, '', 'printerpick')}
  ${ib('settings', 'settings', 'Settings', '', 'icon plain')}</div></div>`
  header.insertAdjacentHTML('beforeend', '<div id="ai-alerts" role="alert"></div>')
  monitor.poll(true)
  nav.innerHTML = tabs
    .map(
      ([id, icon, label]) =>
        `<a href="#${id}" ${(route === 'review' ? 'jobs' : route) === id ? 'aria-current="page"' : ''}>${i(icon, 23)}${label}${id === 'jobs' ? '<b id="qbadge"></b>' : ''}</a>`,
    )
    .join('')
  if(db.updates.newer) $('button[data-action="settings"]').classList.add('has-update')
  statusDot()
  badge()
}
function badge() {
  const el = $('#qbadge')
  if (!el) return
  const count = db.jobs.filter((j) => ['slicing', 'queued'].includes(j.state)).length
  const label = count ? String(count) : ''
  if (el.textContent !== label) el.textContent = label
}
function pageScroller() {
  return page.scrollHeight > page.clientHeight ? page : document.scrollingElement
}
function scrollToTop() {
  page.scrollTop = 0
  window.scrollTo({ top: 0, behavior: 'instant' })
}
function render() {
  if (!db) return
  clean()
  close()
  ;[route, routeId] = location.hash.slice(1).split('/')
  if (![...tabs.map((t) => t[0]), 'review', 'settings', 'desktop'].includes(route)) route = 'discover'
  chrome()
  scrollToTop()
  ;({ discover, library, prepare, jobs, review, live, settings, desktop: studio.desktop })[route]()
}
function thumb(m) {
  const url = safeUrl(m.image)
  return `<div class="thumbnail">${i('box', 36)}${url ? `<img src="${url}" alt="" loading="lazy" referrerpolicy="no-referrer">` : ''}</div>`
}
document.addEventListener(
  'error',
  (event) => {
    if (event.target.matches?.('.thumbnail img')) event.target.remove()
  },
  true,
)
function cards(items, type, offset = 0) {
  return items
    .map((m, j) => {
      const saved =
        type === 'local'
          ? m
          : db.models.find(
              (x) => x.provider === (type === 'sample' ? 'sample' : m.provider) && x.source_id === m.id,
            )
      const sourceName =
        type === 'sample' ? m.category : type === 'local' ? m.format : find('providers', m.provider)?.name
      return `<article class="tile"><button class="tilebody" data-action="${type}" data-v="${esc(type === 'remote' ? offset + j : m.id)}">${thumb(m)}<span class="tilename">${esc(m.title)}</span><span class="tilemeta">${esc(sourceName || 'Model')}${type === 'local' ? ' · ' + size(m.size) : type === 'remote' ? (m.creator ? ' · ' + esc(m.creator) : '') : ' · STL'}</span></button>
    ${type !== 'remote' ? ib('favorite', 'heart', saved?.favorite ? 'Remove favorite' : 'Save favorite', saved?.id || 'sample:' + m.id, 'favorite' + (saved?.favorite ? ' loved' : '')) : ''}</article>`
    })
    .join('')
}
function discover() {
  if (routeId === 'featured') return featured.gallery()
  if (routeId === 'nexprint') {
    nex.mount(db.nexprint_inbox)
    return
  }
  page.innerHTML =
    title('Discover', uploadBtn('Import', 'subtle compact')) +
    (db.password_mode === 'legacy' ? passwordButton() : '') +
    `<form class="searchbar" id="search">${i('search', 22)}<input type="search" name="term" value="${esc(query)}" placeholder="Search models or paste a link" aria-label="Search models or paste a link"><button aria-label="Search" type="submit">${i('arrow-right')}</button></form><div id="sources" class="rail"></div><div id="results"></div>`
  sourcesBar()
  if (query) doSearch(false)
  else homePicks()
}
function sourcesBar() {
  $('#sources').innerHTML = [
    { id: 'all', name: 'All sites', enabled: true },
    { id: 'maker', name: 'MakerWorld' },
    ...db.providers,
  ]
    .map((s) => {
      if (s.id === 'maker') return btn('plugin-help', s.name, 'box', 'chip', s.id)
      return btn(
        'source',
        esc(s.name),
        s.browser ? 'arrow-up-right' : s.enabled ? (s.id === 'all' ? 'globe' : '') : 'lock-keyhole',
        'chip' + (source === s.id ? ' selected' : ''),
        s.id,
      )
    })
    .join('')
}
function homePicks() {
  if (source === 'manyfold') {
    $('#results').innerHTML = empty('library', 'Your Manyfold library', 'Browse all models or enter a name above.', btn('mf-browse', 'Browse Manyfold', 'library', 'primary'))
    return
  }
  const items = db.samples
    .filter((m) => m.id !== 'helix')
    .sort(
      (a, b) =>
        ['arc', 'orbit', 'comb', 'loft', 'axis'].indexOf(a.id) -
        ['arc', 'orbit', 'comb', 'loft', 'axis'].indexOf(b.id),
    )
  $('#results').innerHTML =
    plateTools.recent() + `<div id="discover-featured"></div><button class="hero" data-action="sample" data-v="helix"><div class="pitch"><div class="eyebrow">${i('layers', 14)} FORGESLICE ORIGINAL</div><h2>Helix Planter</h2><p>Spiral flutes, one seamless print.</p><span class="herocta">View model ${i('arrow-right', 16)}</span></div><img src="/static/gallery/hero.webp" alt=""></button>
  <div class="headline minor"><h2>Starter collection</h2>${btn('collection', 'View all', 'chevron-right', 'link reverse')}</div>
  <div class="grid">${cards(items, 'sample')}</div>`
  featured.mount(source)
}
async function doSearch(force = true, retry = false) {
  const token = ++searchSeq
  const area = $('#results')
  if (!query) {
    homePicks()
    return
  }
  if (/^https?:\/\//i.test(query)) {
    const maker = makerLink(query)
    if (maker) {
      query = ''
      homePicks()
      return studio.showPlugins('maker', maker)
    }
    if (nexModel(query)) {
      nex.open(query)
      query = ''
      return
    }
    homePicks()
    const url = query
    query = ''
    $('#search input').value = ''
    sheet('Open model', spinner)
    try {
      const m = await api('detail?' + params({ url }))
      if (token === searchSeq && modal.open) remoteDetail(m)
    } catch (e) {
      if (modal.open) unsupported(e, url)
    }
    return
  }
  const key = JSON.stringify([source, query, searchPage])
  const list = db.providers.filter((p) => p.enabled && !p.browser && (source === 'all' || source === p.id))
  const previous = !force && savedSearch?.key === key ? savedSearch : null
  const waiting = new Set(
    list.filter((p) => !previous || (retry && previous.messages[p.id])).map((p) => p.id),
  )
  const messages = previous && !retry ? { ...previous.messages } : {}
  entries = previous ? [...previous.results] : []
  const showLocal = source === 'all' && searchPage === 1
  const saved = showLocal ? db.models.filter((m) => libraryMatch(m, query)) : []
  const matches = showLocal
    ? db.samples.filter(
        (m) =>
          (m.title + ' ' + m.category).toLowerCase().includes(query.toLowerCase()) &&
          !saved.some((x) => x.provider === 'sample' && x.source_id === m.id),
      )
    : []
  // Keep touch targets in place while independent sites finish. Only append new cards.
  area.innerHTML =
    (source === 'all' ? btn('nex-search', 'Search Nexprint for “' + esc(query) + '”', 'arrow-up-right', 'nex-more') : '') +
    (saved.length
      ? `<div class="headline minor"><h2>In your library</h2>${btn('library-search', 'View all (' + saved.length + ')', 'chevron-right', 'link reverse')}</div>
         <div class="grid">${cards(saved.slice(0, 4), 'local')}</div>`
      : '') +
    `<div class="headline minor"><h2 id="hit-count" aria-live="polite"></h2>${btn('clear', 'Clear search', 'x', 'link')}</div>
     <div class="grid" id="hit-grid">${cards(matches, 'sample') + cards(entries, 'remote')}</div>
     <div id="search-status"></div>`
  const status = $('#search-status', area)
  function paint() {
    const count = entries.length + matches.length
    $('#hit-count', area).textContent =
      count + (saved.length ? ' more' : '') + (count === 1 ? ' result' : ' results')
    if (waiting.size) {
      const names = list.filter((p) => waiting.has(p.id)).map((p) => p.name)
      status.innerHTML = `<p class="muted">Searching ${esc(names.join(', '))}…</p>`
      return
    }
    const errors = Object.values(messages)
    const unavailable = errors.length > 0 && errors.length === list.length
    const detail = errors.map((m) => note(esc(m), 'info')).join('')
    status.innerHTML =
      (!count && !saved.length && !unavailable
        ? empty('search', 'No matching models', 'Try a shorter search or another source.')
        : '') +
      (errors.length
        ? `<section class="panel pad gap"><h3>${unavailable ? 'Catalogs unavailable' : 'Some sites did not respond'}</h3>
           <details><summary>Show details</summary>${detail}</details>
           ${btn('retry-search', 'Retry unavailable sites', 'refresh-cw', 'wide gap')}</section>`
        : '') +
      `<div class="row center pager">${searchPage > 1 ? btn('prev', 'Previous', 'chevron-left') : ''}${entries.length ? btn('next', 'Next page', 'chevron-right', 'reverse') : ''}</div>`
    savedSearch = { key, results: [...entries], messages }
  }
  paint()
  await Promise.all(
    list.filter((p) => waiting.has(p.id)).map(async (s) => {
      try {
        const hits = await api('search?' + params({ provider: s.id, q: query, page: searchPage }))
        if (token !== searchSeq) return
        const grid = $('#hit-grid', area)
        grid.insertAdjacentHTML('beforeend', cards(hits, 'remote', entries.length))
        entries.push(...hits)
      } catch (e) {
        if (token !== searchSeq) return
        if (e.status === 401) return login()
        messages[s.id] = s.name + ' · ' + e.message
      }
      waiting.delete(s.id)
      paint()
    }),
  )
}
function libraryMatch(m, term) {
  return [m.title, m.notes, m.category, m.creator, m.original, m.license]
    .join(' ')
    .toLowerCase()
    .includes(term.toLowerCase())
}
function unsupported(error, url) {
  sheet(
    'Import from Files',
    note(esc(error.message), 'info') +
      `<p>Open the site, save the STL or 3MF to Files, then import it here.</p>${link(url, 'Open original')}${uploadBtn('Choose a file', 'primary wide')}`,
  )
}
async function openRemote(m) {
  if (!m) return
  sheet(m.title, spinner)
  const heading = $('.sheethead', modal)
  try {
    const detail = await api('detail?' + params({ provider: m.provider, model_id: m.id, ...(m.scope ? {scope: m.scope} : {}) }))
    if (m.scope) Object.assign(detail, {scope: m.scope, image: m.image})
    if (modal.open && heading.isConnected) remoteDetail(detail)
  } catch (e) {
    if (modal.open && heading.isConnected) unsupported(e, m.url)
  }
}
function remoteDetail(m) {
  activeRemote = m
  sheet(
    m.title,
    `<div class="media">${thumb(m)}</div><div class="headline minor"><strong>${esc(m.creator || find('providers', m.provider)?.name)}</strong>${link(m.url, 'Original')}</div>
    ${m.description ? `<p>${esc(m.description)}</p>` : ''}<p>${esc(m.license || 'Review usage rights on the original site.')}</p>
    ${m.files.length ? `<h3>Choose a file</h3>${m.files.map((f, n) => btn('take-file', `<span class="grow">${esc(f.name)}<small>${size(f.size)}</small></span>${i('download')}`, 'file-box', 'listbtn', n)).join('')}` : note('No directly downloadable STL or 3MF found. Open the original to check available files.')}
    ${uploadBtn('Import from Files', 'wide')}`,
  )
}
function library() {
  const remote = routeId === 'manyfold'
  page.innerHTML =
    title('Library', uploadBtn('Import', 'compact primary')) +
    `<div class="library-tabs" role="group" aria-label="Library source">
      ${btn('library','Saved','hard-drive','','','aria-pressed="' + !remote + '"')}
      ${btn('mf-browse','Manyfold','library','','','aria-pressed="' + remote + '"')}</div>`
  if (remote) return manyfold.mount()
  page.insertAdjacentHTML('beforeend', `<div class="searchbar">${i('search')}<input type="search" id="localQ" placeholder="Search your library" aria-label="Search library" value="${esc(localQ)}"></div>
  <div class="rail" id="filters"></div><div id="localResults"></div>`)
  showLibrary()
}
function showLibrary() {
  const groups = [
    ['all', 'All models'],
    ['favorites', 'Favorites'],
    ['sample', 'Originals'],
    ['rights', 'License on file'],
    ...Array.from(new Set(db.models.map((m) => m.category).filter(Boolean))).map((v) => ['category:' + v, v]),
  ]
  $('#filters').innerHTML = groups
    .map(([id, name]) =>
      btn(
        'filter',
        esc(name),
        id === 'favorites' ? 'heart' : '',
        'chip' + (userFilter === id ? ' selected' : ''),
        id,
      ),
    )
    .join('')
  const sample = userFilter === 'sample'
  const models = (sample ? db.samples : db.models).filter(
    (m) =>
      (userFilter === 'all' ||
        sample ||
        (userFilter === 'favorites' && m.favorite) ||
        (userFilter === 'rights' && m.license) ||
        userFilter === 'category:' + m.category) &&
      libraryMatch(m, localQ),
  )
  $('#localResults').innerHTML = models.length
    ? `<div class="grid">${cards(models, sample ? 'sample' : 'local')}</div>`
    : empty(
        'library',
        localQ ? 'No matches' : userFilter === 'favorites' ? 'No favorites yet' : 'Make this space yours',
        'Import an STL or 3MF, or open a design from Discover.',
        btn('discover', 'Browse models', 'compass', 'primary'),
      )
}
function details(m, isSample) {
  const file = isSample ? db.models.find((x) => x.provider === 'sample' && x.source_id === m.id) : m
  sheet(
    m.title,
    `<div class="media">${thumb(m)}</div><div class="headline minor"><strong>${esc(m.creator || (isSample ? 'ForgeSlice' : 'Local model'))}</strong>${link(m.url, 'Original')}</div>
  <p>${esc(m.description || m.notes || m.original)}</p>
  ${file ? `<p>${dimensions(file.meta.dimensions)} · ${file.format} · ${size(file.size)}</p>` : ''}
  ${m.license ? `<small>${esc(m.license)}</small>` : ''}
  <div class="row gap">${btn('open-model', 'Prepare model', 'layers', 'primary grow', file?.id || 'sample:' + m.id)}
  ${ib('favorite', 'heart', 'Favorite', file?.id || 'sample:' + m.id, 'icon' + (file?.favorite ? ' loved' : ''))}</div>
  ${file ? `<div class="row equal"><a class="button" href="/api/models/${file.id}/download" download>${i('download')} File</a>${btn('edit-model', 'Edit', 'pencil', '', file.id)}${ib('del-model', 'trash-2', 'Delete model', file.id, 'icon danger')}</div>` : ''}`,
  )
}
async function take(provider, model_id, file_id = '', scope = '') {
  const found = db.models.find(
    (x) => x.provider === provider && x.source_id === model_id && x.source_file === file_id &&
      (provider !== 'manyfold' || x.url === db.connections.manyfold.url + '/models/' + model_id),
  )
  if (found) return found
  const m = await api('import', { provider, model_id, file_id, ...(scope ? {scope} : {}) })
  db.models.unshift(m)
  return m
}
const lookup = async (v) => (v.startsWith('sample:') ? await take('sample', v.slice(7)) : find('models', v))
function field(label, name, value = '', placeholder = '', type = 'text', extra = '') {
  return `<label>${label}<input name="${name}" value="${esc(value)}" type="${type}" placeholder="${esc(placeholder)}" ${extra}></label>`
}
function editModel(m) {
  sheet(
    'Edit model',
    `<form id="edit-model" data-id="${m.id}">${field('Name', 'title', m.title, '', 'text', 'required maxlength="128"')}${field('Collection', 'category', m.category, 'Workshop', 'text', 'maxlength="50"')}
  <label>Notes<textarea name="notes" maxlength="1500" rows="3">${esc(m.notes)}</textarea></label>${formBtn('Save changes')}</form>`,
  )
}

let spools = []
const labelSpool = (s) =>
  '#' +
  s.id +
  ' ' +
  s.name +
  ' · ' +
  s.material +
  (s.remaining == null ? '' : ' · ' + fmt(s.remaining) + ' g left')
const chooseSpool = async () => {
  spools = await api('spools')
  sheet(
    'Choose a spool',
    '<p>Applies the spool material, price and preview color. A material change clears temperature and flow overrides. Confirm the profile before slicing.</p>' +
      spools
        .map((s) =>
          btn(
            'spool',
            `<span class="swatch" style="background:${s.color}"></span><span class="grow">${esc(labelSpool(s))}</span>${i('chevron-right')}`,
            '',
            'listbtn',
            s.id,
          ),
        )
        .join('') +
      (!spools.length ? note('No active spools. Add one in Spoolman.') : '') +
      btn('spool', 'Use manual settings', 'settings-2', 'wide'),
  )
}
function setSpool(v) {
  const row = spools.find((s) => s.id === Number(v))
  if (row) {
    if (!db.options.filament.choices.includes(row.material))
      throw Error('Set up a matching supported material in Spoolman first.')
    if (dOptions().filament !== row.material) {
      for (const k of ['filament_profile', 'temp', 'bed_temp', 'flow', 'max_flow']) delete draft.options[k]
    }
    draft.options.filament = row.material
    draft.options.price = row.price > 0 && row.price <= 1000 ? row.price : 0
    draft.color = row.color
  }
  draft.spool = row?.id || null
  close()
  saveDraft()
  render()
}
async function checkSpool(j) {
  if (!j.spool || !db.spoolman) return
  const spot = $('#spool-info')
  try {
    const row = (await api('spools')).find((s) => s.id === j.spool)
    const short = row && row.remaining !== null && row.remaining < j.metrics.grams
    spot.innerHTML = note(
      !row
        ? 'Selected spool unavailable. Check loaded filament.'
        : esc(labelSpool(row)) + (short ? ' · Insufficient material for this plate.' : ''),
      'cable',
      short || !row ? 'warn' : '',
    )
  } catch (e) {
    spot.innerHTML = note(esc(e.message), 'triangle-alert', 'warn')
  }
}
async function usageForm(id) {
  const j = find('jobs', routeId)
  const choices = await api('spools')
  if (!choices.length) throw Error('No active spools in Spoolman.')
  sheet(
    'Record actual usage',
    `<form id="usage" data-transfer="${esc(id)}" data-job="${j.id}">
  <p>This deducts filament in Spoolman. Skip this step if your printer already reports usage. Check the weight for cancelled or failed jobs.</p>
  <label>Spool<select name="spool" required><option value="">Select a spool</option>${choices.map((x) => opt(x.id, labelSpool(x), j.spool)).join('')}</select></label>
  ${field('Weight used · g', 'grams', j.metrics.grams, '', 'number', 'min="0.001" step="0.001" max="100000" required')}
  <label class="tick"><input type="checkbox" required>I checked the actual spool and usage.</label>
  ${formBtn('Deduct material', 'cable')}</form>`,
  )
}
function startDraft(model, job) {
  if (!model) throw Error('Source model deleted. Import the original to slice again.')
  const p = slicerPrinters().find((x) => x.id === selected)
  draft = {
    model: model.id,
    spool: job?.spool || null,
    plate: job?.plate || model.meta.plates[0].id,
    scale: job?.scale || 1,
    rotate: job?.rotate || [0, 0, 0],
    machine: job?.machine || p?.machine || getLS('machine', 'k1max'),
    printer: job?.printer || p?.id || '',
    options: { ...(job?.options || {}) },
    color: model.color || '#ff742b',
  }
  if (!find('printers', draft.printer)) draft.printer = ''
  saveDraft()
  close()
  navTo('prepare')
}
const saveDraft = () => saveLS('draft', draft)
function optionControl(key) {
  const meta = db.options[key],
    value = dOptions()[key]
  const label = esc(meta.label),
    attr = `data-option="${key}"`
  const labelChoice = (x) =>
    String(x)
      .replace('adaptivecubic', 'adaptive cubic')
      .replace(/-/g, ' ')
      .replace(/^./, (c) => c.toUpperCase())
  if (meta.choices)
    return `<label>${label}<select ${attr}>${meta.choices.map((v) => opt(v, labelChoice(v), value)).join('')}</select></label>`
  return `<label>${label}${meta.unit ? ' · ' + esc(meta.unit) : ''}<input type="number" inputmode="decimal" ${attr} min="${meta.min}" max="${meta.max}" step="${meta.step}" value="${esc(value)}" required></label>`
}
const optionsGrid = (keys) => `<div class="fields">${keys.split(' ').map(optionControl).join('')}</div>`
const group = (label, html, icon = 'settings-2', open = false) =>
  `<details class="panel" ${open ? 'open' : ''}><summary>${i(icon)}${label}${i('chevron-down', 18)}</summary><div class="inside">${html}</div></details>`
function profileUI() {
  const profiles = ['machine', 'process', 'filament']
    .map((t) => {
      const list = db.profiles.filter((p) => p.type === t)
      return list.length
        ? `<label>${t[0].toUpperCase() + t.slice(1)} profile<select data-profile="${t}_profile">${opt('', 'Built-in SimpleAF', draft.options[t + '_profile']) + list.map((m) => opt(m.id, m.name, draft.options[t + '_profile'])).join('')}</select></label>`
        : ''
    })
    .join('')
  return `${db.presets.length ? `<label>Saved setup<select id="preset"><option value="">Choose a setup</option>${db.presets.map((m) => opt(m.id, m.name, '')).join('')}</select></label>` : ''}${profiles}
    <p>Import supported values from OrcaSlicer presets. Edit start and end G-code under the connected printer.</p>
    <div class="row equal">${btn('save-preset', 'Save setup', 'save')}${btn('profile', 'Import', 'upload')}</div>`
}
function fillControls() {
  const { infill } = dOptions()
  const { min, max, step } = db.options.infill
  const limits = `min="${min}" max="${max}" step="${step}" value="${esc(infill)}"`
  return `<section id="infill-controls" class="panel pad">
    <div class="row">
      <label for="infill-percent" class="grow">Infill density</label>
      <div class="percent"><input id="infill-percent" data-option="infill" type="number" inputmode="numeric" ${limits} required><span>%</span></div>
    </div>
    <input id="infill-range" type="range" aria-label="Infill percentage" ${limits}>
    <div class="slice-choices" role="group" aria-label="Infill presets">
      ${[0, 15, 20, 40, 100].map(n => btn('infill-value', n + '%', '', '', n)).join('')}
    </div>
    ${optionControl('pattern')}
    <small id="infill-note"></small>
    <h3 id="support-label">Supports</h3>
    <div class="slice-choices" role="group" aria-labelledby="support-label">
      ${btn('support-mode', 'Off', '', '', 'off') + btn('support-mode', 'On', '', '', 'on')}
    </div>
    <fieldset id="support-options" data-type="normal">
      <div class="slice-choices" role="group" aria-label="Support type">
        ${btn('support-type', 'Normal', '', '', 'normal') + btn('support-type', 'Tree', '', '', 'tree')}
      </div>
      <label class="tick"><input id="support-bed" type="checkbox">Build plate only</label>
      ${optionControl('angle')}
    </fieldset>
  </section>`
}
function setInfill(value) {
  const percent = $('#infill-percent')
  if (percent.valueAsNumber !== value) percent.value = value
  draft.options.infill = value
  saveDraft()
  summary()
}
function setSupports(mode) {
  const type = mode === 'on' ? $('#support-options').dataset.type : mode
  draft.options.supports = type !== 'off' && $('#support-bed').checked ? type + '-bed' : type
  saveDraft()
  summary()
}
function sliceSettings() {
  const m = find('models', draft.model)
  const ma = machine(draft.machine)
  return `<div class="panel pad">
  <label>Printer <select id="machine">
    ${slicerPrinters().length ? `<optgroup label="Connected profiles">${slicerPrinters().map((p) => opt(p.id, p.name + ' · ' + machine(p.machine).name, draft.printer)).join('')}</optgroup>` : ''}
    <optgroup label="Slice without a printer">${db.machines.map((p) => opt(p.id, p.name + ' · SimpleAF', draft.printer ? '' : ma.id)).join('')}</optgroup></select></label>
    ${printCode.button(find('printers', draft.printer))}
    ${m.meta.plates.length > 1 ? `<label>Project plate<select id="plate">${m.meta.plates.map((p) => opt(p.id, p.name, draft.plate)).join('')}</select></label>` : ''}
    ${db.spoolman ? btn('choose-spool', draft.spool ? 'Spool #' + draft.spool : 'Choose from Spoolman', 'cable', 'wide gap') : ''}
    ${optionsGrid('filament nozzle layer copies')}
  </div>
  ${fillControls()}
  ${group(
    'Move & scale',
    `<div class="fields"><label>Scale · %<input id="scale" type="number" inputmode="decimal" required min=".1" max="10000" step=".01" value="${fmt(draft.scale * 100)}"></label>${optionControl('orientation')}</div>
  <div class="fields triple">${draft.rotate.map((a, j) => `<label>Rotate ${'XYZ'[j]} · °<input type="number" required data-axis="${j}" min="-360" max="360" step="any" value="${a}"></label>`).join('')}</div>
  <div class="row equal">${btn('fit', 'Fit to bed', 'maximize-2')}${btn('reset-transform', 'Reset', 'rotate-ccw')}</div><p>Orca arranges the final copies and applies auto orientation during slicing. Check the layers before printing.</p>`,
    'move-3d',
  )}
  ${plateTools.picker(m)}
  ${db.addons.some(a=>!a.disabled) ? group('Mobile add-ons',db.addons.filter(a=>!a.disabled).map(a=>btn('apply-addon',esc(a.name),'zap','wide',a.id)).join(''),'package-open') : ''}
  ${group('Profiles & saved setups', profileUI(), 'bookmark')}
  ${group('Strength & finish', optionsGrid('walls top bottom seam wall_generator ironing compensation'), 'layers')}
  ${group('Bed & adhesion', optionsGrid('bed_type brim brim_width skirt raft'), 'box')}
  ${group('Filament & speed', `<p>Use 0 for profile defaults. Verify temperatures and flow for your specific spool.</p>${optionsGrid('temp bed_temp flow max_flow speed price')}`, 'thermometer')}
  ${btn('export-project','Export editable 3MF','file-box','wide gap')}
  ${!db.slicer ? note('OrcaSlicer is missing on this server. Check ORCA_BIN.', 'triangle-alert', 'warn') : ''}`
}
function viewTools() {
  return `<div class="tools">
    <div class="view-faces" role="group" aria-label="Preview direction">
      ${btn('view', 'Top', '', '', 'top', 'aria-label="Top view" aria-pressed="false"')}
      ${btn('view', 'Bottom', '', '', 'bottom', 'aria-label="Bottom view" aria-pressed="false"')}
    </div>
    ${ib('view', 'scan-line', 'Fit bed', 'bed')}
    ${ib('view', 'box', 'Isometric', 'iso')}
    ${ib('view', 'rotate-ccw', 'Reset view', 'reset')}
  </div>`
}
function showFace(face) {
  for (const button of $$('.view-faces [data-action="view"]')) button.setAttribute('aria-pressed', button.dataset.v === face)
}
function prepare() {
  const m = draft && find('models', draft.model)
  if (!m) {
    page.innerHTML =
      title('Prepare') +
      empty(
        'layers',
        'Choose a model',
        'Upload an STL or 3MF, or try the calibration cube.',
        uploadBtn() + btn('open-model', 'Test cube', 'box', '', 'sample:axis'),
      ) +
      `<div class="grid">${cards(db.models.slice(0, 8), 'local')}</div>`
    return
  }
  const ma = machine(draft.machine)
  page.innerHTML =
    title(m.title, ib('library', 'library', 'Change model')) +
    `<form id="slice-form" class="studio"><div class="stage">
    <div class="viewport"><div id="model"></div>
    <span class="overlay">${ma.width} × ${ma.depth} mm</span>
    <div class="swatches">${[
      ...new Set([
        /^#[0-9a-f]{6}$/i.test(m.color) ? m.color : '#ff742b',
        '#ff742b',
        '#347de4',
        '#57d6ac',
        '#b891ef',
        '#e7e2d5',
        '#555864',
      ]),
    ]
      .slice(0, 6)
      .map((c) =>
        btn(
          'color',
          '',
          '',
          'swatch' + (draft.color === c ? ' active' : ''),
          c,
          `style="background:${c}" aria-label="Preview color ${c}"`,
        ),
      )
      .join('')}</div>
    </div>${viewTools()}
    <div class="below"><span id="fitmsg"></span><span id="dims"></span></div>
    <details class="annotation"><summary>${i('info', 15)} Model notes & gestures</summary><p>Drag to orbit or tap Bottom to look underneath. Pinch to zoom. These controls only move the camera. Use Move & scale to change the print.</p>${m.description ? `<p>${esc(m.description)}</p>` : ''}</details>
    </div><div id="config">${sliceSettings()}</div>
    <div class="actionbar"><button type="button" class="infill-jump" data-action="jump-infill" aria-controls="infill-controls"><small><span id="infill-summary"></span> ${i('pencil', 13)}</small><strong id="summary"></strong></button><button class="primary" type="submit" id="slice">${i('layers')}Slice plate</button></div>
    </form>`
  viewer = mountModel($('#model'), '/api/models/' + m.id + '/preview?' + params({ plate: draft.plate }), {
    ...ma,
    onFace: showFace,
    scale: draft.scale,
    rotate: draft.rotate,
    color: draft.color,
  })
  viewer.ready.then(() => {
    if (route === 'prepare') updateDimensions()
  })
  summary()
}
function summary() {
  if (!$('#summary')) return
  const { filament, layer, infill, pattern, supports } = dOptions()
  $('#summary').textContent = filament + ' · ' + layer + ' mm'
  $('#infill-summary').textContent = infill + '% infill'
  $('#infill-range').value = infill
  $('#infill-range').setAttribute('aria-valuetext', infill + '%')
  for (const b of $$('[data-action="infill-value"]')) b.setAttribute('aria-pressed', +b.dataset.v === infill)
  const picker = $('[data-option="pattern"]')
  picker.disabled = infill === 0 || infill === 100
  picker.value = infill === 100 ? 'rectilinear' : pattern
  $('#infill-note').textContent = infill === 0 ? 'No sparse infill. Wall and shell settings still apply.'
    : infill === 100 ? 'Solid infill uses Rectilinear.' : ''

  const mode = supports === 'off' ? 'off' : 'on'
  for (const b of $$('[data-action="support-mode"]')) b.setAttribute('aria-pressed', b.dataset.v === mode)
  const options = $('#support-options')
  options.hidden = options.disabled = mode === 'off'
  if (mode === 'on') {
    options.dataset.type = supports.split('-')[0]
    for (const b of $$('[data-action="support-type"]')) b.setAttribute('aria-pressed', b.dataset.v === options.dataset.type)
    $('#support-bed').checked = supports.endsWith('-bed')
  }
}
function updateDimensions() {
  if (!viewer || !$('#dims')) return
  const d = viewer.bounds()
  const m = machine(draft.machine)
  const fits = d && d.every((v, j) => v <= [m.width, m.depth, m.height][j] + 0.001)
  $('#dims').textContent = d ? dimensions(d) : ''
  $('#fitmsg').className = fits ? 'good' : 'warntext'
  $('#fitmsg').innerHTML = fits
    ? i('circle-check', 15) + 'Fits bed'
    : d
      ? 'Outside bed'
      : 'Preview unavailable'
  $('#slice').disabled = !db.slicer || (!!d && !fits)
}
function transform() {
  saveDraft()
  viewer.update({ scale: draft.scale, rotate: draft.rotate, color: draft.color })
  updateDimensions()
}
function updateSetup(open = '') {
  $('#config').innerHTML = sliceSettings()
  if (open)
    for (const d of $$('#config details'))
      if (d.querySelector('summary').textContent.includes(open)) d.open = true
  summary()
  saveDraft()
}
async function submitSlice(kind = "slice") {
  const { color, ...body } = draft
  const cycle = pageCycle
  const target = db
  const printer_revision = find('printers', body.printer)?.revision
  const j = await api('jobs', { ...body, kind, printer_revision })
  if(target!==db)return
  db.jobs = [j,...db.jobs.filter(row=>row.id!==j.id)]
  if(cycle!==pageCycle)return
  close()
  navTo('review/' + j.id)
}
function lastTransfer(j) {
  if (j.kind === "project" && j.state === "ready") return "3MF ready"
  const evt = j.history[0]
  if (!evt) return stateLabel(j.state)
  if (
    status?.id === evt.printer &&
    status.filename === evt.filename &&
    ['printing', 'paused', 'complete', 'cancelled', 'error'].includes(status.state)
  )
    return statusLabel(status.state)
  return evt.state
}
const stateLabel = (s) =>
  ({ ready: 'Sliced', slicing: 'Slicing', queued: 'Queued', failed: 'Failed', cancelled: 'Cancelled' })[s] ||
  s
function sliceWarnings(j) {
  // Earlier jobs saved the class alone. The temporary Orca result is gone.
  const messages = (j.metrics?.warnings || []).map((warning) => {
    if (warning === 'slicing_warning_non_critical')
      return 'This job was saved without warning details. Choose Edit & re-slice to check again.'
    if (warning === 'config_value_substituted')
      return 'OrcaSlicer replaced a setting. Choose Edit & re-slice to see which value changed.'
    return warning
  })
  return [...new Set(messages)]
}
function warningPanel(j) {
  const warnings = sliceWarnings(j)
  if (!warnings.length) return ''
  const title = warnings.length === 1 ? 'Slice warning' : 'Slice warnings'
  return note(
    `<strong>${title}</strong>` + warnings.map((w) => `<div class="slice-warning">${esc(w)}</div>`).join(''),
    'triangle-alert',
    'warn',
  )
}
function jobContent(j) {
  const count = sliceWarnings(j).length
  const transferState = lastTransfer(j)
  const failed = j.history[0]?.detail && transferState === j.history[0].state
  return `${thumb(j)}<span class="grow">
  <strong class="truncate">${esc(j.title)}</strong>
  <small>${esc(machine(j.machine).name)} · ${esc(j.metrics?.effective?.filament || j.options.filament || 'PLA')}</small>
  <small>${date(j.created)}${j.kind === 'project' ? ' · 3MF' : j.metrics ? ' · ' + duration(j.metrics.time_seconds) : ''}</small>
  ${count ? `<small class="job-warnings">${i('triangle-alert', 14)} ${count} slice warning${count === 1 ? '' : 's'}</small>` : ''}
  ${j.state === 'slicing' ? progress(j.progress) : ''}</span>
  <span class="pill ${failed ? 'failed' : esc(j.state)}">${esc(transferState)}</span>${i('chevron-right', 16)}`
}

// Keep each job's button, scroll position and keyboard focus through background updates.
const renderedJobs = new WeakMap()
function redrawJobs(preservePosition = false) {
  const list = $('#jobs')
  if (!list) return
  if (Boolean(db.jobs.length) !== Boolean($('#job-search'))) return jobs()
  const items = plateTools.filtered(db.jobs)
  if (!items.length) {
    if (!$('.empty', list)) {
      list.innerHTML = db.jobs.length
        ? empty('search', 'No matching jobs', 'Try a different filter or search.', btn('clear-jobs', 'Clear filters', 'x'))
        : empty('history', 'No jobs yet', 'Sliced plates and sent files will appear here.',
            btn('prepare', 'Prepare a model', 'layers', 'primary'))
    }
    return
  }

  const scroller = pageScroller()
  const rows = new Map([...list.children].map(row => [row.dataset.v, row]))
  const visible = new Set(items.map(job => job.id))
  let anchor, top
  if (preservePosition && scroller.scrollTop > 0) {
    const edge = header.getBoundingClientRect().bottom
    for (const row of rows.values()) {
      const rect = row.getBoundingClientRect()
      if (rect.bottom > edge && visible.has(row.dataset.v)) {
        anchor = row
        top = rect.top
        break
      }
    }
  }
  for (const [id, row] of rows) {
    if (!visible.has(id)) row.remove()
  }
  for (const [index, job] of items.entries()) {
    const row = rows.get(job.id) || document.createElement('button')
    if (!row.dataset.v) {
      row.className = 'job'
      row.dataset.action = 'job'
      row.dataset.v = job.id
    }
    const html = jobContent(job)
    if (renderedJobs.get(row) !== html) {
      row.innerHTML = html
      renderedJobs.set(row, html)
    }
    if (list.children[index] !== row) list.insertBefore(row, list.children[index] || null)
  }
  if (anchor?.isConnected) {
    const shift = anchor.getBoundingClientRect().top - top
    if (shift) scroller.scrollTop += shift
  }
}
function jobs() {
  page.innerHTML = title('Jobs', ib('refresh', 'refresh-cw', 'Refresh jobs')) +
    (db.jobs.length ? plateTools.controls() : '') + '<div id="jobs"></div>'
  redrawJobs()
}
const progress = (n) =>
  `<progress aria-label="Progress" value="${Math.max(0, Math.min(n, 100))}" max="100"></progress>`
const stat = (icon, label, val) =>
  `<div class="stat"><small>${i(icon, 15)}${label}</small><strong>${esc(val)}</strong></div>`
function jobPhase(j) {
  if (j.state === 'queued') return 'Waiting for OrcaSlicer'
  return (j.kind === 'project' ? 'Building 3MF · ' : 'Slicing plate · ') + j.progress + '%'
}
function jobProgress(j) {
  return `<div class="panel wait">${j.state === 'slicing' ? spinner : i('clock', 32)}<h2>${jobPhase(j)}</h2>${progress(j.progress)}<p>You can leave this screen. The server will keep working.</p>${btn('cancel-slice', j.kind === 'project'?'Cancel export':'Cancel slice', 'x', '', j.id)}</div>`
}
const connectionLabel = (p) => p.route ? `${p.route} · port ${p.port}` : 'Saved connection'
const activeTransfers = new Map()
function transferButtons() {
  const actions = $('#transfer-actions')
  if (!actions) return
  const busy = activeTransfers.has(routeId)
  for (const button of $$('[data-action="transfer"]', actions)) button.hidden = busy
  $('[data-action="show-transfer"]', actions).hidden = !busy
  for (const control of $$('#destination, [data-action="check-file"]')) control.disabled = busy
}
function beginTransfer(job, printer, mode, token) {
  const tracker = watchTransfer(api, job.id, token, mode, printer.name + ' · ' + connectionLabel(printer))
  const open = () => {
    const heading = { print: 'Send & print', upload: 'Upload only', check: 'Check file only' }[mode]
    sheet(heading, '<div id="progress-slot"></div><p>Closing this view won’t stop the transfer.</p>')
    $('#progress-slot').replaceWith(tracker.panel)
  }
  activeTransfers.set(job.id, open)
  transferButtons()
  open()
  return {
    pending: tracker.panel,
    follow: tracker.follow,
    stop() {
      tracker.stop()
      activeTransfers.delete(job.id)
      transferButtons()
    },
  }
}
function checkFile(id) {
  const job = find('jobs', routeId)
  const event = job.history.find((h) => h.request_id === id)
  const original = find('printers', event.printer)
  if (!original) throw Error('The original printer is no longer available.')
  const direct = find('printers', original.direct)
  const choices = [direct, original].filter(Boolean)
  sheet(
    'Check file only',
    '<p>Compare the uploaded file with this slice. No upload or start command will be sent.</p>' +
    pairs([['Printer file', event.filename]]) +
    `<label>Connection<select id="check-printer">${choices.map((p) =>
      opt(p.id, p.name + ' · ' + connectionLabel(p), choices[0].id)).join('')}</select></label>` +
    btn('confirm', 'Verify G-code', 'check', 'primary wide'),
  )
  answer = async () => {
    const p = choices.find((choice) => choice.id === $('#check-printer').value)
    const { pending, stop } = beginTransfer(job, p, 'check', id)
    let result
    try {
      const response = await api('jobs/' + job.id + '/verify', {
        printer: p.id, revision: p.revision, request_id: id,
      })
      if (response?.verified !== true) throw Error('File check unconfirmed.')
      result = note('File matches the reviewed slice. No print was started.', 'circle-check')
    } catch (e) {
      if (e.status === 401) throw e
      result = note(esc(e.message), 'triangle-alert', 'warn')
    } finally {
      stop()
    }
    if (pending.isConnected)
      sheet('File check', result + pairs([['Printer', p.name], ['Connection', connectionLabel(p)]]) +
        btn('bug-logs', 'Bug logs', 'file-text', 'wide'))
  }
}
function transferHistory(j) {
  if (!j.history.length) return ''
  const rows = j.history.map((h) => {
    let row = pairs([[date(h.at), h.name + ' · ' + h.state]])
    if (h.detail) {
      row += note(esc(h.detail), 'triangle-alert', 'warn')
      if (h.filename) row += pairs([['Printer file', h.filename]])
    }
    if (h.filename && ['uploaded', 'start blocked'].includes(h.state) && find('printers', h.printer))
      row += btn('check-file', 'Check file only', 'check', 'wide', h.request_id)
    if (h.detail) row += btn('bug-logs', h.ref ? 'Bug logs · #' + esc(h.ref) : 'Bug logs', 'file-text', 'wide')
    if (h.usage) {
      const hint = h.usage.status === 'unconfirmed' ? ' · Check Spoolman before updating inventory.' : ''
      row += note(esc(h.usage.grams) + ' g · Spool #' + esc(h.usage.spool) + ' · ' + esc(h.usage.status) + hint)
    } else if (db.spoolman && ['uploaded', 'started'].includes(h.state)) {
      row += btn('usage', 'Record usage', 'cable', 'wide', h.request_id)
    }
    return row
  })
  return group('Transfer history', rows.join(''), 'history', true)
}
function review() {
  const j = find('jobs', routeId)
  if (!j) {
    navTo('jobs')
    return
  }
  const a = { ...defaults(), ...j.options },
    stats = j.metrics,
    ma = machine(j.machine)
  let html = title(j.title, ib('jobs', 'history', 'All jobs'))
  const retry = btn('reslice', j.kind === 'project'?'Back to Prepare':'Edit & re-slice', 'layers', '', j.id)
  const del = ib('del-job', 'trash-2', 'Delete job', j.id, 'icon danger')
  if (j.state !== 'ready') {
    page.innerHTML =
      html +
      (['queued', 'slicing'].includes(j.state)
        ? `<div id="waiting">${jobProgress(j)}</div>`
        : `<div class="panel pad"><h2>${j.state === 'failed' ? 'Job failed' : 'Job cancelled'}</h2><p class="job-error">${esc(j.error || 'Your original model is still in the library.')}</p><div class="row">${retry + del}</div></div>`)
    return
  }
  if(j.kind==='project'){
    page.innerHTML=html+plateTools.projectCard(j,del,retry)+printCode.review(j)
    return
  }
  const e = stats.effective
  const matching = db.printers.filter((p) => p.machine === j.machine)
  // A code change on the selected printer must not silently select a different machine.
  const assigned = find('printers', j.printer)
  const changed = assigned && (assigned.machine !== j.machine || !printCode.matches(j, assigned))
  const printerList = changed ? [] : matching.filter((p) => printCode.matches(j, p))
  const needsSlice = !printerList.length && (changed || matching.length || j.print_code)
  const preferred = assigned || printer()
  const target =
    printerList.find((p) => p.id === preferred?.direct) ||
    printerList.find((p) => p.id === j.printer) ||
    printerList.find((p) => p.id === selected) ||
    printerList[0]
  page.innerHTML =
    html +
    warningPanel(j) +
    `<div class="studio"><div class="stage" id="slice-stage">
  <div class="row slice-tools">
    <div class="view-faces" role="group" aria-label="Slice preview mode">
      ${btn('slice-mode', '3D print', 'box', '', 'stack', 'aria-pressed="true"')}
      ${btn('slice-mode', 'Single layer', 'layers', '', 'single', 'aria-pressed="false"')}
    </div>
    ${ib('expand-slice', 'maximize-2', 'Expand slice preview')}
  </div>
  <div class="viewport layer"><div id="layer"></div></div>
  ${viewTools()}
  <div class="below"><strong id="level"></strong><span id="z"></span><span id="layerhint">Loading 3D…</span></div>
  <div class="row scrub">
    ${ib('layer-edge', 'chevron-left', 'First layer', 'first') + ib('step', 'minus', 'Previous layer', -1)}
    <input type="range" min="1" max="${stats.layers}" step="1" value="${stats.layers}" id="slider" aria-label="Layer">
    ${ib('step', 'plus', 'Next layer', 1) + ib('layer-edge', 'chevron-right', 'Last layer', 'last')}
  </div>
  </div>
  <div><div class="stats">${stat('clock', 'Print time', duration(stats.time_seconds)) + stat('cable', 'Material', fmt(stats.grams) + ' g') + stat('coins', 'Cost', '$' + Number(stats.cost).toFixed(2))}</div>
  <section class="panel pad"><div class="headline minor"><h2>Plate summary</h2><span class="pill ready">Sliced</span></div>
  ${pairs([
    ['Printer', ma.name],
    ...(j.orca_version ? [['OrcaSlicer',j.orca_version]]:[]),
    ['Material', a.filament + ' · ' + fmt(stats.filament_mm / 1000) + ' m'],
    ['Nozzle', a.nozzle + ' mm'],
    ['Layer height', a.layer + ' mm'],
    ['Infill', a.infill === 0 ? '0% · None' : a.infill + '% · ' + (a.infill === 100 ? 'rectilinear' : a.pattern)],
    ['Supports', a.supports === 'off' ? 'Off' : a.supports.replace('-bed', ' · Build plate only')],
    ['Copies', a.copies],
    ...(e
      ? [
          ['First layer', e.first_temp + ' °C / ' + e.first_bed_temp + ' °C'],
          ['Nozzle / bed', e.temp + ' °C / ' + e.bed_temp + ' °C'],
        ]
      : []),
  ])}
  </section>
  ${printCode.review(j)}
  <div class="row equal gap">${needsSlice ? '' : retry}<a class="button" href="/api/jobs/${j.id}/download" download>${i('download')} G-code</a>${del}</div>
  ${btn('estimate','Plate cost & pricing','coins','wide gap',j.id)}
  <div id="spool-info"></div>
  <div id="transfer-history">${transferHistory(j)}</div>
  ${target ? `<label>Send to<select id="destination">${printerList.map((p) => opt(p.id, p.name + ' · ' + connectionLabel(p), target.id)).join('')}</select></label>` : needsSlice ? note('The printer or its G-code changed. Select the destination in Prepare and re-slice.', 'triangle-alert', 'warn') : note('Add a matching ' + ma.name + ' to send this file.')}
  <div class="actionbar" id="transfer-actions">
  ${btn('show-transfer', 'View progress', 'gauge', 'primary grow', '', 'hidden')}
  ${target ? btn('transfer', 'Upload only', 'upload', 'grow', 'upload') + btn('transfer', 'Print', 'printer', 'primary grow', 'start') : needsSlice ? btn('reslice','Edit & re-slice','layers','primary wide',j.id) : btn('add-printer', 'Add printer', 'plus', 'primary wide', j.machine)}</div>
  </div></div><dialog id="slice-dialog" aria-label="Sliced print preview"></dialog>`
  transferButtons()
  layerView = mountLayer($('#layer'), {
    ...ma, layers: stats.layers, lineWidth: a.nozzle * 1.05, layerHeight: a.layer, onFace: showFace,
  })
  loadLayer(stats.layers - 1)
  loadStack(j)
  checkSpool(j)
}
function pairs(rows) {
  return `<dl>${rows.map(([k, v]) => `<div><dt>${esc(k)}</dt><dd>${esc(v)}</dd></div>`).join('')}</dl>`
}
let layerTimer, layerRequest, stackRequest
function sliceMode(mode) {
  for (const button of $$('[data-action="slice-mode"]')) button.setAttribute('aria-pressed', button.dataset.v === mode)
  layerView.update({ single: mode === 'single' })
}
function expandSlice(_, button) {
  const dialog = $('#slice-dialog')
  if (dialog.open) return dialog.close()
  const stage = $('#slice-stage'), studio = stage.parentElement
  function toggle(expanded) {
    button.innerHTML = i(expanded ? 'x' : 'maximize-2')
    button.title = expanded ? 'Close expanded preview' : 'Expand slice preview'
    button.setAttribute('aria-label', button.title)
  }
  dialog.onclose = () => {
    studio.prepend(stage)
    toggle(false)
    button.focus({ preventScroll: true })
  }
  dialog.append(stage)
  toggle(true)
  dialog.showModal()
  button.focus({ preventScroll: true })
}
async function loadStack(j) {
  const request = new AbortController()
  stackRequest = request
  try {
    const stack = await api('jobs/' + j.id + '/toolpaths', undefined, 'GET', request.signal)
    if (request.signal.aborted) return
    if (!(stack instanceof ArrayBuffer)) throw Error('Missing preview')
    layerView.update({ stack })
    $('#layerhint').textContent = 'Drag to orbit'
  } catch (e) {
    if (request.signal.aborted) return
    if (e.status === 401) return report(e)
    sliceMode('single')
    $('[data-action="slice-mode"][data-v="stack"]').disabled = true
    $('#layerhint').textContent = '3D unavailable'
  }
}
function loadLayer(n) {
  const j = find('jobs', routeId)
  if (!layerView || !j) return
  const seq = ++layerSeq
  currentLayer = Math.max(0, Math.min(j.metrics.layers - 1, n))
  $('#slider').value = currentLayer + 1
  $('#level').textContent = `Layer ${currentLayer + 1} / ${j.metrics.layers}`
  $('#z').textContent = 'Loading…'
  layerView.update({ index: currentLayer, segments: null, simplified: false })
  clearTimeout(layerTimer)
  layerRequest?.abort()
  layerTimer = setTimeout(async () => {
    layerRequest = new AbortController()
    try {
      const payload = await api('jobs/' + j.id + '/layer?n=' + currentLayer, undefined, 'GET', layerRequest.signal)
      if (seq !== layerSeq) return
      layerView.update({ ...payload, index: currentLayer })
      $('#z').textContent = 'Z ' + fmt(payload.z) + ' mm'
    } catch (e) {
      if (seq === layerSeq) {
        $('#z').textContent = 'Layer detail unavailable'
        report(e)
      }
    }
  }, 85)
}
function transfer(start) {
  const p = find('printers', $('#destination').value),
    j = find('jobs', routeId),
    a = { ...defaults(), ...j.options }
  const token = Array.from(crypto.getRandomValues(new Uint8Array(12)), (n) =>
    n.toString(16).padStart(2, '0'),
  ).join('')
  sheet(
    start ? 'Start printing?' : 'Upload only',
    `<p>${start ? 'The printer will heat and move after confirmation.' : 'Send the G-code to this printer without starting it.'}</p>
  ${warningPanel(j)}
  ${pairs([
    ['Printer', p.name],
    ['Connection', connectionLabel(p)],
    ['Machine', machine(p.machine).name],
    ['Model', j.title],
    ['Filament', a.filament + ' · ' + fmt(j.metrics.grams) + ' g'],
    ['Nozzle', a.nozzle + ' mm'],
    ['Time', duration(j.metrics.time_seconds)],
  ])}
  ${printCode.review(j)}
  <form id="transfer">${
    start
      ? `<label class="tick"><input type="checkbox" required name="bed">The build plate is clear and ready.</label>
  <label class="tick"><input type="checkbox" required name="checked">I checked the preview, nozzle${j.print_code ? ', custom G-code' : ''} and loaded filament.</label>`
      : ''
  }
  ${formBtn(start ? 'Start print' : 'Upload G-code', start ? 'printer' : 'upload')}</form>`,
  )
  const form = $('#transfer')
  if (start) {
    const ready = () => {
      $('button', form).disabled = !form.checkValidity()
    }
    form.addEventListener('change', ready)
    ready()
  }
  answer = async (form) => {
    const fields = new FormData(form)
    const { pending, stop, follow } = beginTransfer(j, p, start ? 'print' : 'upload', token)
    const expected = start ? 'started' : 'uploaded'
    const matches = (h) => h?.request_id === token && h.printer === p.id
    let result
    try {
      result = await api('jobs/' + j.id + '/send', {
        printer: p.id,
        revision: p.revision,
        start,
        request_id: token,
        bed_clear: fields.has('bed'),
        profile_checked: fields.has('checked'),
      })
      if (!matches(result) || result.state !== expected) throw Error('Missing confirmation')
    } catch (e) {
      if (e.status === 401 || !db) throw e
      if (!e.status || e.status >= 500) {
        phoneError('Lost transfer reply', { status: e.status })
        await follow()
      }
      // A phone or proxy can lose the reply while the server finishes the transfer.
      // Read the original request's history, never repeat the send.
      const jobs = await api('jobs', undefined, 'GET', AbortSignal.timeout?.(5000)).catch(() => null)
      const saved = Array.isArray(jobs) && jobs.find((job) => job.id === j.id)
      result = saved?.history?.find(matches)
      if (result?.state !== expected) {
        const detail = result?.detail || (e.status >= 400 && e.status < 500
          ? e.message
          : 'The server did not confirm this transfer. Check Live and transfer history before sending again.')
        const current = db && find('jobs', j.id)
        if (current && result && route === 'review' && routeId === j.id && $('#transfer-history')) {
          pageCycle++
          current.history = saved.history
          $('#transfer-history').innerHTML = transferHistory(current)
        }
        if (!pending.isConnected) return toast(detail, true)
        sheet('Transfer status', note(esc(detail), 'triangle-alert', 'warn') +
          btn('transfer-live', 'Check Live', 'radio', 'wide', p.id) +
          btn('bug-logs', 'Bug logs', 'file-text', 'wide'))
        return
      }
    } finally {
      stop()
    }
    if (!db) return
    const newest = find('jobs', j.id)
    pageCycle++
    if (newest) newest.history = [result, ...newest.history.filter((h) => h.request_id !== token)]
    if (!pending.isConnected) {
      if (route === 'review' && routeId === j.id && $('#transfer-history') && newest)
        $('#transfer-history').innerHTML = transferHistory(newest)
      return toast(start ? 'Print started' : 'G-code uploaded')
    }
    close()
    choosePrinter(p.id)
    if (start) navTo('live')
    else render()
    toast(start ? 'Print started' : 'Uploaded. The printer has not started.')
  }
}

function choosePrinter(id) {
  selected = id
  saveLS('printer', id)
  lastSense = 0
  status = null
  if (route === 'prepare' && draft && printer() && !isBambu(printer())) {
    draft.machine = printer().machine
    draft.printer = id
    saveDraft()
  }
  sense()
}
function bambuButton() {
  return btn('bambu-account', '<span class="grow">Bambu Lab account<small>Sign in and choose a printer in Orca</small></span>' +
    i('chevron-right', 16), 'user-round', 'listbtn')
}
function pickPrinter() {
  if (!db.printers.length) {
    printerForm()
    return
  }
  sheet(
    'Select printer',
    db.printers
      .map((p) =>
        btn(
          'choose-printer',
          `<span class="grow">${esc(p.name)}<small>${esc(deviceName(p))}</small></span>${i(selected === p.id ? 'check' : 'chevron-right')}`,
          'printer',
          'listbtn',
          p.id,
        ),
      )
      .join('') + btn('bambu-find', 'Add Bambu Lab printer', 'plus', 'wide') +
      btn('add-printer', 'Add SimpleAF printer', 'plus', 'wide') +
      bambuButton(),
  )
}
function printerForm(id = '', mid = '') {
  if (isBambu(find('printers', id))) return bambu.edit(find('printers', id))
  const p = find('printers', id) || { machine: mid || draft?.machine || 'k1max' }
  sheet(
    id ? 'Edit printer' : 'Add printer',
    (id ? '' : btn('bambu-find', `<span class="grow">Bambu Lab printer<small>Find it on your network</small></span>${i('chevron-right')}`, 'search', 'listbtn') +
      bambuButton()) +
    `<form id="printer" data-id="${id}">
    ${field('Printer name', 'name', p.name || machine(p.machine).name.replace('Creality ', ''), 'Workshop K1 Max', 'text', 'maxlength="60" required')}
    <label>SimpleAF machine<select name="machine">${db.machines.map((m) => opt(m.id, m.name, p.machine)).join('')}</select></label>
    ${field('Moonraker URL', 'url', p.url, 'http://192.168.1.50:7125', 'url', 'autocapitalize="none" required')}
    <small>Use the printer’s LAN address and Moonraker port. The server must be able to reach it.</small>
    ${field('API key · optional', 'api_key', '', p.has_key ? 'Saved · leave blank to keep' : 'If required by Moonraker', 'password', 'autocomplete="new-password"')}
    ${p.has_key ? ' <label class="tick"><input type="checkbox" name="clear">Remove saved key</label>' : ''}
    ${group(
      'Camera settings',
      `<p>Leave empty for webcam discovery, or enter complete MJPEG and JPEG URLs.</p>
    ${field('Live stream URL', 'camera_url', p.camera_url, 'http://printer/webcam/?action=stream', 'url')}${field('Snapshot URL', 'snapshot_url', p.snapshot_url, 'http://printer/webcam/?action=snapshot', 'url')}`,
      'camera',
    )}
    ${p.print_code ? note('Changing the machine or server address resets this printer’s custom G-code.') : ''}
    ${formBtn('Save printer', 'printer')}${id ? btn('del-printer', 'Remove printer', 'trash-2', 'wide danger', id) : ''}</form>`,
  )
}
function statusDot() {
  const dot = $('.dot')
  if (dot)
    dot.className =
      'dot ' +
      (status?.online
        ? status.ready
          ? 'online'
          : status.state === 'printing'
            ? 'printing'
            : 'busy'
        : printer()
          ? 'offline'
          : '')
}
function live() {
  const p = printer()
  page.innerHTML =
    title('Live', p ? btn('edit-printer', 'Configure', 'settings-2', 'compact', p.id) : '') +
    (p
      ? `<div class="studio"><div class="stage"><div id="feed" class="feed"></div><div class="headline minor"><h2>${esc(p.name)}</h2>${btn('pick-printer', 'Switch', 'chevron-down', 'link reverse')}</div>
    <p class="annotation">${esc(deviceName(p))}</p><div id="display-message"></div><div id="console"></div></div>
    <div id="sensors">${spinner}</div></div>`
      : empty(
          'radio',
          'Connect your printer',
          'Add a Bambu Lab or SimpleAF printer to see its camera, temperatures and job progress.',
          btn('add-printer', 'Add printer', 'plus', 'primary'),
        ))
  if (p) {
    if (!isBambu(p)) consoleView.mount(p)
    if (status?.id === p.id) drawStatus()
    lastSense = 0
    sense()
  }
}
let sensing = '',
  camTimer
function setCameraFull(full) {
  const feed = $('#feed')
  if (!feed) return
  feed.classList.toggle('full', full)
  const button = $('[data-action="full-cam"]', feed)
  if (!button) return
  const label = full ? 'Exit fullscreen' : 'Expand camera'
  button.setAttribute('aria-label', label)
  button.title = label
  button.innerHTML = i(full ? 'x' : 'expand')
}
function feed(force = false) {
  const el = $('#feed')
  if (!el) return
  const p = printer()
  const key = p.id + '-' + status.camera + '-' + liveStream
  if (!force && el.dataset.key === key) return
  clearTimeout(camTimer)
  el.dataset.key = key
  if (!status.camera) {
    setCameraFull(false)
    el.innerHTML = `<div>${i('video-off', 30)}<p>${isBambu(p) && status.online ? 'Turn on LAN live view in the printer’s settings' : 'Camera unavailable'}</p>${btn('edit-printer', 'Camera settings', 'settings-2', 'compact', p.id)}</div>`
    return
  }
  el.innerHTML = `<img id="camera" alt="Live printer camera"><span class="livepill">${liveStream ? 'LIVE' : 'STILLS'}</span>
    <div class="camtools">${ib('reload-cam', 'refresh-cw', 'Reconnect') + ib('toggle-cam', liveStream ? 'camera' : 'video', liveStream ? 'Use snapshots' : 'Live stream') + ib('full-cam', 'expand', 'Expand camera')}</div>`
  if (el.classList.contains('full')) setCameraFull(true)
  const img = $('#camera')
  const reload = () => {
    if (!img.isConnected || document.hidden) return
    img.src = `/api/printers/${p.id}/camera?snapshot=${!liveStream}&t=${Date.now()}`
  }
  img.onerror = () => {
    if (!img.isConnected) return
    if (liveStream) {
      liveStream = false
      feed(true)
    } else {
      setCameraFull(false)
      el.innerHTML = `<div>${i('video-off', 30)}<p>Couldn’t load the feed.</p>${btn('reload-cam', 'Reconnect', 'refresh-cw', 'compact')}</div>`
    }
  }
  if (!liveStream)
    img.onload = () => {
      camTimer = setTimeout(reload, 1600)
    }
  reload()
}
function drawStatus() {
  const s = status
  if (!$('#sensors') || !s || s.id !== selected) return
  feed()
  $('#display-message').textContent = s.display || ''
  const active = ['printing', 'paused'].includes(s.state)
  const bambuDevice = isBambu(printer())
  const controls = active && s.controls !== false
  const temp = (v, target) =>
    v == null ? '–' : Math.round(v) + '°' + (target ? ' / ' + Math.round(target) + '°' : '')
  const file = db.jobs.find((j) => j.history.some((h) => h.filename === s.filename))?.title || s.filename
  $('#sensors').innerHTML =
    `<section class="panel pad"><div class="headline minor"><span class="pill ${s.ready ? 'ready' : esc(s.state)}">${s.ready ? 'Ready' : statusLabel(s.state)}</span>${ib('sync', 'refresh-cw', 'Refresh status', '', 'icon plain')}</div>
    ${s.message ? note(esc(s.message), 'info', s.online ? '' : 'warn') : ''}
    ${file ? `<h3 class="filename">${esc(file)}</h3>${progress(s.progress * 100)}<div class="below"><strong>${Math.round(s.progress * 100)}%</strong><span>${s.layer ? 'Layer ' + s.layer + (s.layers ? ' / ' + s.layers : '') : s.elapsed != null ? duration(s.elapsed) : ''}</span><span>${s.eta != null ? duration(s.eta) + ' left' : ''}</span></div>` : ''}
    ${controls ? `<div class="row equal gap">${s.state === 'paused' ? btn('control', 'Resume', 'play', 'primary', 'resume') : btn('control', 'Pause', 'pause', '', 'pause')}${btn('control', 'Cancel', 'square', 'danger', 'cancel')}</div>` : ''}
    </section>
    ${monitor.live(printer(), s)}
    ${
      s.online
        ? `<div class="stats${s.nozzles ? ' dual' : ''}">${(s.nozzles ? ['left', 'right'].map((side) => stat('thermometer', side === 'left' ? 'Left nozzle' : 'Right nozzle', temp(s.nozzles[side].now, s.nozzles[side].target))).join('') : stat('thermometer', 'Nozzle', temp(s.nozzle, s.nozzle_target))) + stat('layers', 'Bed', temp(s.bed, s.bed_target)) + stat('box', 'Chamber', temp(s.chamber))}</div>
    <div class="panel pad">${pairs([
      ['Fan', s.fan + '%'],
      ['Speed', s.speed + '%'],
      ...(bambuDevice ? [] : [['Elapsed', duration(s.elapsed)], ['In printer queue', s.queue]]),
    ])}
    <div class="row equal gap">${s.light !== null ? btn('light', s.light ? 'Light off' : 'Light on', 'lightbulb') : ''}${controls ? btn('speed', 'Speed', 'gauge') : ''}</div></div>
    ${bambuDevice ? btn('bambu-account', 'Send prints from Orca', 'monitor', 'wide') : btn('control', 'Emergency stop', 'octagon-alert', 'wide danger', 'emergency_stop')}`
        : ''
    }`
}
async function sense() {
  if (!db || !selected || sensing === selected || document.hidden) return
  const id = selected
  sensing = id
  lastSense = Date.now()
  try {
    const result = await api('printers/' + id + '/status')
    if (id === selected && db) {
      status = result
      statusDot()
      if (route === 'live') drawStatus()
    }
  } catch (e) {
    if (e.status === 401) {
      login()
      return
    }
    if (id === selected) {
      status = null
      statusDot()
      if ($('#sensors'))
        $('#sensors').innerHTML = note('Printer status unavailable. Reconnecting…', 'wifi-off', 'warn')
      if ($('#feed')) {
        $('#display-message').textContent = ''
        setCameraFull(false)
        $('#feed').dataset.key = ''
        $('#feed').innerHTML = 'Feed disconnected'
      }
    }
  } finally {
    if (sensing === id) sensing = ''
  }
}
async function control(
  action,
  params = {},
  confirmed = false,
  id = selected,
  revision = printer()?.revision,
) {
  if (id !== selected || printer()?.revision !== revision)
    throw Error('Printer selection changed. Check the Live tab.')
  await api('printers/' + id + '/control', { action, params, confirmed, revision })
  close()
  toast('Command sent')
  sense()
}
function settings() {
  page.innerHTML =
    title('Settings', ib('back', 'x', 'Close settings')) +
    `<div class="settingsgrid"><div>${passwordButton()}<div class="headline minor"><h2>Printers</h2>${btn('add-printer', 'Add', 'plus', 'link')}</div>
    <section class="panel">${db.printers.map((p) => btn('edit-printer', `<span class="grow">${esc(p.name)}<small>${esc(p.url)}</small></span>${i('chevron-right')}`, 'printer', 'listbtn', p.id) + printCode.button(p)).join('') || btn('add-printer', 'Connect a printer', 'printer', 'listbtn')}${bambuButton()}</section>
    ${monitor.panel()}
    <div class="headline minor"><h2>OrcaSlicer</h2><span class="pill ${db.slicer ? 'ready' : 'failed'}">${db.slicer ? 'Installed' : 'Missing'}</span></div>
    <section class="panel forge-tools">${btn('system','<span class="grow">Workshop health<small>Storage, printers & diagnostics</small></span>'+i('chevron-right',16),'gauge','listbtn')}
    ${btn('bug-logs','<span class="grow">Bug logs<small>Transfer details, errors & reports</small></span>'+i('chevron-right',16),'file-text','listbtn')}</section>
    <div id="systems">${studio.summary()}</div>
    <section class="panel pad"><h3>Printer, process & filament profiles</h3><p>Import JSON or a preset bundle from OrcaSlicer. Only supported values are applied. Imported scripts are excluded. Edit G-code under Printers.</p>${btn('profile', 'Import profiles', 'upload', 'wide')}
    ${db.profiles.map((p) => `<div class="row divided"><span class="grow">${esc(p.name)}<small>${esc(p.type)} · ${p.fields.length} settings</small></span>${ib('del-profile', 'trash-2', 'Delete profile', p.id)}</div>`).join('')}
    ${db.presets.length ? '<h3 class="gap">Saved setups</h3>' : ''}
    ${db.presets.map((p) => `<div class="row divided"><span class="grow">${esc(p.name)}</span>${ib('del-preset', 'trash-2', 'Delete setup', p.id)}</div>`).join('')}</section></div>
    <div><div class="headline minor"><h2>Search sources</h2></div><section class="panel">${featured.preference()}</section><section class="panel pad">${db.providers.map(connections.row).join('')}</section>
    ${group(
      'Connections',
      pairs([
        ['Spoolman', db.spoolman ? 'Configured' : 'Off'],
        ['Discord alerts', db.monitor.discord || db.monitor.saved_hook ? 'Configured' : 'Off'],
        ['Obico camera checks', db.monitor.obico ? 'Configured' : 'Off'],
      ]) +
        db.monitor.issues.map((e) => note(esc(e), 'info', 'warn')).join('') +
        '<p>Manage camera checks and failure alerts under Print monitoring. Spool usage is recorded manually in transfer history.</p>',
      'bell',
    )}
    ${group('Install on your phone', '<p>Open this server over HTTPS. In Safari, choose Share → Add to Home Screen. In Chrome, choose Install app. Use a private network or VPN to reach your workshop.</p>', 'smartphone')}
    ${group(
      'About ForgeSlice',
      `<p>ForgeSlice ${esc(db.version)} · Self-hosted</p>
        <p>Built for the SimpleAF community. Independent of Creality, ELEGOO and OrcaSlicer. Check your printer profile, loaded material and first layer at the machine.</p>
        <div>${link('https://github.com/Addison16/ForgeSlicer/releases/tag/v' + encodeURIComponent(db.version), 'Release notes')}</div>
        <div>${link('https://github.com/Addison16/ForgeSlicer/blob/main/LICENSE', 'Apache 2.0 license')}</div>
        <div>${link('https://pellcorp.github.io/creality-wiki/slicer_settings/', 'SimpleAF slicer settings')}</div>`,
      'info',
    )}
    ${btn('logout', 'Sign out', 'log-out', 'wide')}</div></div>`
}
function confirmDelete(kind, id, noun, more = '') {
  confirmAction(
    'Delete ' + noun + '?',
    'This removes the ' + noun + ' from this server. ' + more,
    'Delete',
    async () => {
      await api(kind + '/' + id, undefined, 'DELETE')
      close()
      await refresh()
      if (kind === 'jobs' && route === 'review') navTo('jobs')
      else render()
    },
    'danger',
  )
}
const nex = createNexprint({
  page, modal, api, esc, i, btn, ib, size, date, note, sheet, report, navTo,
  imported: (m, prepare) => {
    if (!db) return
    db.models.unshift(m)
    if (prepare) startDraft(m)
    else toast('Added to Library')
  },
})
const plateTools = plates({
  api, $, esc, btn, i, size, note, toast, sheet, close, find, pairs, thumb, date,
  selectedDraft:()=>draft, settings:dOptions, db:()=>db, save:()=>updateSetup(),
  submit:submitSlice, redraw:redrawJobs, renderJobs:jobs,
})
const studio = workshop({
  api, $, esc, i, page, btn, ib, sheet, note, size, close, toast, link, confirmAction, report, date, refresh, settings, navTo,
  current: () => db,
  apply: changes => { Object.assign(draft.options, changes); updateSetup('Mobile add-ons') },
  imported: m => { db.models.unshift(m); startDraft(m) },
})
const featured = featuredModels({
  $, api, btn, ib, esc, i, page, navTo, current: () => db, getLS, saveLS, date, thumb,
  openModel: openRemote, nex, toast, report,
})
const monitor = printMonitor({
  $, api, btn, i, opt, esc, sheet, note, close, toast, report, confirmAction, refresh, date,
  current: () => db, selected: () => selected,
  updated: () => {
    if (route === 'settings') settings()
    if (route === 'live') sense()
    monitor.poll(true)
  },
  inspect: id => {
    if (!printer() || selected !== id) choosePrinter(id)
    navTo('live')
  },
})
const consoleView = printerConsole({ $, api, btn, ib, i, esc, sheet, report })
const bambu = bambuPrinters({
  $, api, btn, esc, field, find: (id) => find('printers', id), formBtn, group, i, note, sheet, spinner, control,
  saved: async (p) => {
    await refresh()
    choosePrinter(p.id)
    close()
    navTo('live')
  },
})
const printCode = printCodeUI({
  $, api, btn, esc, find, formBtn, group, i, note, sheet, consoleView, current: () => db,
  saved: (updated, visible) => {
    const p = find('printers', updated.id)
    if (p) Object.assign(p, updated)
    if (!visible) return
    close()
    if (route === 'prepare') updateSetup()
    if (route === 'settings') settings()
    toast(updated.print_code ? 'G-code saved for new slices' : 'SimpleAF defaults restored')
  },
})
const manyfold = manyfoldBrowser({
  $, api, btn, ib, i, esc, empty, page, current: () => db, note, report, openModel: openRemote,
})
const connections = catalogConnections({
  $, api, esc, btn, opt, sheet, toast, close, confirmAction, current: () => db,
  updated: (id, response, visible) => {
    db.providers = response.providers
    db.connections[id] = response.connection
    savedSearch = null
    featured.reset()
    if (source === id && !find('providers', id)?.enabled) source = 'all'
    if (route === 'settings') settings()
    if (id === 'manyfold' && route === 'library' && routeId === 'manyfold') library()
    if (visible && route === 'discover' && !routeId) {
      source = find('providers', id)?.enabled ? id : 'all'
      searchPage = 1
      query = ''
      if (source === 'manyfold') {
        source = 'all'
        return navTo('library/manyfold')
      }
      discover()
    }
  },
})
const actions = {
  'jump-infill': () => {
    $('#infill-controls').scrollIntoView({ block: 'center' })
    $('#infill-range').focus({ preventScroll: true })
  },
  'infill-value': (v) => setInfill(+v),
  'support-mode': setSupports,
  'support-type': setSupports,
  ...monitor.actions,
  ...connections.actions,
  ...manyfold.actions,
  ...printCode.actions,
  ...consoleView.actions,
  'mf-browse': () => navTo('library/manyfold'),
  ...featured.actions,
  'check-file': checkFile,
  ...operations({api,$,esc,btn,sheet,pairs,link,note,date,find,duration,getLS,saveLS,toast,confirmAction}),
  ...studio.actions,
  ...plateTools.actions,
  ...nex.actions,
  'nex-search': () => nex.open(query),
  'retry-search': () => doSearch(false, true),
  'library-search': () => {
    userFilter = 'all'
    localQ = query
    navTo('library')
  },
  usage: usageForm,
  spool: setSpool,
  'choose-spool': chooseSpool,
  close,
  confirm: () => answer(),
  settings: () => navTo('settings'),
  back: () => (history.length > 1 ? history.back() : navTo('discover')),
  discover: () => navTo('discover'),
  library: () => navTo('library'),
  jobs: () => navTo('jobs'),
  prepare: () => navTo('prepare'),
  collection: () => {
    localQ = ''
    userFilter = 'sample'
    navTo('library')
  },
  filter: (v) => {
    userFilter = v
    showLibrary()
  },
  upload: () => $('#upload').click(),
  profile: () => $('#profile').click(),
  source: (v) => {
    const s = find('providers', v)
    if (s?.browser) return nex.open($('#search input').value.trim())
    if (s && !s.enabled && db.connections[v]) return connections.edit(v)
    if (s && !s.enabled) {
      sheet(s.name, note(esc(s.hint)) + btn('settings', 'Open settings', 'settings', 'wide'))
      return
    }
    if (v === 'manyfold' && !$('#search input').value.trim()) return navTo('library/manyfold')
    source = v
    searchPage = 1
    sourcesBar()
    query = $('#search input').value.trim()
    if (query) doSearch()
    else {
      searchSeq++
      homePicks()
      if (!$('#featured')) $('#search input').focus()
    }
  },
  clear: () => {
    query = ''
    searchPage = 1
    $('#search input').value = ''
    searchSeq++
    homePicks()
  },
  next: () => {
    searchPage++
    scrollToTop()
    doSearch()
  },
  prev: () => {
    searchPage--
    scrollToTop()
    doSearch()
  },
  sample: (v) => details(find('samples', v), true),
  local: (v) => details(find('models', v), false),
  remote: (v) => openRemote(entries[v]),
  'take-file': async (v) => {
    const r = activeRemote
    const heading = $('.sheethead', modal)
    const m = await take(r.provider, r.id, r.files[v].id, r.scope)
    if (modal.open && heading?.isConnected) startDraft(m)
  },
  favorite: async (v) => {
    const m = await lookup(v)
    Object.assign(m, await api('models/' + m.id, { favorite: !m.favorite }, 'PATCH'))
    const scroller = pageScroller()
    const y = scroller.scrollTop
    if (modal.open) close()
    if (route === 'library') showLibrary()
    else if (route === 'discover') discover()
    scroller.scrollTop = y
    toast(m.favorite ? 'Saved to favorites' : 'Removed from favorites')
  },
  'edit-model': (v) => editModel(find('models', v)),
  'del-model': (v) => confirmDelete('models', v, 'model', 'Finished G-code will be retained.'),
  'open-model': async (v) => startDraft(await lookup(v)),
  view: (v) => {
    const h = viewer || layerView
    if (v === 'bed') h.fitBed()
    else if (v === 'reset') h.reset()
    else h.view(v)
  },
  color: (v, el) => {
    draft.color = v
    $$('.swatch').forEach((b) => b.classList.toggle('active', el === b))
    transform()
  },
  'reset-transform': () => {
    draft.scale = 1
    draft.rotate = [0, 0, 0]
    draft.options.orientation = 'as-placed'
    updateSetup('Move')
    transform()
  },
  fit: () => {
    const d = viewer.bounds(),
      m = machine(draft.machine)
    if (!d) throw Error('Wait for the preview.')
    draft.scale = Math.min(
      100,
      Math.floor(
        draft.scale * Math.min((m.width - 6) / d[0], (m.depth - 6) / d[1], (m.height - 1) / d[2]) * 10000,
      ) / 10000,
    )
    updateSetup('Move')
    transform()
  },
  'save-preset': () =>
    sheet(
      'Save current setup',
      `<form id="save-preset">${field('Name', 'name', '', 'Everyday PLA', 'text', 'required maxlength="60"')}<p>Includes print settings and selected profiles. Model size and orientation stay with the model.</p>${formBtn('Save setup')}</form>`,
    ),
  'del-profile': (v) =>
    confirmDelete('profiles', v, 'profile', 'Saved setups referencing it will need a replacement.'),
  'del-preset': (v) => confirmDelete('presets', v, 'setup'),
  job: (v) => navTo('review/' + v),
  'cancel-slice': async (v) => {
    await api('jobs/' + v + '/cancel', {})
    await refresh()
    render()
  },
  'del-job': (v) => confirmDelete('jobs', v, 'job', 'Printer-side files are unaffected.'),
  reslice: (v) => {
    const j = find('jobs', v)
    startDraft(find('models', j.model), j)
  },
  'show-transfer': () => activeTransfers.get(routeId)?.(),
  transfer: (v) => transfer(v === 'start'),
  'transfer-live': (id) => {
    close()
    choosePrinter(id)
    navTo('live')
  },
  'slice-mode': sliceMode,
  'expand-slice': expandSlice,
  'layer-edge': (v) => loadLayer(v === 'last' ? Number($('#slider').max) - 1 : 0),
  step: (v) => loadLayer(currentLayer + Number(v)),
  refresh: async () => {
    await refresh()
    render()
  },
  'pick-printer': pickPrinter,
  'choose-printer': (v) => {
    close()
    choosePrinter(v)
    render()
  },
  'add-printer': (v) => printerForm('', v),
  'edit-printer': (v) => printerForm(v),
  'del-printer': (v) => confirmDelete('printers', v, 'printer connection'),
  light: () => control('light', { on: !status.light }),
  ...bambu.actions,
  speed: () =>
    isBambu(printer()) ? bambu.speed(status) : sheet(
      'Print speed',
      `<form id="speed">${field('Speed multiplier · %', 'percent', status.speed, '', 'number', 'min="10" max="150" required')}<p>Adjust within the verified limits of your material and machine.</p>${formBtn('Apply speed')}</form>`,
    ),
  control: (v) => {
    if (v === 'pause') return control(v)
    const { id, revision, name } = printer()
    const [label, msg] = {
      cancel: ['Cancel print', 'The current print will stop.'],
      resume: ['Resume print', 'The machine will resume motion.'],
      emergency_stop: [
        'Emergency stop',
        'Klipper will shut down immediately. A firmware restart will be required.',
      ],
    }[v]
    confirmAction(
      label + '?',
      name + ' · ' + msg,
      label,
      () => control(v, {}, true, id, revision),
      v === 'resume' ? 'primary' : 'danger',
    )
  },
  sync: sense,
  'toggle-cam': () => {
    liveStream = !liveStream
    feed(true)
  },
  'reload-cam': () => {
    liveStream = true
    feed(true)
  },
  'full-cam': () => setCameraFull(!$('#feed').classList.contains('full')),
  password: passwordSheet,
  'reveal-password': (name, button) => {
    const input = button.form.elements.namedItem(name)
    const show = input.type === 'password'
    input.type = show ? 'text' : 'password'
    button.title = show ? 'Hide password' : 'Show password'
    button.setAttribute('aria-label', button.title)
    button.innerHTML = i(show ? 'eye-off' : 'eye')
  },
  logout: async () => {
    await api('logout', {})
    featured.reset()
    nex.forget()
    plateTools.reset()
    studio.forget()
    saveLS('draft', null)
    draft = null
    selected = ''
    status = null
    query = ''
    entries = []
    savedSearch = null
    login()
  },
}
document.addEventListener('click', (e) => {
  const button = e.target.closest('button[data-action]')
  if (button) {
    e.preventDefault()
    task(button, () => actions[button.dataset.action](button.dataset.v, button))
  }
  if (e.target === modal) {
    const rect = modal.getBoundingClientRect()
    if (e.clientY < rect.top || e.clientX < rect.left || e.clientX > rect.right || e.clientY > rect.bottom)
      close()
  }
})
document.addEventListener('submit', (e) => {
  e.preventDefault()
  const form = e.target,
    body = Object.fromEntries(new FormData(form))
  task(e.submitter, async () => {
    switch (form.id) {
      case 'login':
        if ('setup_code' in body) checkPair(body.password, body.confirm_password)
        await api('login', { password: body.password, setup_code: body.setup_code })
        form.reset()
        await refresh()
        render()
        sense()
        if (db.password_mode === 'legacy') passwordSheet()
        break
      case 'password-form':
        checkPair(body.new_password, body.confirm_password)
        await api('password', { current_password: body.current_password, new_password: body.new_password })
        form.reset()
        await refresh()
        render()
        toast('Password saved. Use it in any browser.')
        break
      case 'search':
        query = body.term.trim()
        searchPage = 1
        document.activeElement?.blur()
        await doSearch()
        break
      case 'nex-search':
        nex.search(body.term.trim())
        break
      case 'catalog-form':
        await connections.submit(form, body, e.submitter?.value !== 'save')
        break
      case 'edit-model':
        await api('models/' + form.dataset.id, body, 'PATCH')
        await refresh()
        render()
        break
      case 'slice-form':
        await submitSlice()
        break
      case 'save-preset':
        db.presets.unshift(await api('presets', { name: body.name, options: dOptions() }))
        close()
        updateSetup('Profiles')
        toast('Setup saved')
        break
      case 'transfer':
        await answer(form)
        break
      case 'print-code':
        await printCode.submit(form, body)
        break
      case 'bambu':
        await bambu.submit(form, body)
        break
      case 'bambu-host':
        await bambu.lookup(body.host)
        break
      case 'printer': {
        if (!body.api_key && !body.clear) delete body.api_key
        delete body.clear
        const p = await api('printers', { ...body, id: form.dataset.id })
        await refresh()
        choosePrinter(p.id)
        close()
        if (['review', 'prepare'].includes(route)) render()
        else navTo('live')
        break
      }
      case 'usage': {
        try {
          await api('jobs/' + form.dataset.job + '/usage', {
            spool: Number(body.spool),
            grams: Number(body.grams),
            transfer: form.dataset.transfer,
            confirmed: true,
          })
        } finally {
          close()
          await refresh()
          render()
        }
        toast('Spool updated')
        break
      }
      case 'speed':
        await control('speed', { percent: Number(body.percent) })
        break
    }
  })
})
async function uploadFile(el) {
  if (!el.files.length || busy) return
  busy = true
  const isModel = el.id === 'upload'
  const f = el.files[0]
  el.value = ''
  try {
    if (f.size > (isModel ? 80 : 10) * 1024 * 1024)
      throw Error('File too large. The limit is ' + (isModel ? '80' : '10') + ' MB.')
    const form = new FormData()
    form.append('file', f)
    const view = progressPanel('import', f.name)
    sheet(isModel ? 'Import model' : 'Import profiles', '<div id="progress-slot"></div>')
    $('#progress-slot').replaceWith(view.panel)
    const m = await api(isModel ? 'upload' : 'profiles', form, 'POST', undefined, view.update)
      .finally(view.stop)
    if (isModel) {
      db.models.unshift(m)
      if (view.panel.isConnected) startDraft(m)
    } else {
      await refresh()
      close()
      if (route === 'prepare') updateSetup('Profiles')
      else render()
      toast('Imported ' + m.length + ' profiles')
    }
  } catch (e) {
    if (modal.open) close()
    report(e)
  } finally {
    busy = false
  }
}
document.addEventListener('input', (e) => {
  const el = e.target
  if ((el.id === 'infill-percent' || el.id === 'infill-range') && el.validity.valid) setInfill(el.valueAsNumber)
  if (el.id === 'slider') loadLayer(Number(el.value) - 1)
  if(el.id === 'job-search') plateTools.query(el.value)
  if (el.id === 'localQ') {
    localQ = el.value
    showLibrary()
  }
  if (el.matches('#search input') && !el.value) actions.clear()
})
document.addEventListener('change', (e) => {
  const el = e.target
  if (el.id === 'upload' || el.id === 'profile') {
    uploadFile(el)
    return
  }
  if (!draft || route !== 'prepare' || !el.closest('#slice-form')) return
  if (el.id === 'support-bed') return setSupports('on')
  const { axis, option, profile } = el.dataset
  if (el.id === 'machine') {
    const p = find('printers', el.value)
    draft.printer = p?.id || ''
    draft.machine = p?.machine || el.value
    if (p) choosePrinter(p.id)
    saveLS('machine', draft.machine)
    saveDraft()
    render()
  } else if (el.id === 'plate') {
    draft.plate = el.value
    saveDraft()
    render()
  } else if (el.id === 'scale' && el.validity.valid) {
    draft.scale = +el.value / 100
    transform()
  } else if (axis !== undefined && el.validity.valid) {
    draft.rotate[+axis] = +el.value
    transform()
  } else if (el.id === 'preset' && el.value) {
    draft.spool = null
    draft.options = { ...find('presets', el.value).options }
    updateSetup('Profiles')
  } else if (profile) {
    const preset = find('profiles', el.value)
    if (profile === 'filament_profile') draft.spool = null
    if (preset) Object.assign(draft.options, preset.defaults, { [profile]: el.value })
    else delete draft.options[profile]
    updateSetup('Profiles')
  } else if (option && el.validity.valid) {
    if (option === 'filament') {
      draft.spool = null
      for (const k of ['filament_profile', 'temp', 'bed_temp', 'flow', 'max_flow', 'price'])
        delete draft.options[k]
    }
    const meta = db.options[option]
    draft.options[option] = typeof meta.default === 'number' ? +el.value : el.value
    saveDraft()
    summary()
    if (option === 'filament') updateSetup()
  }
})
let pollingJobs = null
async function poll() {
  if (!db || document.hidden) return
  monitor.poll()
  consoleView.poll()
  if (Date.now() - lastSense > (route === 'live' ? 2100 : 18000)) sense()
  if (route === 'settings' && !modal.open && $('#systems') && Date.now() - (db.lastUpdateCheck || 0) > 15000) {
    const data = db
    db.lastUpdateCheck = Date.now()
    api('updates').then(u => {
      if (data !== db || !$('#systems')) return
      db.updates = u
      $('#systems').innerHTML = studio.summary()
    }).catch(()=>{})
  }
  if (route !== 'jobs' && !db.jobs.some((j) => ['queued', 'slicing'].includes(j.state))) return
  if (pollingJobs === pageCycle) return
  const cycle = pageCycle,
    prev = find('jobs', routeId)
  pollingJobs = cycle
  try {
    const items = await api('jobs')
    if (cycle !== pageCycle || !db) return
    db.jobs = items
    badge()
    if (route === 'jobs') redrawJobs(true)
    if (route === 'review') {
      const job = find('jobs', routeId)
      if (prev?.state !== job?.state) render()
      else if ($('#waiting') && job && prev?.progress !== job.progress) {
        $('#waiting h2').textContent = jobPhase(job)
        $('#waiting progress').value = job.progress
      }
    }
  } catch (e) {
    if (cycle === pageCycle && e.status === 401) login()
  } finally {
    if (pollingJobs === cycle) pollingJobs = null
  }
}
addEventListener('hashchange', render)
document.addEventListener('visibilitychange', () => {
  if (document.hidden) {
    const c = $('#camera')
    if (c) {
      c.onerror = null
      c.removeAttribute('src')
    }
  } else if (db) {
    lastSense = 0
    poll()
    if (route === 'live' && status) feed(true)
  }
})
document.addEventListener('keydown', (e) => {
  if (e.key === 'Escape') setCameraFull(false)
})
addEventListener('online', () => {
  if (!db) boot()
  else poll()
})
async function boot() {
  try {
    await refresh()
    render()
    sense()
    monitor.restore(planReturn)
  } catch (e) {
    if (e.status === 401) login()
    else
      page.innerHTML = empty(
        'wifi-off',
        'Server unavailable',
        esc(e.message),
        btn('refresh', 'Retry', 'refresh-cw'),
      )
  }
}
setInterval(poll, 1250)
if ('serviceWorker' in navigator && isSecureContext)
  navigator.serviceWorker.register('/sw.js').catch(() => {})
boot()
