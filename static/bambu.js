// Keep sign-in in Orca's own window. Only guide the viewport and the next step.
export function bambuAccount(ui, focus) {
  const { $, api, btn, ib, report } = ui
  let active = false, page = '', status = {}, timer, generation = 0
  const steps = { setup: 'Setup', home: 'Account', login: 'Login', device: 'Printer' }
  const button = (id, label) => btn('bambu-step', label, '', 'compact', id)
  const cloudVisible = info => ['home', 'network'].includes(info.bambu_hint)

  function recommended(info) {
    if (info.dialog === 'login') return 'login'
    if (info.dialog === 'preferences') return 'setup'
    if (info.bambu_hint) return cloudVisible(info) ? 'home' : 'setup'
    return info.network_library ? 'home' : 'setup'
  }
  function setup() {
    switch (status.bambu_hint) {
      case 'wizard':
        return 'Finish the Orca setup wizard first. Include your Bambu printer model when choosing printers.'
      case 'stealth':
        return 'In Preferences → Online, turn off Stealth mode if you want cloud access. Then enable Bambu Cloud.'
      case 'panel':
        return 'In Preferences → Online, clear “Hide login side panel” and enable Bambu Cloud.'
      case 'network':
        return 'In Preferences → Online, check “Enable Bambu network plug-in”. Review the download in Orca.'
      case 'home':
        return 'Bambu Cloud is enabled. If Login is missing, check “Enable Bambu network plug-in” in Preferences → Online.'
      default:
        return 'Open Preferences → Online. Turn on “Enable Bambu Cloud”, close Preferences and tap Account.'
    }
  }
  function render() {
    const panel = $('#desk-coach')
    if (!panel) return
    let text, controls
    if (page === 'setup') {
      text = setup()
      controls = (status.bambu_hint === 'wizard' || status.dialog === 'preferences' ? '' :
        btn('guide-key', 'Preferences', 'settings', 'compact', 'prefs')) + button('home', 'Account →')
    } else if (page === 'home') {
      text = status.network_library && status.bambu_hint !== 'network'
        ? 'Tap Home → Bambu Cloud → Login. If you see your name, go to Printer.'
        : 'Tap Home → Bambu Cloud. Use the install link if shown. Tap Fit for prompts, then Login.'
      controls = button('setup', 'Setup') + button('login', 'Zoom login') + button('device', 'Printer →')
    } else if (page === 'login') {
      text = 'Check for Bambu’s login. Tap a field in Orca, then type or paste below. Complete verification in Orca.'
      controls = button('home', '← Account') + button('device', 'Choose printer →')
    } else {
      text = 'In Prepare, select your Bambu printer profile. Open Device and check the printer name and status. Print from Orca.'
      controls = button('home', '← Account') + btn('guide-end', 'Done', 'check', 'compact')
    }
    panel.innerHTML = `<div class="coach-controls"><span class="grow">Bambu Lab · ${steps[page]}</span>
      ${ib('plugin-help', 'circle-help', 'Bambu setup help', 'bambu')}
      ${ib('guide-end', 'x', 'Hide guide')}</div>
      <div class="coach-text">${text}</div><div class="bambu-controls">${controls}</div>`
    panel.scrollTop = 0
  }
  function show(next) {
    if (!active || !Object.hasOwn(steps, next)) return
    page = next
    render()
    if (page === 'setup' && status.dialog === 'preferences') focus('preferences')
    else focus(page === 'home' ? 'account' : page === 'login' ? 'login' : '')
  }
  function pause() {
    clearTimeout(timer)
    generation++
  }
  function mount() {
    if (!active) return
    pause()
    const gen = generation
    const refresh = async () => {
      if (gen !== generation) return
      if (!document.hidden && !$('#sheet[open]')) {
        let info
        try {
          info = await api('studio/plugins')
        } catch (error) {
          if (gen !== generation) return
          if (error.status === 401) return report(error)
        }
        if (gen !== generation) return
        // Older studio containers and unavailable snapshots still get manual controls.
        const before = status
        if (info?.available) status = info
        if (!page || (status.dialog && status.dialog !== before.dialog)) {
          show(recommended(status))
        } else if (page === 'setup' && status.dialog !== 'preferences' &&
            (before.dialog === 'preferences' || (cloudVisible(status) && !cloudVisible(before)))) {
          show(recommended(status))
        } else if (page === 'login' && before.dialog === 'login' && !status.dialog) {
          // A closed dialog might mean Cancel. Never claim that sign-in succeeded.
          show('home')
        } else if (before.bambu_hint !== status.bambu_hint || before.dialog !== status.dialog ||
                   before.network_library !== status.network_library) render()
      }
      if (gen === generation) timer = setTimeout(refresh, 1500)
    }
    if (page) show(page)
    refresh()
  }
  return {
    active: () => active,
    open() {
      active = true
      page = ''
      status = {}
    },
    close() {
      pause()
      if (active) focus('')
      active = false
      page = ''
      status = {}
    },
    pause, mount, show,
  }
}
