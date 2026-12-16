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
    timer,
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
        u.studio ? 'Open desktop · Plug-ins & OrcaCloud' : 'Check desktop status · Plug-ins',
      ) +
      '</section>'
    )
  }
  function unmount() {
    cycle++
    clearInterval(timer)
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
  function studioHelp(ready) {
    sheet(
      'Orca desktop',
      (ready
        ? btn('connect-studio', 'Open desktop', 'monitor', 'wide primary')
        : note('Orca starts with ForgeSlice. Checking for the desktop automatically…', 'monitor') +
          '<p>If it stays offline, run this in the project folder on your Docker host.</p><pre class="setup-line">docker compose up -d --no-deps --no-build --pull never studio</pre>' +
          btn('studio', 'Check again', 'refresh-cw', 'wide')) +
        '<p>Browse on your phone, then use the same OrcaCloud account in the desktop Plugins window. Choose Linux x86-64 or universal builds.</p>' +
        '<a class="button wide" href="' +
        hub +
        '" target="_blank" rel="noopener noreferrer">' +
        i('globe') +
        'OrcaCloud Plugin Hub ' +
        i('arrow-up-right', 16) +
        '</a>' +
        btn('stage-plugin', 'Check a local plug-in', 'file-up', 'wide') +
        (ready ? btn('exchange', 'Manage exchange files', 'folder-open', 'wide') : '') +
        note(
          'Use trusted plug-ins only. They run in the desktop container with network access. Their changes do not run in the mobile slice queue.',
          'lock-keyhole',
        ) +
        '<p>Rotate your phone for more space. Tap Zoom to pan. The desktop and account stay open after you disconnect.</p>' +
        link(guide, 'Setup & compatibility'),
    )
    if (ready) return
    const active = captureView()
    const check = async () => {
      if (!active()) return
      if (!document.hidden) {
        try {
          const state = await api('updates')
          if (!active()) return
          if (state.studio) {
            current().updates = state
            if ($('#systems')) $('#systems').innerHTML = summary()
            studioHelp(true)
            return
          }
        } catch (e) {
          if (e.status === 401 && active()) return report(e)
        }
      }
      if (active()) setTimeout(check, 4000)
    }
    setTimeout(check, 3000)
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
  function locationField(path) {
    close()
    if (!screen) return
    const target = screen
    screen.sendKey(0xffe3, 'ControlLeft', true)
    screen.sendKey(108, 'KeyL')
    screen.sendKey(0xffe3, 'ControlLeft', false)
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
  async function desktop() {
    const gen = cycle
    page.innerHTML =
      '<div class="studio-screen"><div class="studio-bar">' +
      ib('leave-studio', 'arrow-left', 'Disconnect') +
      '<span class="grow truncate" id="desk-status">Connecting…</span>' +
      btn('zoom', 'Zoom', 'expand', 'compact') +
      ib('exchange', 'folder-open', 'Exchange models') +
      ib('studio', 'circle-help', 'Plug-in help') +
      '</div><div id="desktop-view"></div><div class="studio-bar">' +
      '<input type="password" placeholder="Type here" aria-label="Type into Orca" autocomplete="off" id="desk-type" autocapitalize="none" spellcheck="false">' +
      btn('desk-key', 'Esc', '', 'compact', '65307') +
      btn('desk-key', 'Tab', '', 'compact', '65289') +
      ib('desk-key', 'arrow-left', 'Backspace', '65288') +
      btn('desk-key', 'Enter', '', 'compact', '65293') +
      '</div></div>'
    const disconnected = () => {
      if (gen !== cycle || !$('#desk-status')) return
      $('#desk-status').textContent = 'Offline'
      $('#desktop-view').innerHTML =
        '<div class="desk-error"><p>Desktop disconnected. Close other sessions and check the server.</p>' +
        btn('connect-studio', 'Reconnect', 'refresh-cw') +
        '</div>'
    }
    try {
      const { default: RFB } = await import('./novnc/core/rfb.js')
      if (gen !== cycle) return
      const url = new URL('/api/studio/screen', location.href)
      url.protocol = location.protocol === 'https:' ? 'wss:' : 'ws:'
      const rfb = (screen = new RFB($('#desktop-view'), url.href))
      rfb.scaleViewport = true
      rfb.focusOnClick = true
      rfb.addEventListener('connect', () => {
        if (gen !== cycle) return
        $('#desk-status').textContent = 'Orca desktop'
        if (projectPath) toast('Choose File → Open, then the folder button → Type project path.')
      })
      rfb.addEventListener('disconnect', disconnected)
      const field = $('#desk-type')
      field.addEventListener('input', (e) => {
        if (e.isComposing) return
        if (e.inputType === 'deleteContentBackward') screen.sendKey(65288)
        else type(field.value)
        field.value = ''
      })
      field.addEventListener('keydown', (e) => {
        if (['Enter', 'Backspace'].includes(e.key)) {
          e.preventDefault()
          screen.sendKey(e.key === 'Enter' ? 65293 : 65288)
        }
      })
    } catch {
      disconnected()
    }
  }
  return {
    forget() {
      projectPath = ''
      pending = null
    },
    summary,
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
      studio: async () => {
        const active = captureView()
        const info = await api('updates')
        if (active()) studioHelp(info.studio)
      },
      'connect-studio': () => {
        close()
        navTo('desktop')
      },
      'leave-studio': () => navTo('settings'),
      'stage-plugin': () => chooseFile('.py,.whl', inspectPlugin),
      'confirm-plugin': async () => {
        const active = captureView()
        const result = await api('studio/plugin', $('#sheet .sheethead').upload)
        if (!active()) return
        sheet(
          'Plug-in copied',
          note(
            'In the desktop Plugins window, choose Install local plugin and select the file below. Review its permissions before enabling.',
          ) +
            '<pre class="setup-line">/exchange/' +
            esc(result.name) +
            '</pre>' +
            btn('connect-studio', 'Open desktop', 'monitor', 'wide primary'),
        )
      },
      'visit-project': (name) => {
        if (!/^ForgeSlice-[0-9a-f]{10}\.3mf$/.test(name)) return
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
      zoom: (_, b) => {
        if (!screen) return
        const zoom = screen.scaleViewport
        screen.scaleViewport = !zoom
        screen.clipViewport = zoom
        screen.dragViewport = zoom
        b.innerHTML = i(zoom ? 'focus' : 'expand') + (zoom ? 'Fit' : 'Zoom')
      },
    },
  }
}
