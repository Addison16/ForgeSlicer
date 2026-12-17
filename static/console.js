// Keep only the current printer's recent Moonraker messages in this Live view.
export function printerConsole({ $, api, btn, ib, i, esc, sheet, report }) {
  const clock = new Intl.DateTimeFormat(undefined, {
    hour: '2-digit',
    minute: '2-digit',
    second: '2-digit',
    hourCycle: 'h23',
  })
  let state = null

  function section(big) {
    return `<section id="${big ? 'console-expanded' : 'console-inline'}" class="printer-console">
      <div class="console-bar">
        ${
          big
            ? `<strong class="grow truncate">${esc(state.printer.name)}</strong>`
            : btn(
                'console-toggle',
                `Console ${i('chevron-down', 16)}`,
                'messages-square',
                'console-title',
                '',
                'aria-expanded="true"',
              )
        }
        <span class="console-state" role="status"></span>
        ${ib('console-hold', 'pause', 'Pause console updates', '', 'icon plain')}
        ${big ? '' : ib('console-expand', 'expand', 'Expand printer console', '', 'icon plain')}
      </div>
      ${
        big
          ? `<div class="console-filters"><input type="search" aria-label="Search console" placeholder="Search console" maxlength="100" autocapitalize="none">
        <select aria-label="Filter console"><option value="">All</option><option value="alert">Alerts</option><option value="command">Commands</option><option value="response">Replies</option></select></div>`
          : ''
      }
      <div class="console-error" role="status"></div>
      <div class="console-lines" role="log" tabindex="0" aria-label="Recent printer messages" aria-live="off"></div>
      ${big ? '<small>Read only · Last 100 Moonraker entries. Scroll up to hold, then tap Follow for the latest.</small>' : ''}
    </section>`
  }

  function bind(panel) {
    const log = $('.console-lines', panel)
    $('input', panel)?.addEventListener('keydown', (e) => {
      if (e.key === 'Enter') {
        e.preventDefault()
        e.target.blur()
      }
    })
    log.addEventListener('scroll', () => {
      if (!state || state.held || !log.clientHeight) return
      if (log.scrollHeight - log.scrollTop - log.clientHeight > 12) hold(true)
    })
    for (const el of panel.querySelectorAll('select,input')) el.addEventListener('input', () => render(panel))
    render(panel)
    bar(panel)
  }

  function bar(panel) {
    const { held, error, version, folded } = state
    const tag = $('.console-state', panel)
    const small = panel.id === 'console-inline'
    const hidden = small && folded
    tag.textContent = hidden ? '' : error ? 'Offline' : held ? 'Held' : version ? 'Live' : 'Connecting'
    tag.classList.toggle('online', !hidden && !error && !held && !!version)
    const pause = $('[data-action=console-hold]', panel)
    pause.innerHTML = held ? 'Follow' : i('pause', 18)
    pause.title = held ? 'Follow latest printer messages' : 'Pause console updates'
    pause.setAttribute('aria-label', pause.title)
    pause.hidden = hidden
    if (small) {
      $('.console-title', panel).setAttribute('aria-expanded', String(!hidden))
      panel.classList.toggle('folded', hidden)
    }
    const notice = $('.console-error', panel)
    notice.textContent = error
  }

  function render(panel) {
    const filter = $('select', panel)?.value || ''
    const query = $('input', panel)?.value.toLowerCase().trim() || ''
    const rows = state.entries.filter(
      (entry) =>
        (!filter || filter === entry.kind) && (!query || entry.message.toLowerCase().includes(query)),
    )
    const log = $('.console-lines', panel)
    log.innerHTML =
      rows
        .map((entry) => {
          const when = new Date(entry.time * 1000)
          const glyph = entry.kind === 'command' ? '›' : entry.kind === 'alert' ? '!' : '‹'
          return `<div class="console-entry ${entry.kind}"><time datetime="${when.toISOString()}">${esc(clock.format(when))}</time><b aria-hidden="true">${glyph}</b><span>${esc(entry.message)}</span></div>`
        })
        .join('') ||
      `<p>${query || filter ? 'No matching messages' : state.error ? 'No recent messages' : state.version ? 'Waiting for printer messages…' : 'Reading console…'}</p>`
    log.scrollTop = log.scrollHeight
  }

  function panels(repaint = false) {
    for (const panel of document.querySelectorAll('.printer-console')) {
      bar(panel)
      if (repaint) render(panel)
    }
  }

  async function poll(force = false) {
    const s = state
    if (s && !s.host.isConnected) {
      state = null
      return
    }
    if (
      !s ||
      s.pending ||
      s.held ||
      s.stale ||
      s.folded ||
      document.hidden ||
      (!force && Date.now() < s.next)
    )
      return
    s.pending = true
    try {
      const params = new URLSearchParams({ revision: s.printer.revision, since: s.version })
      const data = await api('printers/' + s.printer.id + '/console?' + params)
      if (state !== s || !s.host.isConnected || s.held || s.folded) return
      s.error = ''
      s.version = data.version
      if (data.entries) s.entries = data.entries
      panels(!!data.entries)
    } catch (e) {
      if (state !== s || !s.host.isConnected || s.held || s.folded) return
      if (e.status === 401) return report(e)
      s.stale = [404, 409].includes(e.status)
      s.error = s.stale ? 'Printer changed. Reload the app to reconnect.' : 'Console unavailable. Retrying…'
      if (s.stale) s.entries = []
      panels(!s.version || s.stale)
    } finally {
      s.pending = false
      s.next = Date.now() + (s.error ? 7000 : 2000)
    }
  }

  function hold(value) {
    state.held = value
    panels(!value)
    if (!value) poll(true)
  }

  window.addEventListener('resize', () => {
    if (!state || state.held) return
    for (const log of document.querySelectorAll('.console-lines')) log.scrollTop = log.scrollHeight
  })

  return {
    mount(printer, host = $('#console')) {
      state = { printer, host, entries: [], version: '', next: 0, error: '', held: false, folded: false }
      host.innerHTML = section(host.id === 'editor-console')
      bind(host.firstElementChild)
      poll(true)
    },
    unmount() {
      state = null
    },
    poll,
    actions: {
      'console-toggle': () => {
        state.folded = !state.folded
        panels(!state.folded)
        if (!state.folded) poll(true)
      },
      'console-hold': () => hold(!state.held),
      'console-expand': () => {
        state.folded = false
        sheet('Printer console', section(true))
        bind($('#console-expanded'))
        panels()
        poll(true)
      },
    },
  }
}
