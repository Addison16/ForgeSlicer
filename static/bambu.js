// Add Bambu Lab printers over the local network. The access code stays on the ForgeSlice server.
export const isBambu = (p) => p?.machine === 'bambu'
const codeHelp = 'https://wiki.bambulab.com/en/knowledge-sharing/enable-lan-mode'
const levels = ['Silent', 'Standard', 'Sport', 'Ludicrous']

export function bambuPrinters(ui) {
  const { $, api, btn, esc, field, find, formBtn, group, i, note, sheet, spinner, control, saved } = ui
  let found = []

  function manual(open) {
    return group(
      'Enter an address instead',
      `<form id="bambu-host">${field('Printer IP address', 'host', '', '192.168.1.60', 'text', 'inputmode="decimal" autocapitalize="none" autocomplete="off" maxlength="253" required')}
        <small>Find it in the printer’s network settings.</small>${formBtn('Connect', 'arrow-right')}</form>`,
      'pencil',
      open,
    )
  }
  function account() {
    return btn(
      'plugin-help',
      `<span class="grow">Sign in to your Bambu account<small>Opens in Orca desktop for cloud printing</small></span>${i('chevron-right')}`,
      'user-round',
      'listbtn',
      'bambu',
    )
  }
  async function search() {
    sheet(
      'Add Bambu printer',
      `<div id="bambu-results" aria-live="polite">${spinner}<p>Looking on your network. This takes a few seconds.</p></div>`,
    )
    const results = $('#bambu-results')
    let networks = [],
      problem = ''
    try {
      const data = await api('printers/bambu/find', {})
      found = data.printers
      networks = data.networks
    } catch (e) {
      if (e.status === 401) throw e
      found = []
      problem = e.message
    }
    if (!results.isConnected) return
    results.innerHTML =
      found
        .map((p, n) =>
          btn(
            p.saved ? 'choose-printer' : 'bambu-pick',
            `<span class="grow">${esc(p.model)}<small>${esc(p.host)} · ${esc(p.serial)}</small></span>${p.saved ? '<span class="pill ready">Added</span>' : i('chevron-right')}`,
            'printer',
            'listbtn',
            p.saved || n,
          ),
        )
        .join('') +
      (found.length
        ? ''
        : note(
            problem
              ? esc(problem)
              : networks.length
                ? `No Bambu printers answered on ${esc(networks.join(' or '))}. Check that the printer is on, or enter its address.`
                : 'ForgeSlice can’t tell which network your printer is on. Enter its address below.',
            'wifi-off',
          )) +
      btn('bambu-find', 'Search again', 'refresh-cw', 'wide') +
      manual(!found.length) +
      account()
  }
  function form(p, saved) {
    sheet(
      saved ? 'Edit printer' : 'Connect ' + p.model,
      `<form id="bambu" data-id="${esc(saved ? p.id : '')}">
      ${saved ? '' : `<p>On the printer’s screen, open the network settings and find the <strong>Access Code</strong>. <a href="${codeHelp}" target="_blank" rel="noopener noreferrer">Bambu’s guide ↗</a></p>`}
      ${field('Access code', 'code', '', saved ? 'Saved · leave blank to keep' : 'From the printer’s screen', 'text', `autocomplete="off" autocapitalize="none" autocorrect="off" spellcheck="false" maxlength="32" ${saved ? '' : 'required'}`)}
      ${field('Printer name', 'name', p.name || p.model.replace('Bambu Lab ', ''), 'Workshop P1S', 'text', 'maxlength="60" required')}
      ${saved ? field('IP address', 'host', p.url, '', 'text', 'autocapitalize="none" maxlength="253" required') : `<input type="hidden" name="host" value="${esc(p.host)}">`}
      ${
        p.serial
          ? `<input type="hidden" name="serial" value="${esc(p.serial)}">`
          : field('Serial number', 'serial', '', 'Shown in the printer’s device info', 'text', 'autocapitalize="characters" autocomplete="off" maxlength="20" required')
      }
      ${
        saved
          ? group(
              'Camera settings',
              `<p>P1 and A1 cameras work without setup. X1, P2 and H2 cameras use RTSP and need a gateway that provides MJPEG or JPEG.</p>
              ${field('Live stream URL', 'camera_url', p.camera_url, 'http://gateway/stream.mjpeg', 'url')}${field('Snapshot URL', 'snapshot_url', p.snapshot_url, 'http://gateway/frame.jpeg', 'url')}`,
              'camera',
            )
          : ''
      }
      ${formBtn(saved ? 'Save printer' : 'Connect printer', 'printer')}
      ${saved ? btn('del-printer', 'Remove printer', 'trash-2', 'wide danger', p.id) : ''}</form>`,
    )
    if (!saved) $('#bambu [name=code]').focus()
  }
  async function lookup(host) {
    const data = await api('printers/bambu/find', { host })
    const p = data.printers[0]
    if (p.saved) throw Error('This printer is already added.')
    form(p)
  }
  async function submit(el, body) {
    await saved(await api('printers/bambu', { ...body, id: el.dataset.id }))
  }
  function speed(status) {
    sheet(
      'Print speed',
      levels
        .map((name, n) =>
          btn(
            'bambu-speed',
            `<span class="grow">${name}</span>${status.speed_level === n + 1 ? i('check') : ''}`,
            'gauge',
            'listbtn',
            n + 1,
          ),
        )
        .join(''),
    )
  }
  return {
    edit: (p) => form(find(p.id), true),
    lookup,
    submit,
    speed,
    actions: {
      'bambu-find': search,
      'bambu-pick': (n) => form(found[n]),
      'bambu-speed': (level) => control('speed', { level: Number(level) }),
    },
  }
}
