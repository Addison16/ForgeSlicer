import { pluginGuide } from './plugin-guide.js'
import { bambuAccount } from './bambu.js'
import { desktopView } from './desktop-view.js'
import { DesktopChannel } from './desktop-channel.js'

// Mobile extension manager, opt-in host updates and a single authenticated desktop.
export function workshop(ui) {
  const {
    api,
    $,
    esc,
    i,
    page,
    btn,
    ib,
    sheet,
    note,
    close,
    toast,
    link,
    current,
    confirmAction,
    report,
    date,
    refresh,
    settings,
    apply,
    imported,
    navTo,
  } = ui
  let screen,
    viewport,
    timer,
    keyboard,
    connectTimeout,
    pending,
    projectPath = '',
    cycle = 0
  const hub = 'https://cloud.orcaslicer.com/app/plugins/plugin-hub'
  const guide = 'https://github.com/Addison16/ForgeSlicer/blob/main/docs/updates.md'
  const menu = (action, icon, title, detail, id = '') =>
    btn(
      action,
      '<span class="grow">' +
        esc(title) +
        '<small>' +
        esc(detail) +
        '</small></span>' +
        i('chevron-right', 16),
      icon,
      'listbtn',
      id,
    )
  const plugins = pluginGuide(ui, menu, hub)
  const bambu = bambuAccount(ui, focusDesktop)
  function summary() {
    const { updates: u, addons } = current()
    return (
      '<section class="panel forge-tools">' +
      menu(
        'updates',
        'refresh-cw',
        'OrcaSlicer ' + (u.installed || 'unavailable'),
        u.requested ? 'Update queued' : u.newer ? u.latest + ' available' : 'Updates & rollback',
      ) +
      menu('addons', 'package-open', 'Mobile add-ons', addons.length + ' installed · Browse catalog') +
      menu(
        'studio',
        'monitor',
        'Orca desktop',
        u.studio ? 'Ready · Plug-ins · MakerWorld · Bambu Lab' : 'Check desktop status · Plug-ins',
      ) +
      '</section>'
    )
  }
  function unmount() {
    cycle++
    clearInterval(timer)
    clearTimeout(connectTimeout)
    keyboard?.abort()
    viewport?.destroy()
    viewport = null
    bambu.pause()
    const client = screen
    screen = null
    client?.disconnect()
  }
  // A completed request may refresh its own sheet, never a different or dismissed one.
  let viewRequest = 0
  function captureView() {
    const gen = cycle,
      head = $('#sheet[open] .sheethead'),
      request = ++viewRequest
    return () => gen === cycle && request === viewRequest && head === $('#sheet[open] .sheethead')
  }
  function updates(u) {
    current().updates = u
    const info = u.error
      ? note(esc(u.error), 'triangle-alert', 'warn')
      : u.latest
        ? '<p>Latest stable · ' +
          esc(u.latest) +
          ' · ' +
          link('https://github.com/OrcaSlicer/OrcaSlicer/releases/tag/v' + u.latest, 'Release notes') +
          '</p>'
        : ''
    sheet(
      'OrcaSlicer updates',
      '<div class="version-card"><small>INSTALLED IN DOCKER</small><div class="row"><strong class="grow">' +
        esc(u.installed || 'Unavailable') +
        '</strong>' +
        (u.newer
          ? '<span class="pill ready">Update available</span>'
          : u.latest && u.latest === u.installed
            ? '<span class="pill ready">Up to date</span>'
            : '') +
        '</div>' +
        info +
        '<small>' +
        (u.checked ? 'Checked ' + date(u.checked) : 'No release check yet') +
        '</small></div>' +
        btn('update-setting', 'Check for updates', 'refresh-cw', 'wide', 'check') +
        (u.message ? '<p role="status">' + esc(u.message) + '</p>' : '') +
        (u.helper
          ? u.requested
            ? btn('update-setting', 'Cancel request', 'x', 'wide', 'cancel')
            : (u.newer
                ? btn(
                    'request-switch',
                    'Update to ' + esc(u.latest),
                    'cloud-download',
                    'wide primary',
                    'update',
                  )
                : '') +
              (u.previous
                ? btn('request-switch', 'Roll back to ' + esc(u.previous), 'rotate-ccw', 'wide', 'rollback')
                : '')
          : note(
              'The host timer is offline. For phone updates and rollback, run this in the project folder on Unraid.<pre class="setup-line">bash tools/unraid.sh timer-on</pre>',
              'timer',
            )) +
        '<h3 class="gap">Update policy</h3>' +
        ['off', 'daily', 'auto']
          .map((id, n) => {
            const selected = (u.auto ? 'auto' : u.daily ? 'daily' : 'off') === id
            const disabled = id === 'auto' && (!u.helper || u.studio)
            return btn(
              'update-setting',
              '<span class="grow">' +
                ['Manual checks', 'Notify me in ForgeSlice', 'Update when idle'][n] +
                '</span>' +
                (selected ? i('circle-check') : ''),
              ['mouse-pointer-2', 'bell', 'clock'][n],
              'listbtn',
              id,
              'aria-pressed="' + selected + '" ' + (disabled ? 'disabled' : ''),
            )
          })
          .join('') +
        '<p>Notifications and automatic updates check GitHub daily. Automatic switching pauses while the desktop is running. Offline or busy printers defer updates.</p>' +
        link(guide, 'Unraid setup & recovery'),
    )
  }
  async function change(id) {
    clearInterval(timer)
    const active = captureView()
    const state = await (id ? api('updates/' + id, {}) : api('updates'))
    if (!active()) return
    updates(state)
    if ($('#systems')) $('#systems').innerHTML = summary()
    const pos = location.hash
    timer = setInterval(async () => {
      if (!$('#sheet[open] .version-card') || location.hash !== pos) {
        clearInterval(timer)
        return
      }
      try {
        const card = $('#sheet[open] .version-card'),
          request = viewRequest
        const u = await api('updates')
        if (
          request === viewRequest &&
          card.isConnected &&
          $('#sheet[open] .version-card') === card &&
          JSON.stringify(current().updates) !== JSON.stringify(u)
        ) {
          const top = $('#sheet').scrollTop
          updates(u)
          $('#sheet').scrollTop = top
          if ($('#systems')) $('#systems').innerHTML = summary()
        }
      } catch {
        /* Docker may be restarting. Retry on the next tick. */
      }
    }, 8000)
  }
  const describe = (changes) =>
    Object.entries(changes)
      .map(([key, v]) => (current().options[key]?.label || key) + ' · ' + v)
      .join('   /   ')
  function addons() {
    const { catalog, addons } = current()
    sheet(
      'Mobile add-ons',
      '<p>Tap a tool to review its settings. Apply it to a plate in Prepare. These tools have no file, printer or network access.</p>' +
        (addons.length
          ? '<h3>Installed</h3>' +
            addons
              .map(
                (a) =>
                  '<div class="row divided"><span class="grow">' +
                  esc(a.name) +
                  '<small>' +
                  esc(a.disabled ? 'Incompatible with this version' : describe(a.changes)) +
                  '</small></span>' +
                  ib('remove-addon', 'trash-2', 'Remove ' + a.name, a.id) +
                  '</div>',
              )
              .join('')
          : '') +
        '<h3 class="gap">Explore</h3><section class="panel">' +
        catalog
          .map((a, j) =>
            menu('review-addon', ['layers', 'sun', 'focus', 'zap'][j], a.name, describe(a.changes), j),
          )
          .join('') +
        '</section>' +
        btn('load-addon', 'Import JSON add-on', 'upload', 'wide') +
        btn('studio', 'Orca plug-in store', 'monitor', 'wide') +
        link(guide + '#mobile-add-ons', 'Create a mobile add-on'),
    )
  }
  async function review(entry) {
    const active = captureView()
    const preview = await api('addons/preview', entry)
    if (!active()) return
    pending = preview
    sheet(
      'Review add-on',
      '<h3>' +
        esc(pending.name) +
        '</h3><p>Can change only these settings when you apply it.</p>' +
        Object.entries(pending.changes)
          .map(
            ([k, v]) =>
              '<div class="row divided"><span class="grow">' +
              esc(current().options[k].label) +
              '</span><b>' +
              esc(v) +
              '</b></div>',
          )
          .join('') +
        btn('install-addon', 'Install add-on', 'plus', 'wide primary') +
        btn('addons', 'Back to catalog', '', 'wide'),
    )
  }
  const chooseFile = (accept, onPick) => {
    const el = document.createElement('input')
    el.type = 'file'
    el.accept = accept
    el.onchange = () => {
      if (el.files[0]) onPick(el.files[0]).catch(report)
    }
    el.click()
  }
  async function installed() {
    const list = $('#plugin-list')
    if (!list) return
    try {
      const info = await api('studio/plugins')
      if (list.isConnected) list.innerHTML = plugins.inventory(info)
    } catch (error) {
      if (error.status === 401) return report(error)
      if (list.isConnected) list.innerHTML = plugins.inventory({ available: false })
    }
  }
  function desktopState(info) {
    if (info.locked) return 'locked'
    if (info.studio_state === 'busy' && !screen) return 'busy'
    return info.studio ? 'ready' : info.studio_state || 'external'
  }
  const desktopRequest = (path = 'updates') =>
    api(path, path === 'updates' ? undefined : {}, undefined, AbortSignal.timeout(10000))
  async function showPlugins(key = '', term = $('#sheet[open] .sheethead')?.makerTerm || $('#search input')?.value.trim() || '', start = '') {
    const active = captureView()
    try {
      let info = await desktopRequest()
      if (!active()) return
      const state = desktopState(info)
      if ((state === 'builtin' && (key === 'bambu' || start)) ||
          (state === 'failed' && start) ||
          (['shared', 'shared_failed'].includes(state) && start === 'shared')) {
        const path = start === 'shared' ? 'studio/start?allow_shared=true' : 'studio/start'
        info = { ...info, ...await desktopRequest(path) }
      }
      if (!active()) return
      if (key === 'bambu' && start === 'account' && desktopState(info) === 'ready') {
        close()
        return connect('bambu')
      }
      studioHelp(desktopState(info), key, term, info)
    } catch (e) {
      if (!active()) return
      if (e.status === 401) return report(e)
      studioHelp(e.status === 409 ? 'locked' : 'offline', key, term)
    }
  }
  function connect(key, head) {
    if (key === 'bambu') {
      plugins.start('')
      bambu.open()
      if (screen && $('#desk-status')?.textContent === 'Orca desktop') bambu.mount()
    } else if (head && (key || !screen)) {
      bambu.close()
      plugins.start(key, head.pluginFile, head.makerTerm)
    }
    if (!screen) navTo('desktop')
  }
  function studioHelp(state, key, term, info, until = Date.now() + 150000) {
    if (info) {
      Object.assign(current().updates, info)
      if ($('#systems')) $('#systems').innerHTML = summary()
    }
    if (state === 'ready' && key === 'bambu' && !screen) {
      close()
      return connect('bambu')
    }
    sheet(
      plugins.title(key),
      plugins.content(key, state, term) +
        '<p>' + link(guide + '#desktop-plug-ins', 'Setup & compatibility') + '</p>',
    )
    if (key === 'maker') $('#sheet .sheethead').makerTerm = term
    if (state === 'ready') return installed()
    if (!['starting', 'external'].includes(state)) return
    const active = captureView()
    const check = async () => {
      if (!active()) return
      try {
        const next = await desktopRequest()
        if (!active()) return
        const status = desktopState(next)
        if (status !== state) return studioHelp(status, key, term, next, until)
      } catch (e) {
        if (!active()) return
        if (e.status === 401) return report(e)
        return studioHelp('offline', key, term)
      }
      if (Date.now() >= until) return studioHelp('timeout', key, term)
      setTimeout(check, 2000)
    }
    setTimeout(check, 1500)
  }
  async function exchange() {
    const active = captureView()
    const files = await api('studio/exchange')
    if (!active()) return
    const item = (f) => {
      const pkg = /\.(py|whl)$/i.test(f.name)
      return `<div class="row divided file-item"><span class="grow"><strong>${esc(f.name)}</strong><small>${pkg ? 'Plug-in copy' : 'Model'} · ${ui.size(f.size)}</small></span>
       ${pkg ? '' : ib('studio-import', 'download', 'Import geometry from ' + f.name, f.id)}
       ${ib('discard-file', 'trash-2', 'Remove exchange copy of ' + f.name, f.id, 'icon danger')}</div>`
    }
    sheet(
      'Exchange files',
      '<p>Use /exchange in Orca. Files appear a few seconds after saving. Import geometry with the download arrow.</p>' +
        (screen ? btn('desk-path', 'Type /exchange/ in Orca', 'folder-open', 'wide') : '') +
        (screen && projectPath ? btn('desk-file', 'Type project path', 'file-box', 'wide') : '') +
        (files.length ? files.map(item).join('') : note('No files in the exchange yet.')) +
        btn('exchange', 'Refresh files', 'refresh-cw', 'wide') +
        '<h3 class="gap">From ForgeSlice</h3><p>Copy a library original or build an editable 3MF from Prepare. Check any embedded settings before opening outside ForgeSlice.</p>' +
        (current()
          .models.map((m) => menu('studio-export', 'upload', m.title, m.original, m.id))
          .join('') || '<p>Your library is empty.</p>'),
    )
    $('#sheet .sheethead').files = files
  }
  async function inspectPlugin(file) {
    const active = captureView()
    if (!file.size || file.size > 32 * 1024 * 1024) throw Error('Choose a nonempty .py or .whl up to 32 MB.')
    const data = new FormData()
    data.set('file', file)
    const [result, status] = await Promise.all([api('studio/inspect', data), api('updates')])
    if (!active()) return
    sheet(
      'Plug-in review',
      `<div class="version-card plug-file"><small>${result.tag ? 'WHEEL · PLATFORM MATCH' : 'PYTHON SOURCE'}</small>
        <h3>${esc(result.name)}</h3><p>${ui.size(result.size)} · Python ${esc(result.python || 'unknown')} · Linux x86-64</p>
        ${result.tag ? '<small>' + esc(result.tag) + '</small>' : ''}</div>
       <details class="fingerprint"><summary>SHA-256 fingerprint</summary><code>${esc(result.sha256)}</code></details>` +
        note(
          'Only the file format and available platform metadata were checked. No code ran. Confirm the author and review permissions in Orca.',
          'lock-keyhole',
        ) +
        (status.studio
          ? btn('confirm-plugin', 'Copy to desktop', 'upload', 'wide primary')
          : note('Start the desktop before copying this file.')) +
        btn('studio', 'Back to desktop settings', '', 'wide'),
    )
    data.set('sha256', result.sha256)
    $('#sheet .sheethead').upload = data
  }
  async function makerReview() {
    const active = captureView()
    const [result, status] = await Promise.all([api('studio/makerworld'), api('updates')])
    if (!active()) return
    sheet('Review MakerWorld Tab',
      `<div class="version-card plug-file"><small>COMMUNITY PLUG-IN · ${esc(result.version)}</small>
        <h3>MakerWorld Tab</h3><p>Royrdan · Linux · Python</p>
        ${link(result.source, 'Read the exact source')}</div>
        <p>Browse and search in a new Orca tab. Downloads can require a separate Bambu sign-in. Use File → Open for downloaded models in Docker.</p>
        ${note('Unofficial plug-in. It can access desktop files and cloud credentials, use the network and request process access. Only install it if you trust the author.', 'lock-keyhole')}
        <details class="fingerprint"><summary>SHA-256 fingerprint</summary><code>${esc(result.sha256)}</code></details>
        <p>ForgeSlice checks the download against this fingerprint and copies it to /exchange. You decide whether to install it in Orca.</p>` +
        (status.studio ? btn('confirm-maker', 'Download & copy', 'download', 'wide primary', result.sha256) :
          note('Start the desktop before copying this plug-in.')) +
        btn('plugin-help', 'Back to MakerWorld', 'arrow-left', 'wide', 'maker'),
    )
  }
  async function copyPlugin(digest) {
    const active = captureView()
    const data = digest ? new FormData() : $('#sheet .sheethead').upload
    if (digest) data.set('sha256', digest)
    const result = await api(digest ? 'studio/makerworld' : 'studio/plugin', data)
    if (!active()) return
    sheet(
      'Plug-in copied',
      note('Open Plugins → Install local plugin. With the file picker open, tap Next and Type path in the guide.') +
        '<pre class="setup-line">/exchange/' + esc(result.name) + '</pre>' +
        btn('connect-studio', 'Guide me in Orca', 'monitor', 'wide primary', 'local'),
    )
    $('#sheet .sheethead').pluginFile = result.name
  }
  function shortcut(letter) {
    screen.sendKey(0xffe3, 'ControlLeft', true)
    screen.sendKey(letter.charCodeAt(0), 'Key' + letter.toUpperCase())
    screen.sendKey(0xffe3, 'ControlLeft', false)
  }
  function locationField(path) {
    close()
    if (!screen) return
    const target = screen
    shortcut('l')
    setTimeout(() => {
      if (screen === target) type(path)
    }, 180)
  }
  function type(text) {
    if (!screen) return
    for (const ch of text) {
      const cp = ch.codePointAt(0)
      if (cp >= 32) screen.sendKey(cp < 256 ? cp : 0x1000000 + cp)
    }
  }
  function focusDesktop(area, bounds) {
    viewport?.focus(area, bounds)
  }
  function fitKeyboard(field) {
    const viewport = window.visualViewport
    if (!viewport) return
    const desktop = $('.studio-screen')
    keyboard = new AbortController()
    const options = { signal: keyboard.signal }
    const fit = () => {
      // iOS can leave the layout viewport behind its keyboard.
      const typing = field === document.activeElement && viewport.scale === 1 &&
        viewport.height < window.innerHeight - 80
      desktop.classList.toggle('typing', typing)
      desktop.style.height = typing ? viewport.height + 'px' : ''
      desktop.style.top = typing ? viewport.offsetTop + 'px' : ''
    }
    viewport.addEventListener('resize', fit, options)
    viewport.addEventListener('scroll', fit, options)
    field.addEventListener('focus', fit, options)
    field.addEventListener('blur', fit, options)
  }
  async function desktop() {
    const gen = cycle
    page.innerHTML =
      '<div class="studio-screen"><div class="studio-bar">' +
      ib('leave-studio', 'arrow-left', 'Disconnect') +
      '<span class="grow truncate" id="desk-status">Connecting…</span>' +
      btn('desk-mode', 'Pan', '', 'compact', '', 'aria-label="Pan the view" aria-pressed="false"') +
      ib('desk-scale', 'minus', 'Zoom out', 'out') +
      btn('zoom', 'Zoom', '', 'compact') +
      ib('desk-scale', 'plus', 'Zoom in', 'in') +
      ib('exchange', 'folder-open', 'Exchange models') +
      ib('studio', 'circle-help', 'Plug-in help') +
      '</div><div id="desktop-view"><div id="desk-surface"></div></div><div><div id="desk-coach" aria-live="polite"></div><div class="studio-bar">' +
      '<input type="password" placeholder="Type or paste" aria-label="Type or paste into Orca" autocomplete="off" id="desk-type" autocapitalize="none" autocorrect="off" spellcheck="false" disabled>' +
      btn('desk-key', 'Esc', '', 'compact', '65307') +
      btn('desk-key', 'Tab', '', 'compact', '65289') +
      ib('desk-key', 'arrow-left', 'Backspace', '65288') +
      btn('desk-key', 'Enter', '', 'compact', '65293') +
      '</div></div></div>'
    plugins.coach()
    const disconnected = (message) => {
      if (gen !== cycle || !$('#desk-status')) return
      clearTimeout(connectTimeout)
      bambu.pause()
      viewport?.destroy()
      viewport = null
      $('#desk-coach').replaceChildren()
      $('#desk-type').value = ''
      $('#desk-type').disabled = true
      screen = null
      $('#desk-status').textContent = 'Offline'
      $('#desktop-view').innerHTML =
        '<div class="desk-error" role="alert"><p>' + esc(message) + '</p>' +
        btn('connect-studio', 'Reconnect', 'refresh-cw') +
        '</div>'
    }
    let RFB
    try {
      RFB = (await import('./novnc/core/rfb.js')).default
    } catch {
      return disconnected('The Orca viewer didn’t load. Reload ForgeSlice and open the desktop again.')
    }
    if (gen !== cycle) return
    const url = new URL('/api/studio/screen', location.href)
    url.protocol = location.protocol === 'https:' ? 'wss:' : 'ws:'
    function attempt(channel = null) {
      let connected = false, rfb
      const failed = () => {
        if (gen !== cycle || (rfb && screen !== rfb)) return
        clearTimeout(connectTimeout)
        screen = null
        // Switch transports only before sign-in can begin. Never replay input
        // or take over an existing connection after an established screen drops.
        if (!connected && !channel) {
          $('#desk-status').textContent = 'Trying again…'
          $('#desktop-view').innerHTML = '<div id="desk-surface"></div>'
          return attempt(new DesktopChannel())
        }
        if (channel?.status === 401) return report({ status: 401 })
        const reasons = {
          403: 'Open ForgeSlice at its usual address. The server rejected this desktop connection.',
          409: 'Orca is open on another screen. Disconnect there, then reconnect here.',
          423: 'ForgeSlice is updating. Reconnect when the update finishes.',
          503: 'The Orca desktop isn’t ready. Check Orca desktop in Settings and try again.',
        }
        disconnected(reasons[channel?.status] || (connected
          ? 'Lost the connection to Orca. Reconnect to return to the desktop.'
          : 'Couldn’t connect to Orca. Check your connection to ForgeSlice and try again.'))
      }
      try {
        rfb = screen = new RFB($('#desk-surface'), channel || url.href)
        rfb.scaleViewport = true
        rfb.focusOnClick = true
        connectTimeout = setTimeout(() => {
          if (gen !== cycle || screen !== rfb || connected) return
          rfb.disconnect()
          failed()
        }, channel ? 20000 : 8000)
        rfb.addEventListener('connect', () => {
          if (gen !== cycle || screen !== rfb) return
          clearTimeout(connectTimeout)
          connected = true
          $('#desk-status').textContent = 'Orca desktop'
          $('#desk-type').disabled = false
          $('#desktop-view').insertAdjacentHTML('beforeend', '<div id="desk-pan" hidden></div>')
          viewport = desktopView($('#desktop-view'), rfb, () => {
            // The login form is pixels on a canvas. iOS needs a native input
            // focused inside the tap, after noVNC finishes its mouse release.
            if (bambu.loginVisible()) $('#desk-type').focus({ preventScroll: true })
          })
          bambu.mount()
          if (projectPath) toast('Choose File → Open, then the folder button → Type project path.')
        })
        rfb.addEventListener('disconnect', failed)
        channel?.start()
      } catch {
        channel?.close()
        failed()
      }
    }
    attempt()
    const field = $('#desk-type')
    fitKeyboard(field)
    // Keep the phone keyboard open when advancing to the next Orca field.
    for (const key of document.querySelectorAll('[data-action="desk-key"]'))
      key.addEventListener('pointerdown', e => e.preventDefault())
    field.addEventListener('input', (e) => {
      if (!screen || e.isComposing) return
      if (e.inputType === 'deleteContentBackward') screen.sendKey(65288)
      else type(field.value)
      field.value = ''
    })
    field.addEventListener('keydown', (e) => {
      if (!screen || e.isComposing) return
      if (e.key === 'Tab') {
        e.preventDefault()
        if (e.shiftKey) screen.sendKey(0xffe1, 'ShiftLeft', true)
        screen.sendKey(65289)
        if (e.shiftKey) screen.sendKey(0xffe1, 'ShiftLeft', false)
      } else if (['Enter', 'Backspace'].includes(e.key)) {
        e.preventDefault()
        screen.sendKey(e.key === 'Enter' ? 65293 : 65288)
      }
    })
  }
  return {
    forget() {
      projectPath = ''
      pending = null
      bambu.close()
      plugins.start('')
    },
    summary,
    showPlugins,
    unmount,
    desktop,
    actions: {
      updates: () => change(''),
      'update-setting': (v) =>
        v === 'auto'
          ? confirmAction(
              'Enable automatic updates?',
              'Your Unraid timer will rebuild Docker for stable Orca releases, then restart ForgeSlice when idle. The previous image is retained.',
              'Enable',
              () => change(v),
            )
          : change(v),
      'request-switch': (v) =>
        confirmAction(
          v === 'update' ? 'Update OrcaSlicer?' : 'Restore the previous image?',
          'Save any desktop work and disconnect first. The host will restart the containers when idle. Data volumes remain in place. Rollback also disables automatic updates.',
          'Queue restart',
          () => change(v),
        ),
      addons,
      'review-addon': (id) => review(current().catalog[id]),
      'install-addon': async () => {
        const active = captureView()
        await api('addons', pending)
        await refresh()
        if (!active()) return
        settings()
        addons()
        toast('Installed for use in Prepare')
      },
      'remove-addon': async (id) => {
        const active = captureView()
        await api('addons/' + id, undefined, 'DELETE')
        await refresh()
        if (!active()) return
        settings()
        addons()
      },
      'load-addon': () =>
        chooseFile('.json', async (file) => {
          if (file.size > 16384) throw Error('Choose a ForgeSlice JSON file under 16 KB.')
          let entry
          try {
            entry = JSON.parse(await file.text())
          } catch {
            throw Error('Choose a valid ForgeSlice add-on JSON file.')
          }
          await review(entry)
        }),
      'apply-addon': (id) => {
        const entry = current().addons.find((a) => a.id === id)
        if (!entry || entry.disabled) throw Error('This add-on is unavailable.')
        confirmAction('Apply ' + entry.name + '?', describe(entry.changes), 'Apply', () => {
          close()
          apply(entry.changes)
          toast('Applied to this plate')
        })
      },
      studio: () => showPlugins(),
      'bambu-account': () => showPlugins('bambu', '', 'account'),
      'start-studio': key => showPlugins(key, undefined, 'builtin'),
      'start-shared': key => showPlugins(key, undefined, 'shared'),
      'retry-studio': key => showPlugins(key),
      'bambu-step': bambu.show,
      'bambu-browser': bambu.browser.open,
      'bambu-finish': () => bambu.browser.finish(),
      'bambu-cancel': () => bambu.browser.finish(true),
      'plugin-help': key => showPlugins(key),
      'plugin-refresh': installed,
      'maker-review': makerReview,
      'confirm-maker': digest => copyPlugin(digest),
      'guide-step': delta => plugins.coach(Number(delta)),
      'guide-end': () => {
        bambu.close()
        plugins.start('')
      },
      'guide-key': action => {
        if (!screen || $('#desk-status')?.textContent !== 'Orca desktop') return toast('Connect to Orca first.')
        if (action === 'prefs') shortcut('p')
        if (action === 'search') type(plugins.search())
        if (action === 'path' && plugins.path()) locationField(plugins.path())
      },
      'connect-studio': key => {
        const head = $('#sheet[open] .sheethead')
        if (!head && !screen && bambu.active()) return showPlugins('bambu', '', 'account')
        close()
        connect(key, head)
      },
      'leave-studio': () => {
        bambu.close()
        plugins.start('')
        navTo('settings')
      },
      'stage-plugin': () => chooseFile('.py,.whl', inspectPlugin),
      'confirm-plugin': () => copyPlugin(),
      'visit-project': (name) => {
        if (!/^ForgeSlice-[0-9a-f]{10}\.3mf$/.test(name)) return
        bambu.close()
        plugins.start('')
        projectPath = '/exchange/' + name
        close()
        navTo('desktop')
      },
      'discard-file': (id) => {
        const entry = $('#sheet .sheethead').files.find((f) => f.id === id)
        confirmAction(
          'Remove exchange copy?',
          entry.name + ' will be removed from /exchange. The library and installed plug-ins are unaffected.',
          'Remove',
          async () => {
            const active = captureView()
            await api('studio/exchange/' + id, undefined, 'DELETE')
            if (active()) await exchange()
          },
          'danger',
        )
      },
      exchange,
      'studio-export': async (id) => {
        const result = await api('studio/export/' + id, {})
        toast('Copied to /exchange/' + result.name)
      },
      'studio-import': async (id) => {
        const active = captureView()
        const m = await api('studio/import/' + id, {})
        if (!active()) {
          await refresh()
          return
        }
        close()
        imported(m)
      },
      'desk-path': () => locationField('/exchange/'),
      'desk-file': () => locationField(projectPath),
      'desk-key': (id) => screen?.sendKey(+id),
      zoom: () => viewport?.toggle(),
      'desk-scale': value => viewport?.adjust(value === 'in' ? 1.5 : 1 / 1.5),
      'desk-mode': () => viewport?.mode(),
    },
  }
}
