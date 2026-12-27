// Keep setup beside the live desktop. Orca owns accounts, permissions and activation.
const cloud = [
  ['Sign in inside Orca', 'Finish the setup wizard. On Home, sign in to the same OrcaCloud account you used on your phone.'],
  ['Find your subscriptions', 'Open the top-left menu → Plugins and tap Refresh. Look for the Subscribed label.'],
]
const permissions = 'Review permissions. Wait for Activated, then expand the row and check that the feature is enabled.'
const restart = 'Save your work and quit Orca. Once the desktop restarts, tap Reconnect.'
const online = ['Show Bambu Cloud', 'With the main Orca window focused, open Preferences → Online. Under Cloud Providers, tick Enable Bambu Cloud.', 'prefs']
const signIn = ['Connect your printer', 'On Home, expand Bambu Cloud and tap its Login, below Orca Cloud. Choose your Bambu profile in Prepare, then check the printer name and status in Device.']
const steps = {
  cloud: [...cloud,
    ['Download & activate', 'Tick Activate beside a trusted plug-in. Orca installs it for you. ' + permissions],
    ['Check the result', 'Open its new tab or tool. If it did not load, see Diagnostics in Plugins and check for a Linux x86-64 or universal build.'],
  ],
  maker: [...cloud,
    ['Activate the browsing tab', 'Find your MakerWorld browsing plug-in and tick Activate. ' + permissions],
    ['Browse in Orca', 'Open the MakerWorld tab. If it needs a restart, save and quit Orca, then reconnect. Open downloaded 3MF files with File → Open.'],
  ],
  bambu: [
    online,
    ['Check the network plug-in', 'If Home offers an install link under Bambu Cloud, review it in Orca. You can also use Preferences → Online → Enable Bambu network plug-in.'],
    signIn,
  ],
  bamboo: [...cloud,
    ['Check the publisher', 'Only if you trust this unofficial integration, tick Activate for Persano’s Bamboo Network Plugin. Review its permissions and wait for Activated.'],
    ['Restart Orca', restart], online, signIn,
  ],
}
const titles = {
  cloud: 'Activate subscriptions', maker: 'MakerWorld', bambu: 'Bambu Lab', bamboo: 'Bamboo Network', local: 'Local plug-in',
}
const bambooHub = 'https://cloud.orcaslicer.com/app/plugins/shared-plugins/5d35283e-0378-474d-8d3a-6d8f718fddeb'
const makerHome = 'https://makerworld.com/en'
export function makerLink(value) {
  try {
    const url = new URL(value)
    if (url.protocol === 'https:' && ['makerworld.com', 'www.makerworld.com'].includes(url.host) &&
        !url.username && !url.password && /^\/(?:[a-z-]+\/)?models\/\d+/i.test(url.pathname)) return url.href
  } catch {
    // A plain search term.
  }
}

