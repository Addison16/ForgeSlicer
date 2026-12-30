// The phone can only complete a login requested by this Orca desktop. Discard
// the pasted URL locally. In particular never send a URL containing tokens.
export function ticketFrom(address, port) {
  const raw = address.trim()
  const invalid = () => Error('Paste the full localhost address from this sign-in. Never paste a password or token.')
  if (raw.length > 8192 || !/^http:\/\/(localhost|127\.0\.0\.1):[0-9]+[/?]/.test(raw) || /[\s\\#]/.test(raw))
    throw invalid()
  let link
  try { link = new URL(raw) } catch { throw invalid() }
  const tickets = link.searchParams.getAll('ticket')
  if (link.port !== String(port) || link.username || link.password ||
      !['localhost', '127.0.0.1'].includes(link.hostname) ||
      [...link.searchParams.keys()].some(key => /token|code|password/i.test(key)) ||
      tickets.length !== 1 || !/^[\w.~+/=-]{8,2048}$/.test(tickets[0])) throw invalid()
  return tickets[0]
}

export function browserLogin(ui) {
  const { $, api, btn, close, esc, i, report, sheet, toast } = ui
  let cycle = 0
  const send = data => api('studio/bambu-login', data, 'POST', AbortSignal.timeout(25000))

  function reset() {
    cycle++
    const field = $('#bambu-return')
    if (field) {
      field.value = ''
      close()
    }
  }

  async function open() {
    const current = ++cycle
    $('#desk-type')?.blur()
    try {
      const { url, port, attempt } = await send({ action: 'open' })
      if (current !== cycle || $('#sheet[open]')) return
      const target = new URL(url)
      if (target.protocol !== 'https:') throw Error('Orca did not provide a secure login link.')
      sheet('Bambu browser sign-in',
        '<p>Sign in on ' + esc(target.hostname) + ' in a new tab. Keep this tab open.</p>' +
        '<a class="button wide primary" id="bambu-open" target="_blank" rel="noopener noreferrer" href="' +
        esc(url) + '">' + i('globe') + 'Continue in browser' + i('arrow-up-right', 16) + '</a>' +
        '<p>If the last page can’t open, copy its full <b>localhost:' + Number(port) +
        '</b> address and paste it here within five minutes. Keep that link private.</p>' +
        '<label>Return address<input id="bambu-return" type="password" placeholder="Paste the local link" ' +
        'autocomplete="off" autocapitalize="none" autocorrect="off" spellcheck="false" maxlength="8192"></label>' +
        btn('bambu-finish', 'Finish in Orca', 'check', 'wide primary') +
        btn('bambu-cancel', 'Cancel sign-in', '', 'wide'))
      const field = $('#bambu-return')
      field.portNumber = port
      field.attempt = attempt
    } catch (error) {
      if (current === cycle) report(error)
    }
  }

  async function finish(cancel = false) {
    const field = $('#bambu-return')
    if (!field) return
    const message = { action: cancel ? 'cancel' : 'finish', attempt: field.attempt }
    const address = field.value
    field.value = ''
    if (!cancel) message.ticket = ticketFrom(address, field.portNumber)
    const current = ++cycle
    try {
      await send(message)
      if (current !== cycle || !field.isConnected) return
      reset()
      if (!cancel) toast('Orca accepted the ticket. Check your name under Bambu Cloud.')
    } catch (error) {
      if (current !== cycle || !field.isConnected) return
      reset()
      report(error)
    }
  }
  return { open, reset, finish }
}
