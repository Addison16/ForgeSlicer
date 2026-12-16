// Model metadata only. Open the normal detail/file picker before downloading.
export function featuredModels(ui) {
  const { $, api, btn, ib, esc, i, page, navTo, current, getLS, saveLS, date, thumb, openModel, nex, toast } =
    ui
  const enabled = () => getLS('featured', true)
  const sources = () => current().providers.filter((p) => p.enabled && p.featured)
  const pending = new Map()
  let selected = 'all'
  function request(id, refresh) {
    if (!pending.has(id)) {
      const promise = api('featured/' + id + (refresh ? '?refresh=true' : '')).finally(() => {
        if (pending.get(id) === promise) pending.delete(id)
      })
      pending.set(id, promise)
    }
    return pending.get(id)
  }
  function preview() {
    return `<section id="featured" aria-label="Featured models">
      <div class="headline minor"><h2>Featured models</h2>
        <div class="row">${ib('feature-prev', 'chevron-left', 'Previous models', '', 'icon plain step-feed')}
        ${ib('feature-next', 'chevron-right', 'Next models', '', 'icon plain step-feed')}
        ${btn('feature-all', 'View all', 'chevron-right', 'link reverse')}</div></div>
      <div class="feature-scroll" id="pick-list"></div><div class="feature-status" role="status"></div></section>`
  }
  function card(model, site, full) {
    const { title, creator, id } = model
    const label = site.id === 'github' ? 'GitHub · ForgeSlice pick' : site.name
    return btn(
      'feature-open',
      thumb(model) +
        `<span class="feature-origin">${esc(label)}</span>
       <span class="feature-title">${esc(title)}</span>
       <span class="feature-creator">${esc(creator || site.name)}</span>`,
      '',
      'feature-card' + (full ? ' small-card' : ''),
      site.id + '/' + id,
    )
  }
  function gallery(refresh = false) {
    if (!enabled()) {
      navTo('discover')
      return
    }
    const sites = sources()
    if (!sites.some((p) => p.id === selected)) selected = 'all'
    const filters = [{ id: 'all', name: 'All picks' }, ...sites]
    page.innerHTML = `<section id="featured" aria-label="Featured models">
      <div class="headline feature-top">${ib('discover', 'arrow-left', 'Back to Discover')}
       <h1 class="grow">Featured models</h1>${ib('feature-refresh', 'refresh-cw', 'Refresh featured models')}</div>
      <div class="rail">${filters.map((s) => btn('feature-source', esc(s.name), '', 'chip' + (s.id === selected ? ' selected' : ''), s.id, 'aria-pressed="' + (s.id === selected) + '"')).join('')}</div>
      ${btn('feature-nex', 'Trending on Nexprint', 'arrow-up-right', 'wide reverse subtle')}
      <div class="feature-status" role="status"></div><div class="grid" id="pick-list"></div>
      </section>`
    const active = $('#featured .chip.selected')
    const rail = active.parentElement
    if (active.offsetLeft + active.offsetWidth > rail.clientWidth) rail.scrollLeft = active.offsetLeft - 24
    load(selected, true, refresh)
  }
  function load(filter, full = false, refresh = false) {
    const host = $('#featured')
    if (!host) return
    const grid = $('#pick-list', host)
    const status = $('.feature-status', host)
    const reload = $('[data-action=feature-refresh]', host)
    const sites = sources().filter((p) => filter === 'all' || p.id === filter)
    // Keep the first usable site visible even when a different one times out.
    const feeds = new Map(),
      failed = []
    let remaining = sites.length
    grid.picks = new Map()
    grid.innerHTML = '<span class="feature-placeholder" aria-hidden="true"></span>'.repeat(full ? 4 : 3)
    grid.setAttribute('aria-busy', 'true')
    if (reload) reload.disabled = true
    function paint() {
      if (!host.isConnected) return
      const loaded = [...feeds.values()]
      const ordered = []
      const max = Math.max(0, ...loaded.map(({ items }) => items.length))
      for (let n = 0; n < max; n++)
        for (const { site, items } of loaded) if (items[n]) ordered.push([site, items[n]])
      if (ordered.length || !remaining) {
        if (!grid.picks.size) grid.replaceChildren()
        let index = 0
        for (const [site, model] of ordered.slice(0, full ? undefined : 10)) {
          const key = site.id + '/' + model.id
          let row = grid.picks.get(key)
          if (!row) {
            const t = document.createElement('template')
            t.innerHTML = card(model, site, full)
            row = { node: t.content.firstElementChild, model }
            grid.picks.set(key, row)
          }
          if (grid.children[index] !== row.node) grid.insertBefore(row.node, grid.children[index] || null)
          index++
        }
        while (grid.children.length > index) grid.lastElementChild.remove()
      }
      grid.setAttribute('aria-busy', String(remaining > 0))
      const messages = []
      if (remaining)
        messages.push(
          'Loading ' +
            sites
              .filter((s) => !feeds.has(s.id) && !failed.includes(s.name))
              .map((s) => s.name)
              .join(', ') +
            '…',
        )
      if (failed.length) messages.push(failed.join(', ') + ' unavailable')
      for (const feed of loaded)
        if (feed.stale) messages.push(feed.site.name + ' saved ' + date(feed.fetched))
      if (full && !remaining && ordered.length && !loaded.some((f) => f.stale))
        messages.push(ordered.length + ' models · Updated ' + date(Math.min(...loaded.map((f) => f.fetched))))
      if (!remaining && !ordered.length) {
        status.innerHTML =
          '<span>Featured models are unavailable. Try again in a few minutes.</span>' +
          (full ? '' : btn('feature-retry', 'Retry', 'refresh-cw', 'link'))
      } else {
        status.textContent = messages.join(' · ')
      }
      if (reload) reload.disabled = remaining > 0
      if (!remaining && refresh && ordered.length) toast('Showing the latest available picks')
    }
    paint()
    for (const site of sites) {
      request(site.id, refresh)
        .then((result) => {
          if (!result?.items?.length) throw Error()
          feeds.set(site.id, { ...result, site })
        })
        .catch((e) => {
          if (host.isConnected && e.status === 401) ui.report(e)
          failed.push(site.name)
        })
        .finally(() => {
          remaining--
          paint()
        })
    }
  }
  function mount(source) {
    if (!enabled() || (source !== 'all' && !sources().some((s) => s.id === source))) return
    const target = $('#discover-featured')
    target.innerHTML = preview()
    target.dataset.filter = source
    load(source)
  }
  function step(direction) {
    const list = $('#pick-list')
    const item = list.firstElementChild
    if (item)
      list.scrollBy({
        left: direction * (item.offsetWidth + 12),
        behavior: matchMedia('(prefers-reduced-motion: reduce)').matches ? 'auto' : 'smooth',
      })
  }
  function preference() {
    return btn(
      'feature-toggle',
      `<span class="grow">Featured models<small>Load catalog picks on Discover using this device</small></span><span class="pill ${enabled() ? 'ready' : ''}">${enabled() ? 'On' : 'Off'}</span>`,
      'star',
      'listbtn',
      '',
      'aria-pressed="' + Boolean(enabled()) + '"',
    )
  }
  return {
    mount,
    gallery,
    preference,
    reset() {
      selected = 'all'
      pending.clear()
    },
    actions: {
      'feature-all': () => {
        selected = $('#discover-featured').dataset.filter
        navTo('discover/featured')
      },
      'feature-source': (id) => {
        selected = id
        gallery()
      },
      'feature-refresh': () => gallery(true),
      'feature-retry': () => {
        const target = $('#discover-featured')
        target.innerHTML = preview()
        load(target.dataset.filter, false, true)
      },
      'feature-next': () => step(1),
      'feature-prev': () => step(-1),
      'feature-open': (key) => {
        const row = $('#pick-list')?.picks.get(key)
        if (row) return openModel(row.model)
      },
      'feature-nex': () => nex.open(''),
      'feature-toggle': (_, button) => {
        saveLS('featured', !enabled())
        button.outerHTML = preference()
      },
    },
  }
}