export function pluginGuide(ui, menu, hub) {
  const { $, btn, ib, esc, i, link, note } = ui
  let topic = '', index = 0, filename = '', searchText = ''
  function handoff(term) {
    const model = makerLink(term)
    if (model) return model.match(/\/models\/(\d+)/i)[1]
    if (!term || term.length > 120 || /:\/\/|[\x00-\x1f\x7f]/.test(term)) return ''
    return term
  }
  function sequence(key) {
    if (key === 'browse') return [
      ['Open the MakerWorld tab', searchText
        ? 'Tap its empty search box. Use Type search for “' + searchText + '”, then tap Enter.'
        : 'Select the MakerWorld tab in Orca. If it is missing, open the help button → MakerWorld → Guide me in Orca.', searchText ? 'search' : ''],
      ['Open a download', 'Use File → Open. For the mobile queue, save a 3MF to /exchange and open the folder button to import it.'],
    ]
    if (key !== 'local') return steps[key]
    return [
      ['Choose a local file', 'Open the top-left menu → Plugins → Install local plugin. Wait for the file picker.'],
      ['Fill the file picker', 'Tap Type path below, verify /exchange/' + filename + ' and tap Open.', 'path'],
      ['Allow and activate', 'Check the author and permissions, then tick Activate. If a restart is required, save your work, quit Orca and reconnect.'],
      ...(filename === 'makerworld_tab.py'
        ? [['Browse MakerWorld', 'Choose the MakerWorld tab. Open downloaded profiles manually with File → Open. Save a model to /exchange to bring it into Prepare.']]
        : []),
    ]
  }
  function coach(change = 0) {
    const panel = $('#desk-coach')
    if (!panel) return
    const list = sequence(topic)
    index += change
    if (!list?.[index]) {
      topic = ''
      panel.innerHTML = ''
      return
    }
    const [name, text, action] = list[index]
    panel.innerHTML = `<div class="coach-controls">
      ${ib('guide-step', 'chevron-left', 'Previous step', '-1', 'compact' + (index ? '' : ' hidden'))}
      <span class="grow">${index + 1}/${list.length} · ${esc(name)}</span>
      ${btn('guide-step', index === list.length - 1 ? 'Done' : 'Next', '', 'compact', '1')}
      ${ib('guide-end', 'x', 'Hide guide', '', 'icon')}</div>
      <div class="coach-text">${esc(text)}
      ${action ? btn('guide-key', action === 'path' ? 'Type path' : action === 'search' ? 'Type search' : 'Preferences', '', 'compact', action) : ''}</div>`
    panel.scrollTop = 0
  }
  function external(url, label) {
    return `<a class="button wide" href="${esc(url)}" target="_blank" rel="noopener noreferrer">${i('globe')}${label} ${i('arrow-up-right', 16)}</a>`
  }
  function makerActions(term) {
    const model = makerLink(term)
    const search = term && !model && !/^https?:/i.test(term)
    const url = model || (search ? makerHome + '/search/models?keyword=' + encodeURIComponent(term) : makerHome)
    return `<div class="plug-phone"><h3>On your phone</h3>
      ${external(url, model ? 'Open this model' : search ? 'Search MakerWorld' : 'Browse MakerWorld')}
      ${btn('upload', 'Import STL or 3MF', 'file-up', 'wide')}
      <p>Save the file to your phone, then import it here for the mobile queue.</p></div>`
  }
  function center() {
    return `<div class="plug-group">
      ${menu('plugin-help', 'cloud-download', titles.cloud, 'Refresh, install and activate', 'cloud')}
      ${menu('plugin-help', 'box', 'MakerWorld', 'Browse models inside Orca or on your phone', 'maker')}
      ${menu('bambu-account', 'user-round', 'Bambu Lab account', 'Sign in and choose a printer in Orca')}
    </div>`
  }
  function desktopStatus(key, state) {
    const messages = {
      builtin: 'Start Orca here to use desktop plug-ins.',
      starting: key === 'bambu'
        ? 'Starting Orca… The Bambu sign-in guide will open automatically.'
        : 'Starting Orca… This can take a minute on the first launch.',
      external: 'Waiting for your separate Orca desktop. In your server’s Docker dashboard, select studio and tap Start. If it’s running, check that both containers share the same desktop connection.',
      shared: 'This server can’t isolate Orca from your workshop files. Only start it if you trust the desktop and its plug-ins.',
      shared_failed: 'Orca couldn’t start. Check available memory and storage. Orca and its plug-ins will have access to your workshop files.',
      busy: 'Orca is open on another screen. Disconnect there, then try again.',
      locked: 'ForgeSlice is updating. Try again after the update finishes.',
      disabled: 'Desktop access is turned off on this server.',
      unavailable: 'This installation has no built-in desktop. In your server’s Docker dashboard, update ForgeSlice to the full image.',
      failed: 'Orca couldn’t start. Check available memory and storage, then try again.',
      timeout: 'Orca hasn’t connected yet. Check the server’s Docker dashboard, then try again.',
      offline: 'Couldn’t reach ForgeSlice. Check your connection and try again.',
    }
    let button = ''
    if (state === 'shared' || state === 'shared_failed')
      button = btn('start-shared', 'Start built-in Orca', 'monitor', 'wide primary', key)
    else if (state === 'builtin' || state === 'failed')
      button = btn('start-studio', state === 'failed' ? 'Try again' : 'Start Orca desktop', 'monitor', 'wide primary', key)
    else if (!['starting', 'disabled'].includes(state))
      button = btn('retry-studio', 'Check again', 'refresh-cw', 'wide', key)
    return '<div class="desktop-status" role="status">' + note(messages[state] || messages.offline, 'monitor') + '</div>' + button
  }
  function content(key, state, term) {
    const ready = state === 'ready'
    const action = ready
      ? btn('connect-studio', key === 'bambu' ? 'Show Bambu setup' : key ? 'Guide me in Orca' : $('#desktop-view') ? 'Return to desktop' : 'Open desktop', 'monitor', 'wide primary', key)
      : desktopStatus(key, state)
    const start = key === 'maker' ? makerActions(term) + '<h3>Inside Orca</h3>' +
      (ready ? btn('connect-studio', handoff(term) ? 'Search in Orca' : 'Use installed tab', 'search', 'wide', 'browse') : '') :
      key === 'bambu' || key === 'bamboo'
        ? `<p>Orca handles Bambu sign-in and printing. Use one network plug-in at a time. The built-in option needs no OrcaCloud subscription.</p>
           <div class="plug-switch">${['bambu','bamboo'].map(id => btn('plugin-help', id === 'bambu' ? 'Orca built-in' : 'Hub subscription', '', id === key ? 'selected' : '', id, 'aria-pressed="' + (key === id) + '"')).join('')}</div>` : ''
    const setup = key
      ? `<ol class="plug-steps">${sequence(key).map(([title, text]) =>
          `<li><strong>${esc(title)}</strong><small>${esc(text)}</small></li>`).join('')}</ol>`
      : center()
    const extra = key === 'maker'
      ? `<h3>No browsing tab in your list?</h3><p>Royrdan’s unofficial MakerWorld Tab is a separate download. Skip this if you already have a browsing plug-in.</p>
         ${btn('maker-review', 'Review MakerWorld Tab', 'download', 'wide')}`
      : key === 'bamboo'
        ? external(bambooHub, 'Persano’s Hub listing') + '<p>' + link('https://github.com/persano/bamboo-network-plugin', 'Publisher instructions') + '</p>'
        : ''
    const installed = ready
      ? `<div class="plug-stock"><div class="row"><h3 class="grow">On this desktop</h3>${ib('plugin-refresh', 'refresh-cw', 'Refresh installed list')}</div>
         <div id="plugin-list" aria-live="polite"><small>Reading install records…</small></div></div>`
      : ''
    if (key === 'bambu') return action +
      (ready ? '<p>Use a private connection. Your Orca desktop stays signed in after you disconnect.</p>' :
        btn('bambu-find', 'Find a printer on my network', 'search', 'wide')) +
      '<details><summary>Setup help and Hub subscriptions</summary>' + start + setup + '</details>' +
      btn('plugin-help', 'All plug-ins', 'arrow-left', 'wide')
    return start + action + setup + extra + installed +
      (key === 'bambu' || key === 'bamboo' ? '' : external(hub, 'OrcaCloud Plugin Hub')) +
      (key ? btn('plugin-help', 'All plug-ins', 'arrow-left', 'wide') :
        btn('stage-plugin', 'Check a local plug-in', 'file-up', 'wide') +
        (ready ? btn('exchange', 'Manage exchange files', 'folder-open', 'wide') : '') +
        note('Only activate trusted plug-ins. They can access desktop files and the network. Your desktop stays signed in after disconnecting.', 'lock-keyhole') +
        '<p>Rotate for more space. Tap Zoom to pan and Fit to see the full window.</p>')
  }
  function inventory(info) {
    if (!info.available) return '<small>Install records unavailable. Check Plugins in Orca or update both containers.</small>'
    const items = info.plugins.map(p => `<div class="plug-record"><strong>${esc(p.plugin_name)}</strong>
      <small>${p.installed_from === 'cloud' ? 'Subscribed' : 'Local'}${p.installed_version ? ' · ' + esc(p.installed_version) : ''}
      ${p.enabled === null ? '' : ' · Auto-load ' + (p.enabled ? 'on' : 'off')}</small></div>`)
    if (info.network_library) items.push('<div class="plug-record"><strong>Bambu network library</strong><small>File present · Check Device for connection</small></div>')
    return (items.join('') || '<small>No installation records found yet.</small>') +
      '<small>All desktop accounts. Open Plugins → Refresh in Orca to see subscriptions and live status.</small>'
  }
  return {
    content, inventory, coach,
    title: key => titles[key] || 'Orca desktop',
    start(key, file, term) {
      searchText = key === 'browse' ? handoff(term) : ''
      topic = key
      filename = file || ''
      index = 0
      coach()
    },
    search: () => searchText,
    path: () => filename && '/exchange/' + filename,
  }
}
