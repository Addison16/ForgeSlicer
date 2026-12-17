// A read-only view. Keep names in this tab only. Files enter the local library
// through the same explicit file picker used by Discover.
export function manyfoldBrowser(ui) {
  const { $, api, btn, ib, i, esc, empty, page, current, note, report, openModel } = ui
  const batch = 40
  const byName = new Intl.Collator(undefined, { numeric: true })
  let view,
    observer,
    run = 0

  function unmount() {
    run++
    observer?.disconnect()
    view = null
  }

  function mount() {
    unmount()
    if (!current().connections.manyfold.url) {
      page.insertAdjacentHTML(
        'beforeend',
        empty(
          'library',
          'Connect Manyfold',
          'Browse the models on your server and save the files you want to print.',
          btn('connect-catalog', 'Connect Manyfold', 'plus', 'primary', 'manyfold'),
        ),
      )
      return
    }
    page.insertAdjacentHTML(
      'beforeend',
      `<section id="manyfold-library" aria-label="Manyfold library">
      <div class="searchbar">${i('search')}<input type="search" id="mf-query" maxlength="128" placeholder="Search Manyfold" aria-label="Search Manyfold" autocomplete="off" enterkeyhint="search">
        ${ib('mf-sort', 'arrow-up-down', 'Sort by name')}</div>
      <div class="mf-summary"><div class="grow" role="status" id="mf-status"></div>
        <div id="mf-scan-action"></div>${ib('connect-catalog', 'settings-2', 'Manyfold settings', 'manyfold', 'icon plain')}</div>
      <progress id="mf-progress" aria-label="Library scan"></progress>
      <div id="mf-message"></div><div class="mf-rows"></div><div id="mf-footer"></div>
    </section>`,
    )
    view = {
      models: new Map(),
      nodes: new WeakMap(),
      saved: new Map(),
      limit: batch,
      sort: false,
      query: '',
      page: 1,
      scope: '',
      total: null,
      scanning: false,
      complete: false,
      error: '',
    }
    for (const model of current().models) {
      if (model.provider === 'manyfold' && !view.saved.has(model.url)) view.saved.set(model.url, model)
    }
    observer = new IntersectionObserver(
      (entries, owner) => {
        for (const entry of entries) {
          if (!entry.isIntersecting) continue
          owner.unobserve(entry.target)
          if (entry.target.isConnected) entry.target.src = entry.target.dataset.cover
        }
      },
      { rootMargin: '90px' },
    )
    $('[data-action=mf-sort]').setAttribute('aria-pressed', 'false')
    const input = $('#mf-query')
    input.addEventListener('input', () => {
      view.query = input.value.toLocaleLowerCase().trim()
      view.limit = batch
      paint(true)
    })
    input.addEventListener('keydown', (e) => {
      if (e.key === 'Enter') input.blur()
    })
    scan()
  }

  function row(model) {
    const saved = view.saved.get(model.url)
    const shade = [...model.id].reduce((n, c) => (n + c.codePointAt(0)) % 5, 0)
    const meta = saved
      ? `${i('circle-check', 14)} Saved here · ${esc(saved.format)}`
      : esc(model.creator || 'Manyfold')
    const preview = `<span class="mf-cover thumbnail shade-${shade}">${i('box', 26)}<img data-cover="${esc(model.image)}" alt=""></span>`
    return btn(
      'mf-open',
      `${preview}<span class="grow"><strong>${esc(model.title)}</strong>
      <small class="${saved ? 'mf-saved' : ''}">${meta}</small></span>${i('chevron-right', 18)}`,
      '',
      'mf-row',
      model.id,
    )
  }

  function paint(rebuild = false) {
    const { models, query, limit, scanning, total, complete, error, sort } = view
    const count = models.size
    const words = query.split(/\s+/)
    const matching = []
    for (const model of models.values()) {
      if (!query || words.every((word) => model.match.includes(word))) matching.push(model)
    }
    if (sort) matching.sort((a, b) => byName.compare(a.title, b.title))
    const amount = matching.length
    const visible = query ? `${amount} of ${count}` : count
    const label = complete
      ? `${visible} model${count === 1 ? '' : 's'}`
      : `${scanning ? 'Scanning' : error ? 'Stopped' : 'Paused'} · ${count}${total != null ? ' of ' + total : ''}`
    $('#mf-status').innerHTML =
      `<strong>${esc(label)}</strong><small>${!complete && query ? amount + ' matches so far' : complete ? 'Manyfold library' : scanning ? 'Reading model names' : 'Manyfold library'}</small>`
    $('#mf-scan-action').innerHTML = scanning
      ? btn('mf-pause', 'Pause', 'pause', 'compact')
      : btn('mf-scan', complete || view.page === 1 ? 'Rescan' : 'Resume', 'refresh-cw', 'compact')
    const progress = $('#mf-progress')
    progress.hidden = !scanning
    if (total) {
      progress.max = total
      progress.value = count
    } else progress.removeAttribute('value')
    $('#mf-message').innerHTML = error ? note(esc(error), 'triangle-alert', 'warn') : ''
    const list = $('.mf-rows')
    // Keep photos and focus when a new page, sort or filter moves a row.
    const end = Math.min(amount, limit)
    for (let j = rebuild || sort ? 0 : list.childElementCount; j < end; j++) {
      const item = matching[j]
      let node = view.nodes.get(item)
      if (!node) {
        const template = document.createElement('template')
        template.innerHTML = row(item)
        node = template.content.firstElementChild
        view.nodes.set(item, node)
      }
      if (list.children[j] === node) continue
      list.insertBefore(node, list.children[j] || null)
      const photo = $('img:not([src])', node)
      if (photo) observer.observe(photo)
    }
    while (list.childElementCount > end) {
      const photo = $('img', list.lastElementChild)
      if (photo) observer.unobserve(photo)
      list.lastElementChild.remove()
    }
    let foot = ''
    if (amount > limit) foot = btn('mf-more', `Show more · ${limit} of ${amount}`, 'chevron-down', 'wide')
    else if (!amount && scanning) foot = '<p class="muted">Looking for models…</p>'
    else if (!amount && !error && complete)
      foot = query
        ? empty('search', 'No matching models', 'Try a different name.', btn('mf-clear', 'Clear search', 'x'))
        : empty(
            'folder-open',
            'No models found',
            'Check that your Manyfold account can read this library, then tap Rescan.',
            btn('connect-catalog', 'Edit connection', 'settings-2', '', 'manyfold'),
          )
    $('#mf-footer').innerHTML = foot
  }

  async function scan() {
    const token = ++run
    const state = view
    state.scanning = true
    state.complete = false
    state.error = ''
    paint()
    try {
      while (token === run) {
        const params = new URLSearchParams({ page: state.page, scope: state.scope })
        const result = await api('manyfold/models?' + params)
        if (token !== run) return
        const first = state.page === 1
        if (first) state.models.clear()
        state.scope = result.scope
        state.total = result.total
        const prior = state.models.size
        for (const model of result.items) {
          if (state.models.has(model.id)) continue
          model.scope = state.scope
          model.image =
            state.saved.get(model.url)?.image ||
            '/api/manyfold/cover/' +
              encodeURIComponent(model.id) +
              '?scope=' +
              encodeURIComponent(state.scope)
          model.match = (model.title + ' ' + model.creator).toLocaleLowerCase()
          state.models.set(model.id, model)
        }
        if (result.more && prior === state.models.size) {
          state.page = 1
          throw Error('Manyfold repeated a page. Rescan to try again.')
        }
        state.complete = !result.more || (state.total > 0 && state.models.size >= state.total)
        state.scanning = !state.complete
        if (!state.complete) state.page++
        paint(first)
        if (state.complete) return
        await new Promise((resolve) => setTimeout(resolve, 120))
      }
    } catch (error) {
      if (token !== run) return
      if (error.status === 401) return report(error)
      if (error.status === 409) {
        state.page = 1
        state.models.clear()
        state.total = null
      }
      state.error = error.message
      state.scanning = false
      paint()
    }
  }

  return {
    mount,
    unmount,
    actions: {
      'mf-open': (id) => openModel(view.models.get(id)),
      'mf-more': () => {
        view.limit += batch
        paint()
      },
      'mf-clear': () => {
        $('#mf-query').value = ''
        view.query = ''
        paint(true)
      },
      'mf-sort': (v, button) => {
        view.sort = !view.sort
        button.setAttribute('aria-pressed', String(view.sort))
        button.title = view.sort ? 'Use Manyfold order' : 'Sort by name'
        button.setAttribute('aria-label', button.title)
        paint(true)
      },
      'mf-pause': () => {
        run++
        view.scanning = false
        paint()
      },
      'mf-scan': () => {
        if (view.complete || view.page === 1) {
          view.page = 1
          view.scope = ''
          view.total = null
        }
        scan()
      },
    },
  }
}
