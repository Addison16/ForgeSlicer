// Per-printer monitoring, shared by Settings and Live. No model credentials in browser storage.
const pendingKey = 'forge.pendingChatGPT'
const usage = '<a class="link" href="https://chatgpt.com/settings/usage" target="_blank" rel="noreferrer">Manage usage</a>'
const provider = { chatgpt: 'ChatGPT', ollama: 'Ollama', compatible: 'Local model', builtin: 'Built-in detector', obico: 'Obico' }

export function printMonitor(ui) {
  const { $, api, btn, i, opt, esc, sheet, note, close, current, selected, updated, toast, report, inspect, date } = ui
  const printer = (id) => current().printers.find(p => p.id === id)
  const active = (p) => p.vision || (current().monitor.obico ? { source: 'obico', mode: 'warn' } : { mode: 'off' })
  const channel = () => current().monitor.discord || current().monitor.saved_hook
  const summary = (p) => {
    const v = active(p)
    return v.mode === 'off' ? 'Off' : provider[v.source] + ' · ' + (v.mode === 'pause' ? 'Pause & warn' : 'Warn only')
  }
  const row = (action, icon, title, hint, id = '') =>
    btn(action, `<span class="grow">${title}<small>${esc(hint)}</small></span>${i('chevron-right', 16)}`, icon, 'listbtn', id)
  function panel() {
    const printers = current().printers
    const count = printers.filter(p => active(p).mode !== 'off').length
    const hint = count ? `Watching ${count} of ${printers.length} · Manage printers` : 'ChatGPT, local model or built-in detector'
    return `<div class="headline minor"><h2>Print monitoring</h2></div><section class="panel">
      ${row('ai-monitor', 'scan-line', 'AI print monitoring', hint)}
      ${row('ai-channel', 'bell', 'Failure alerts', channel() ? 'In ForgeSlice and Discord' : 'In ForgeSlice · Connect Discord')}</section>`
  }
  function live(p, status) {
    const v = active(p), state = status.monitor || {}
    const issue = state.alert || state.unavailable
    const message = state.alert && state.incident ? state.incident : state.message
    return `<div class="panel ai-live">
      ${row('ai-monitor', 'scan-line', 'AI print monitoring', summary(p), p.id)}
      ${message ? note(esc(message) + (state.checked_at ? '<small>Last result · ' + esc(date(state.checked_at)) + '</small>' : '')
        + (v.source === 'chatgpt' && state.unavailable ? usage : ''), issue ? 'triangle-alert' : 'eye', issue ? 'warn' : '') : ''}
      ${v.mode === 'pause' && status.controls === false && status.online ? note('Printer controls are locked. You’ll receive a warning only.', 'bell', 'warn') : ''}
      ${state.delivery_error ? note(esc(state.delivery_error), 'bell', 'warn') : ''}
    </div>`
  }

  function open(id = '', account = '') {
    const p = printer(id) || printer(selected()) || current().printers[0]
    if (!p) {
      sheet('AI print monitoring', '<p>Connect a printer and check its camera in Live first.</p>' +
        btn('add-printer', 'Add printer', 'plus', 'wide primary'))
      return
    }
    const saved = active(p)
    const source = account ? 'chatgpt' : saved.source || 'chatgpt'
    const tab = (value, title) => `<button type="button" data-source="${value}">${title}</button>`
    sheet('AI print monitoring', `<form id="ai-form" autocomplete="off">
      <label>Printer<select name="printer">${current().printers.map(d => opt(d.id, d.name, p.id)).join('')}</select></label>
      <div class="ai-tabs" role="group" aria-label="Detector">${tab('chatgpt', 'ChatGPT')}${tab('local', 'Local model')}${tab('builtin', 'Built-in')}${current().monitor.obico ? tab('obico', 'Obico') : ''}</div>
      <p id="ai-scope">Checks for spaghetti, loose parts, layer shifts, warping, collapsed supports and nozzle buildup while printing.</p>
      <div id="ai-model"></div>
      <div id="ai-policy">
        <label>When a failure is detected<select name="mode">${opt('warn', 'Warn only', saved.mode)}${opt('pause', 'Pause and warn', saved.mode)}</select></label>
        <div class="fields" id="ai-timing">
          <label>Check every<select name="interval">${[30,60,120,300].map(n => opt(n, n < 60 ? '30 seconds' : n / 60 + ' min', saved.interval || 60)).join('')}</select></label>
          <label><span id="ai-minimum">Min. confidence</span><select name="threshold">${[85,90,95].map(n => opt(n, n+'%', saved.threshold || 90)).join('')}</select></label>
        </div>
        <p id="ai-explain"></p>
        <small>${channel() ? 'Warnings appear in ForgeSlice and Discord.' : 'In-app warnings only. Set up Discord under Failure alerts for notifications while away.'}</small>
        <div id="ai-result" role="status"></div>
        <div class="row equal gap">
          <button type="button" id="ai-test">${i('camera', 18)} Test photo</button>
          <button type="submit" class="primary">${saved.mode === 'off' ? 'Enable' : 'Save'}</button>
        </div>
        <small>Test photo checks one snapshot. It cannot pause a print.</small>
      </div>
      ${saved.mode !== 'off' ? '<button type="button" id="ai-off" class="wide danger">Turn off monitoring</button>' : ''}
    </form>`)
    const form = $('#ai-form'), content = $('#ai-model'), result = $('#ai-result')
    const field = name => form.elements.namedItem(name)
    const problem = $('.problem', $('#sheet'))
    const reset = () => { result.textContent = ''; problem.replaceChildren() }
    field('printer').onchange = () => open(field('printer').value)
    form.addEventListener('input', reset)
    let kind, loadId = 0
    function explain() {
      const pause = field('mode').value === 'pause'
      $('#ai-explain', form).textContent = (kind === 'obico' ? 'Requires a sustained signal for at least one minute. ' :
        'Two different photos must show the same failure. ') + (pause ? 'One pause attempt per print. Inspect before resuming. ' : '') +
        'AI can miss faults or give false alarms.'
    }
    field('mode').onchange = explain
    const server = () => ({
      source: kind === 'local' ? field('source').value : kind,
      url: field('url')?.value.trim() || '',
      account: field('account')?.value || '',
      key: field('forget_key')?.checked ? '' : field('key')?.value.trim() || null,
    })
    const payload = (off) => ({
      revision: p.revision, version: p.vision_version || '',
      options: off ? { mode: 'off' } : {
        ...server(), mode: field('mode').value, model: field('model')?.value.trim() || '',
        threshold: +field('threshold').value, interval: +field('interval').value,
      },
    })
    async function loadModels() {
      reset()
      const seq = ++loadId, box = $('#ai-choices', form), info = $('#ai-model-info', form)
      const remote = kind === 'chatgpt'
      info.textContent = 'Getting models…'
      try {
        const list = await api('monitor/models', { ...server(), printer: p.id })
        if (seq !== loadId || !form.isConnected) return
        if (!list.length) throw Error('No models found. Check vision support and access.')
        if (remote) {
          const chosen = p.vision?.account === server().account && saved.model
          box.innerHTML = '<label>Vision model<select name="model" required>' +
            list.map(m => opt(m.id, m.label, chosen)).join('') + '</select></label>'
        } else {
          box.innerHTML = '<label>Available models<select id="ai-pick"><option value="">Choose an installed model</option>' +
            list.map(m => opt(m.id, m.label, field('model').value)).join('') + '</select></label>'
          $('#ai-pick', form).onchange = e => { if (e.target.value) field('model').value = e.target.value }
        }
        info.textContent = 'Select a vision model. Check it with Test photo before enabling.'
      } catch (e) {
        if (seq !== loadId || !form.isConnected) return
        info.textContent = e.message
      }
    }
    function chat() {
      const accounts = current().monitor.accounts
      const chosen = accounts.find(a => a.id === (account || saved.account)) || accounts.find(a => a.connected) || accounts[0]
      content.innerHTML = `<div class="ai-service">
        ${chosen ? `<label>ChatGPT account<select name="account">${accounts.map(a=>opt(a.id, a.label, chosen.id)).join('')}</select></label>` : ''}
        <div id="ai-plan"></div>
        <div id="ai-return"></div>
        <div id="ai-choices"></div><small id="ai-model-info" role="status"></small>
      </div>`
      const showPlan = () => {
        ++loadId
        const found = accounts.find(a => a.id === field('account')?.value)
        $('#ai-choices').replaceChildren()
        $('#ai-model-info').textContent = ''
        $('#ai-plan').innerHTML = `
          <p>${found?.connected ? '<strong>Using ChatGPT plan</strong> · ' + usage + '<br>' : ''}
            OpenAI receives a camera photo at each check. This uses your plan or credits, even with the app closed. Anyone signed into this workshop can use this connection.</p>
          ${found?.connected ? '' : btn('ai-connect', 'Continue with ChatGPT', '', 'wide ai-login', found?.id || '')}
          ${found ? `<div class="row center">
            ${found.connected ? btn('ai-connect', 'Reconnect', '', 'link', found.id) : ''}
            ${btn('ai-connect', 'Add account', '', 'link')}
            ${found.saved ? btn('ai-disconnect', 'Disconnect', '', 'link', found.id) : ''}
          </div>` : ''}
          ${found?.saved && !found.connected ? note('Reconnect and approve plan access for camera checks.', 'info', 'warn') : ''}`
        $('#ai-policy').hidden = !found?.connected
        if (found?.connected) loadModels()
      }
      if (chosen) field('account').onchange = showPlan
      showPlan()
    }
    function local() {
      const previous = [saved, ...current().printers.map(d => d.vision)].find(v => v?.url)
      content.innerHTML = `<label>Server type<select name="source">
          ${opt('ollama','Ollama', previous?.source)}${opt('compatible','LM Studio / OpenAI compatible', previous?.source)}
        </select></label>
        <label>Local server address<input name="url" inputmode="url" autocapitalize="off" spellcheck="false" value="${esc(previous?.url)}"></label>
        <small>Use a trusted LAN IP or Docker name and port. This server receives the camera photos.</small>
        <label>Vision model<input name="model" placeholder="Enter the installed model ID" autocapitalize="off" spellcheck="false" value="${esc(previous?.model)}"></label>
        <details><summary>Local API key${p.has_model_key ? ' · Saved' : ' (optional)'}${i('chevron-down', 16)}</summary>
          <label>Bearer token<input name="key" type="password" autocomplete="new-password" maxlength="512" placeholder="${p.has_model_key ? 'Leave blank to keep on this server' : 'Only for servers that require it'}"></label>
          ${p.has_model_key ? '<label class="tick"><input type="checkbox" name="forget_key">Remove saved key</label>' : ''}
          <small>Use a trusted network. Local HTTP traffic is unencrypted.</small>
        </details>
        <button type="button" class="wide compact" id="ai-list">${i('refresh-cw',16)} Find models</button>
        <div id="ai-choices"></div><small id="ai-model-info" role="status"></small>`
      const resetModels = () => {
        ++loadId
        $('#ai-choices').replaceChildren()
        $('#ai-model-info').textContent = ''
        field('url').placeholder = field('source').value === 'ollama' ? 'http://ollama:11434' : 'http://192.168.1.20:1234'
      }
      field('source').onchange = () => { field('url').value = field('key').value = field('model').value = ''; resetModels() }
      field('url').oninput = () => { field('key').value = ''; resetModels() }
      field('key').oninput = resetModels
      $('#ai-list').onclick = loadModels
      resetModels()
    }
    function select(kindName) {
      reset()
      ++loadId
      if (kind && kind !== kindName) field('mode').value = 'warn'
      kind = kindName
      for (const tab of form.querySelectorAll('[data-source]'))
        tab.setAttribute('aria-pressed', String(tab.dataset.source === kind))
      $('#ai-timing').hidden = kind === 'obico'
      $('#ai-scope').hidden = kind === 'obico' || kind === 'builtin'
      $('#ai-minimum').textContent = kind === 'builtin' ? 'Min. score' : 'Min. confidence'
      for (const item of field('threshold').options)
        item.textContent = item.value + (kind === 'builtin' ? ' / 100' : '%')
      $('#ai-policy').hidden = false
      if (kind === 'chatgpt') chat()
      else if (kind === 'local') local()
      else if (kind === 'builtin') content.innerHTML = `<div class="ai-builtin">
        <strong>${i('scan-line', 18)} Built-in spaghetti detector</strong>
        <p>Checks for tangled filament only. Photos stay on this ForgeSlice server. No account, GPU or model server needed.</p>
        <small>Higher scores mean stronger signs of spaghetti. Start with Warn only to check your camera angle and lighting.</small>
      </div>`
      else content.innerHTML = '<p>Use the Obico detector configured on this server. Checks run about every 10 seconds.</p>'
      explain()
    }
    form.onsubmit = e => { e.preventDefault(); e.stopPropagation(); send('save') }
    async function send(action) {
      if (form.dataset.busy) return
      reset()
      const test = action === 'test', body = payload(action === 'off')
      if (action !== 'off' && (kind === 'local' || kind === 'chatgpt') && !body.options.model)
        return report(Error('Choose a vision model first.'))
      form.dataset.busy = '1'
      const fields = [...form.elements]
      fields.forEach(el => { el.disabled = true })
      result.textContent = test ? 'Checking one photo…' : 'Saving…'
      try {
        const data = await api('monitor/printers/' + p.id + (test ? '/test' : ''), body, test ? 'POST' : 'PUT')
        if (!current()) return
        if (test) {
          result.innerHTML = note(esc(data.result) + ' · Test only. No command sent.', 'camera')
        } else {
          if (form.isConnected) close()
          Object.assign(p, data)
          updated()
          toast(action === 'off' ? 'Monitoring off for ' + p.name : 'Monitoring saved for ' + p.name)
        }
      } catch (e) {
        result.textContent = ''
        if (form.isConnected) report(e)
      } finally {
        delete form.dataset.busy
        fields.forEach(el => { el.disabled = false })
      }
    }
    for (const tab of form.querySelectorAll('[data-source]')) tab.onclick = () => select(tab.dataset.source)
    $('#ai-test').onclick = () => send('test')
    if ($('#ai-off')) $('#ai-off').onclick = () => send('off')
    select(['ollama','compatible'].includes(source) ? 'local' : source)
  }

  function remember(id) {
    try {
      if (id) sessionStorage.setItem(pendingKey, JSON.stringify({ id, at: Date.now() }))
      else sessionStorage.removeItem(pendingKey)
    } catch {}
  }
  function paste(id, url = '') {
    const area = $('#ai-return')
    if (!area) return
    $('#ai-plan').hidden = true
    const account = $('#ai-form [name=account]')
    if (account) account.disabled = true
    $('#ai-policy').hidden = true
    area.innerHTML = `<p>Approve plan access ${url ? `<a class="link" href="${esc(url)}" target="_blank" rel="noreferrer">on OpenAI’s site</a>` : 'on OpenAI’s site'}. On a phone, the last page may say it can’t be reached. Copy its entire address and paste it here within 10 minutes.</p>
      <label>Return address<input id="ai-address" type="password" autocomplete="off" autocapitalize="off" spellcheck="false" placeholder="127.0.0.1:1455/auth/callback?…"></label>
      <div class="row equal gap">${btn('ai-cancel', 'Cancel', '', '', id)}${isSecureContext && navigator.clipboard?.readText ? btn('ai-paste','Paste and connect','','primary',id) : ''}</div>
      <small role="status"></small>`
    $('#ai-address').oninput = e => {
      if (/^(http:\/\/)?127\.0\.0\.1:1455\/auth\/callback\?/.test(e.target.value.trim()))
        finish(id, e.target.value.trim())
      else $('#ai-return small').textContent = e.target.value ? 'Paste the entire 127.0.0.1 return address.' : ''
    }
    area.scrollIntoView({ block: 'nearest' })
  }
  async function connect(account, button) {
    const id = button.form.elements.namedItem('printer').value
    // Open during the tap so mobile browsers don't block the approval page.
    const tab = location.hostname === '127.0.0.1' ? null : window.open('about:blank', '_blank')
    if (tab) tab.opener = null
    try {
      const data = await api('monitor/chatgpt/start', { account })
      const target = new URL(data.url)
      if (target.origin !== 'https://auth.openai.com' || target.pathname !== '/api/accounts/authorize')
        throw Error('Unexpected sign-in address.')
      remember(id)
      if (data.paste) {
        paste(id, target.href)
        if (tab) tab.location.href = target.href
      } else {
        tab?.close()
        location.assign(target.href)
      }
    } catch (e) {
      tab?.close()
      throw e
    }
  }
  async function finish(id, address) {
    const input = $('#ai-address')
    if (input) {
      if (input.disabled) return
      input.disabled = true
      input.value = ''
      $('#ai-return small').textContent = 'Connecting…'
    }
    try {
      const data = await api('monitor/chatgpt/finish', { address })
      if (!current()) return
      remember('')
      current().monitor.accounts = data.accounts
      if (data.welcome) {
        sheet('You’re using your ChatGPT plan',
          '<p>Camera checks use your ChatGPT plan or credits. You can change limits in ChatGPT settings.</p>' + usage +
          btn('ai-welcome', 'Got it', '', 'wide primary', id, `data-account="${esc(data.account)}"`))
      } else open(id, data.account)
    } catch (e) {
      if (input?.isConnected) {
        input.disabled = false
        $('#ai-return small').textContent = ''
      }
      report(e)
    }
  }
  function restore(address) {
    let pending
    try { pending = JSON.parse(sessionStorage.getItem(pendingKey)) } catch {}
    if (address) return finish(pending?.id || '', address)
    if (pending && Date.now() - pending.at < 600000 && printer(pending.id)) {
      open(pending.id)
      $('#ai-form [data-source="chatgpt"]').click()
      paste(pending.id)
    }
  }
  function disconnect(account, button) {
    const id = button.form.elements.namedItem('printer').value
    ui.confirmAction('Disconnect ChatGPT?', 'This turns off monitoring for printers using this account.', 'Disconnect', async () => {
      const data = await api('monitor/chatgpt/disconnect', { account })
      await ui.refresh()
      updated()
      open(id)
      if (!data.revoked) report(Error('Disconnected locally. Check access in ChatGPT settings because revocation was not confirmed.'))
    }, 'danger')
  }

  function discord() {
    const { discord, saved_hook } = current().monitor
    sheet('Failure alerts', `<p>Warnings appear in ForgeSlice. To get alerts with the app closed, connect a private Discord channel. It receives the printer label, finding and pause status. Photos and filenames stay out of Discord.</p>
      ${discord ? note('Discord is managed by this server and also reports print events.', 'bell') :
        `<label>Discord webhook URL<input type="password" id="ai-hook" autocomplete="new-password" maxlength="512" placeholder="${saved_hook ? 'Saved · leave blank to keep' : 'https://discord.com/api/webhooks/…'}"></label>`}
      <div class="row equal gap">${btn('ai-hook', 'Send test', 'bell', '', 'test')}${discord ? '' : btn('ai-hook', 'Save', 'check', 'primary', 'save')}</div>
      ${!discord && saved_hook ? btn('ai-hook', 'Remove webhook', '', 'wide danger', 'clear') : ''}`)
  }
  async function saveHook(action) {
    const webhook = $('#ai-hook')?.value.trim() || ''
    const data = await api('monitor/discord', { action, webhook })
    if (action === 'test') return toast('Test sent to Discord')
    current().monitor.saved_hook = data.saved
    close()
    updated()
    toast(data.saved ? 'Discord alerts saved' : 'Webhook removed')
  }
  let last = 0
  async function poll(force = false) {
    if (!force && Date.now() - last < 10000) return
    last = Date.now()
    const data = current(), area = $('#ai-alerts')
    if (!data || !area) return
    try {
      const alerts = await api('monitor/alerts')
      if (!area.isConnected || current() !== data) return
      const html = alerts.map(a => btn('ai-inspect',
        `<span class="grow"><strong>${esc(printer(a.id)?.name || 'Printer')}</strong> · ${esc(a.message)} ${esc(a.error)}</span>${i('chevron-right',16)}`,
        'triangle-alert','listbtn warn',a.id)).join('')
      if (area.innerHTML !== html) area.innerHTML = html
    } catch (e) { if (e.status === 401) report(e) }
  }
  return {
    panel, live, restore, poll,
    actions: {
      'ai-monitor': id => open(id), 'ai-channel': discord, 'ai-hook': saveHook, 'ai-inspect': inspect,
      'ai-connect': connect, 'ai-disconnect': disconnect,
      'ai-cancel': id => { remember(''); open(id) },
      'ai-welcome': (id, button) => open(id, button.dataset.account),
      'ai-paste': async id => {
        let value
        try { value = await navigator.clipboard.readText() } catch { throw Error('Press and hold the return address box and choose Paste.') }
        if (!/^(http:\/\/)?127\.0\.0\.1:1455\/auth\/callback\?/.test(value.trim())) throw Error('Copy the complete return address from OpenAI first.')
        await finish(id, value.trim())
      },
    },
  }
}
