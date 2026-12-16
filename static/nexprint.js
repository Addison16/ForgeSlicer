// The visitor browses the official site. No DOM access, session relay or account keys.
const home = 'https://www.nexprint.com/en'
export function nexModel(value) {
  if (!value || value.length > 2048 || /[\\\s]/.test(value)) return ''
  try {
    const url = new URL(value)
    if (
      !['https://www.nexprint.com', 'https://nexprint.com'].includes(url.origin) ||
      url.username ||
      url.password
    )
      return ''
    const id = url.pathname.match(/^\/(?:[a-z]{2}(?:-[a-z]{2})?\/)?models\/([A-Za-z0-9_-]{1,64})\/?$/i)?.[1]
    if (!id) return ''
    const profile = url.searchParams.get('printConfigId')
    return home + '/models/' + id + (/^\d{1,32}$/.test(profile) ? '?printConfigId=' + profile : '')
  } catch {
    return ''
  }
}

export function createNexprint(ui) {
  const { page, modal, api, esc, i, btn, ib, size, date, note, sheet, report, navTo, imported } = ui
  const get = (id) => document.getElementById(id)
  const file = get('nex-file')
  let term = '',
    timer,
    folder,
    cycle = 0,
    ready = [],
    issue = '',
    pending,
    origin = '',
    working = false
  const key = 'forge.nexprint'
  try {
    term = sessionStorage.getItem(key) || ''
  } catch {}

  function setTerm(value) {
    const model = nexModel(value)
    if (/^https?:\/\//i.test(value) && !model) {
      throw Error('Use a Nexprint model link or enter a search term.')
    }
    term = model || value.slice(0, 128)
    try {
      sessionStorage.setItem(key, term)
    } catch {}
  }
  function open(value) {
    setTerm(value)
    navTo('discover/nexprint')
  }
  function search(value) {
    setTerm(value)
    document.activeElement?.blur()
    const href =
      nexModel(term) ||
      (term ? home + '/search/works?' + new URLSearchParams({ keyword: term }) : home + '/models')
    get('nex-term').value = term
    get('nex-out').href = href
    get('nex-frame').src = href
  }
  function unmount() {
    cycle++
    clearInterval(timer)
    pending = null
    ready = []
    issue = ''
  }
  function mount(hasFolder) {
    unmount()
    folder = hasFolder
    page.innerHTML = `<section class="nex-view" aria-label="Nexprint">
      <div class="nex-head">
        ${ib('discover', 'arrow-left', 'Back to Discover')}
        <h1>Nexprint<small>ELEGOO</small></h1>
        <a class="button compact" id="nex-out" target="_blank" rel="noopener noreferrer">Open site ${i('arrow-up-right', 16)}</a>
        ${ib('nex-help', 'circle-help', 'How to import from Nexprint', '', 'icon plain')}
      </div>
      <form id="nex-search" class="searchbar">${i('search')}
        <input type="search" id="nex-term" name="term" aria-label="Search Nexprint" placeholder="Search Nexprint or paste a model link" maxlength="2048" enterkeyhint="search" autocomplete="off">
        <button type="submit" aria-label="Search Nexprint">${i('arrow-right')}</button>
      </form>
      <iframe id="nex-frame" title="Nexprint model catalog" referrerpolicy="no-referrer"
        sandbox="allow-forms allow-scripts allow-same-origin allow-popups allow-popups-to-escape-sandbox allow-downloads"></iframe>
      <div class="nex-bottom">
        <div id="nex-count" aria-live="polite"></div>
        <div class="row equal">
          ${folder ? btn('nex-inbox', 'Inbox', 'folder-open') : ''}
          ${btn('nex-files', 'Import file', 'file-up', 'primary')}
        </div>
      </div>
    </section>`
    search(term)
    if (folder) {
      updateInbox()
      timer = setInterval(() => {
        if (!document.hidden) updateInbox()
      }, 5000)
    }
    caption()
  }
  function caption() {
    const el = get('nex-count')
    if (!el) return
    el.innerHTML =
      folder && ready.length
        ? btn('nex-pick', 'Latest · ' + esc(ready[0].name), 'download', 'link', ready[0].id)
        : esc(issue || 'Use Open site for sign-in. Download, then import here.')
  }
  let refreshing = false
  async function updateInbox() {
    if (refreshing || !folder || !get('nex-frame')) return
    refreshing = true
    const before = cycle
    try {
      const rows = await api('nexprint/inbox')
      if (cycle !== before) return
      ready = rows
      issue = ''
    } catch (e) {
      if (cycle !== before) return
      if (e.status === 401) return report(e)
      issue = e.message
    } finally {
      refreshing = false
    }
    caption()
    if (get('nex-items')) drawInbox()
  }
  function drawInbox() {
    const list = get('nex-items')
    const html = issue
      ? note(esc(issue), 'triangle-alert', 'warn')
      : ready
          .map((f) =>
            btn(
              'nex-pick',
              `<span class="grow">${esc(f.name)}<small>${size(f.size)} · ${date(f.modified)}</small></span>${i('chevron-right')}`,
              'file-box',
              'listbtn',
              f.id,
            ),
          )
          .join('') ||
        '<p>Save an STL, 3MF or ZIP to your connected folder. Completed downloads appear here in a few seconds.</p>'
    if (list.innerHTML !== html) list.innerHTML = html
  }
  function reference() {
    return `<label>Model link · optional<input id="nex-reference" type="url" placeholder="https://www.nexprint.com/…" autocomplete="off" value="${esc(nexModel(term))}"></label>`
  }
  function getReference() {
    const value = get('nex-reference')?.value.trim() ?? nexModel(term)
    if (value && !nexModel(value)) throw Error('Paste a Nexprint model link or leave it blank.')
    return nexModel(value)
  }
  function showInbox() {
    sheet(
      'Nexprint inbox',
      reference() +
        '<div id="nex-items"></div>' +
        btn('nex-refresh', 'Refresh', 'refresh-cw', 'wide') +
        btn('nex-files', 'Import from Files', 'file-up', 'wide'),
    )
    drawInbox()
    updateInbox()
  }
  function choose() {
    sheet(
      'Import from Nexprint',
      '<p>Choose your downloaded STL, 3MF or ZIP. For a ZIP with several models, pick the part to prepare.</p>' +
        reference() +
        btn('nex-browse', 'Choose from Files', 'folder-open', 'primary wide'),
    )
  }
  async function transfer(blob, part = '') {
    if (working) return
    const id = cycle
    const data = new FormData()
    if (typeof blob === 'string') data.append('inbox_id', blob)
    else {
      if (!blob.size || blob.size > 80 * 1024 * 1024) throw Error('Choose a file between 1 byte and 80 MB.')
      data.append('file', blob)
    }
    data.append('source_url', origin)
    if (part) data.append('part', part)
    working = true
    sheet('Importing model', '<div id="nex-progress"><span class="spinner"></span> Checking geometry…</div>')
    const progress = get('nex-progress')
    try {
      const result = await api('nexprint/upload', data)
      const here = id === cycle && modal.open && progress.isConnected
      if (result.parts) {
        if (!here) return
        pending = blob
        sheet(
          'Choose a model',
          result.parts
            .map((f) =>
              btn(
                'nex-part',
                `<span class="grow">${esc(f.name)}<small>${size(f.size)}</small></span>${i('chevron-right')}`,
                'file-box',
                'listbtn',
                f.id,
              ),
            )
            .join(''),
        )
      } else {
        pending = null
        imported(result, here)
      }
    } catch (e) {
      if (id === cycle && modal.open && progress.isConnected) {
        sheet(
          'Import failed',
          note(esc(e.message), 'triangle-alert', 'warn') +
            btn('nex-files', 'Choose another file', 'file-up', 'primary wide') +
            (folder ? btn('nex-inbox', 'Back to inbox', 'folder-open', 'wide') : ''),
        )
      } else report(e)
    } finally {
      working = false
    }
  }
  file.addEventListener('change', () => {
    const f = file.files[0]
    file.value = ''
    if (f && get('nex-frame')) transfer(f).catch(report)
  })
  return {
    open,
    mount,
    unmount,
    search,
    forget() {
      setTerm('')
      origin = ''
    },
    actions: {
      'nex-help': () =>
        sheet(
          'Nexprint downloads',
          '<p>Browse ELEGOO’s catalog here. If the page is blank or needs sign-in, tap <strong>Open site</strong> and use your usual browser. Your account stays with Nexprint.</p>' +
            '<p>Download the STL or 3MF you want. Return here and tap <strong>Import file</strong> to choose it from Downloads. Model ZIPs are supported up to 80 MB.</p>' +
            (folder
              ? '<p>Save to your connected folder to pick a file straight from <strong>Inbox</strong>.</p>'
              : '') +
            '<p>Check the creator’s license. Imported models open in Prepare for your own printer settings.</p>' +
            btn('close', 'Got it', 'check', 'primary wide'),
        ),
      'nex-files': choose,
      'nex-browse': () => {
        origin = getReference()
        file.click()
      },
      'nex-pick': (id) => {
        origin = getReference()
        return transfer(id)
      },
      'nex-inbox': showInbox,
      'nex-refresh': updateInbox,
      'nex-part': (id) => transfer(pending, id),
    },
  }
}
