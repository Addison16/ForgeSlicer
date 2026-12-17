// Server-wide settings, visible only to a signed-in workshop operator.
export function catalogConnections(ui) {
  const { $, api, esc, btn, opt, sheet, toast, close, confirmAction, current, updated } = ui

  function row(site) {
    const config = current().connections[site.id]
    const hint = config?.url || site.hint
    return `<div class="divided"><div class="row"><strong class="grow">${esc(site.name)}</strong>
      <span class="pill ${site.enabled ? 'ready' : ''}">${site.enabled ? (config ? 'Configured' : 'Enabled') : 'Setup needed'}</span></div>
      <p>${esc(hint)}</p>
      ${site.id === 'manyfold' && site.enabled ? btn('mf-browse', 'Browse Manyfold', 'library', 'wide primary') : ''}
      ${config ? btn('connect-catalog', (site.enabled ? 'Edit ' : 'Connect ') + site.name, site.enabled ? 'pencil' : 'plus', 'wide', site.id) : ''}</div>`
  }
  function secret(name, label) {
    return `<label>${esc(label)}<input name="${name}" type="password" autocapitalize="off" autocomplete="new-password" spellcheck="false" maxlength="8192" required></label>`
  }
  function edit(id) {
    const config = current().connections[id]
    const mf = id === 'manyfold'
    const name = mf ? 'Manyfold' : 'Thingiverse'
    const keep = config.auth !== 'public'
    const initial = keep ? 'keep' : mf ? 'public' : 'token'
    sheet(
      name,
      `<form id="catalog-form" autocomplete="off" data-id="${id}">
        ${
          mf
            ? `<label>Manyfold server address<input name="url" type="text" inputmode="url" value="${esc(config.url)}" placeholder="http://manyfold:3214" autocapitalize="off" autocomplete="off" spellcheck="false" required maxlength="2048"></label>
          <small>Use the address ForgeSlice can reach, including the port. A Docker name works on a shared network. Leave off /api.</small>`
            : ''
        }
        ${
          mf || keep
            ? `<label>Access<select name="auth">
          ${keep ? opt('keep', 'Use saved credentials', initial) : ''}
          ${mf ? opt('public', 'Public library · no sign-in', initial) : ''}
          ${opt('token', mf ? 'Access token' : 'New app token', initial)}
          ${mf ? opt('oauth', 'OAuth client ID and secret', initial) : ''}</select></label>`
            : '<input type="hidden" name="auth" value="token">'
        }
        <div id="catalog-credentials"></div>
        <p>${mf ? 'For a private library, use read-only credentials.' : 'Use a Thingiverse app token to unlock search and featured listings.'} Saved on your ForgeSlice server for everyone with access. Use HTTPS for private credentials.</p>
        <div id="catalog-result" role="status"></div>
        <div class="row equal"><button type="submit" value="test">Test connection</button>
        <button type="submit" value="save" class="primary">Save</button></div>
        ${config.saved ? btn('reset-catalog', config.docker ? 'Restore Docker settings' : 'Disconnect ' + name, 'rotate-ccw', 'wide gap', id) : ''}
        </form>`,
    )
    const form = $('#catalog-form')
    const mode = form.elements.namedItem('auth')
    const credentials = () => {
      $('#catalog-credentials', form).innerHTML =
        mode.value === 'token'
          ? secret('token', mf ? 'Access token' : 'Thingiverse app token')
          : mode.value === 'oauth'
            ? secret('client_id', 'Client ID') + secret('client_secret', 'Client secret')
            : ''
    }
    credentials()
    mode.addEventListener('change', credentials)
    form.addEventListener('input', () => {
      $('#catalog-result', form).textContent = ''
      $('.problem', $('#sheet')).replaceChildren()
    })
  }
  async function submit(form, payload, test) {
    const id = form.dataset.id
    const output = $('#catalog-result', form)
    if (form.dataset.pending) return
    form.dataset.pending = 'true'
    $('.problem', $('#sheet')).replaceChildren()
    output.textContent = test ? 'Checking the model catalog…' : 'Saving…'
    for (const field of form.elements) field.disabled = true
    try {
      const response = await api('connections/' + id + (test ? '/test' : '/save'), payload)
      if (!form.isConnected) {
        if (!test && current()) updated(id, response, false)
        return
      }
      if (test) output.textContent = 'Connection successful. Tap Save to keep these settings.'
      else {
        close()
        updated(id, response, true)
        toast((id === 'manyfold' ? 'Manyfold' : 'Thingiverse') + ' settings saved')
      }
    } catch (e) {
      if (!form.isConnected) return
      output.textContent = ''
      throw e
    } finally {
      delete form.dataset.pending
      for (const field of form.elements) field.disabled = false
    }
  }
  return {
    row,
    edit,
    submit,
    actions: {
      'connect-catalog': edit,
      'reset-catalog': (id) => {
        const fallback = current().connections[id].docker
        confirmAction(
          fallback ? 'Restore Docker settings?' : 'Disconnect this catalog?',
          'This removes the connection saved in ForgeSlice. Models you already imported stay in your library.',
          fallback ? 'Restore' : 'Disconnect',
          async () => {
            const head = $('#sheet .sheethead')
            const response = await api('connections/' + id + '/reset', {})
            if (!current()) return
            const visible = head.isConnected
            if (visible) close()
            updated(id, response, visible)
            toast(fallback ? 'Restored Docker settings' : 'Disconnected catalog')
          },
          'danger',
        )
      },
    },
  }
}
