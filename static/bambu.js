import { browserLogin } from './bambu-login.js'

// Orca initiates sign-in and owns the account. Guide buttons frame the live
// window, never click guessed screen coordinates or infer successful sign-in.
export function bambuAccount(ui, focus) {
  const { $, api, btn, ib, report } = ui
  const browser = browserLogin(ui)
  let active = false, page = '', status = {}, timer, generation = 0
  const steps = { setup: 'Setup', home: 'Account', login: 'Login', device: 'Printer', prompt: 'Orca message' }
  const button = (id, label) => btn('bambu-step', label, '', 'compact', id)
  const zoom = (id, label) => status.bounds ? button(id, label) : ''
  const preferences = () => btn('guide-key', 'Preferences', 'settings', 'compact primary', 'prefs')
  const wizard = () => status.dialog === 'wizard' || (!status.dialog && status.bambu_hint === 'wizard')
  const missing = () => status.bambu_hint === 'network' || !status.network_library
  function recommended() {
    if (status.dialog === 'login') return 'login'
    if (['prompt', 'download'].includes(status.dialog)) return 'prompt'
    if (wizard() || status.dialog === 'preferences') return 'setup'
    if (status.bambu_hint) return ['home', 'network'].includes(status.bambu_hint) ? 'home' : 'setup'
    return status.network_library ? 'home' : 'setup'
  }
  function setup() {
    const inPrefs = status.dialog === 'preferences'
    if (status.bambu_hint === 'stealth')
      return 'In Preferences → Online, turn off Stealth mode for cloud access. Then enable Bambu Cloud.'
    if (status.bambu_hint === 'panel')
      return 'In Preferences → Online, clear “Hide login side panel” and enable Bambu Cloud.'
    if (status.bambu_hint === 'network' || (status.bambu_hint === 'home' && missing()))
      return 'Choose Online → Enable Bambu network plug-in. Review the download in Orca, then close Preferences.'
    if (status.bambu_hint === 'home')
      return inPrefs ? 'Bambu Cloud is enabled. Close Preferences with Esc to see the account.' :
        'If Login is missing, check Preferences → Online → Enable Bambu network plug-in.'
    return inPrefs ? 'Tap Online. Turn on “Enable Bambu Cloud” and check “Enable Bambu network plug-in”.' :
      'Tap the Home tab in Orca, then Preferences → Online. Turn on “Enable Bambu Cloud”.'
  }
  function render() {
    const panel = $('#desk-coach')
    if (!panel) return
    let text, controls, title = steps[page]
    if (page === 'setup' && wizard()) {
      title = 'Setup wizard'
      text = 'Finish the Orca setup wizard. Choose your printer, leave Stealth Mode off for cloud access and review the Bambu network plug-in.'
      controls = button('setup', 'Whole wizard') + zoom('fields', 'Zoom center') + zoom('next', 'Zoom to Next')
    } else if (page === 'setup') {
      text = setup()
      controls = status.dialog === 'preferences'
        ? zoom('online', 'Zoom Online') + zoom('plugin', 'Zoom plug-in') +
          btn('desk-key', 'Close', '', 'compact', '65307')
        : button('home', 'Account view') + preferences()
    } else if (page === 'home') {
      if (missing()) {
        title = 'Network plug-in'
        text = 'In Preferences → Online, enable the Bambu network plug-in. You can also use the install link if Orca shows one.'
        controls = button('home', 'Account view') + preferences()
      } else {
        text = 'Tap Home → Bambu Cloud → Login in Orca. If your name is already there, choose Printer.'
        controls = button('setup', 'Setup') + button('home', 'Account view') +
          (status.bounds ? '' : button('login', 'Login view')) + button('device', 'Printer')
      }
    } else if (page === 'prompt') {
      text = status.dialog === 'download' ? 'Review the Bambu network plug-in download in Orca. Follow any restart instructions there.' :
        'Read Orca’s message before choosing an option. If the cloud agent is unavailable, check the network plug-in in Preferences → Online.'
      controls = button('prompt', 'Center message') + zoom('corner', 'Zoom to ×')
    } else if (page === 'login' && status.browser_login) {
      text = 'Orca has a Bambu sign-in link ready for this browser.'
      controls = btn('bambu-browser', 'Browser sign-in', 'globe', 'compact primary') + button('login', 'Center login')
    } else if (page === 'login') {
      text = 'Check for Bambu Lab. Tap Google or System Browser Login to use this browser. For email, tap a field to type. Tab moves focus and Enter selects.'
      controls = button('login', 'Center login') +
        (status.bounds ? zoom('fields', 'Zoom fields') + zoom('corner', 'Zoom to ×') : button('home', 'Account view'))
    } else {
      text = 'In Prepare, select your Bambu printer profile. Open Device and check the printer name and status. Print from Orca.'
      controls = button('home', 'Account view') + btn('guide-end', 'Done', 'check', 'compact primary')
    }
    panel.innerHTML = `<div class="coach-controls"><span class="grow">${page === 'login' ? 'Orca' : 'Bambu Lab'} · ${title}</span>
      ${ib('plugin-help', 'circle-help', 'Bambu setup help', 'bambu')}
      ${ib('guide-end', 'x', 'Hide guide')}</div>
      <div class="coach-text">${text}</div><div class="bambu-controls">${controls}</div>
      <div class="desk-hint">Tap to click · In Pan, swipe to move and pinch to zoom</div>`
    panel.scrollTop = 0
  }
  function frame() {
    if (page === 'device') return focus('')
    if (page === 'setup' && wizard()) return focus('wizard', status.bounds)
    if (page === 'setup' && status.dialog === 'preferences') return focus('preferences', status.bounds)
    if (page === 'prompt' || page === 'login') return focus(page, status.bounds)
    // No position on older studios. Keep setup fully visible until the user
    // chooses a view or the known window position arrives.
    if (page === 'setup' && !status.bounds) return focus('setup')
    focus('account', status.bounds)
  }
  function show(next) {
    if (!active) return
    if (['next', 'online', 'plugin', 'fields', 'corner'].includes(next)) return focus(next, status.bounds)
    if (!Object.hasOwn(steps, next)) return
    if (page === 'login' && next !== 'login') $('#desk-type')?.blur()
    page = next
    render()
    frame()
  }
  function pause() {
    clearTimeout(timer)
    generation++
    browser.reset()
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
          info = await api('studio/plugins', undefined, undefined, AbortSignal.timeout(5000))
        } catch (error) {
          if (gen !== generation) return
          if (error.status === 401) return report(error)
        }
        if (gen !== generation) return
        const before = status
        if (info?.available) status = info
        const changed = before.bambu_hint !== status.bambu_hint || before.network_library !== status.network_library ||
          before.browser_login !== status.browser_login
        if (!page || before.dialog !== status.dialog || (page === 'setup' && changed && !status.dialog)) {
          show(recommended())
        } else {
          if (changed) render()
          // Stable polls must not undo a user's zoom or drag.
          if (status.bounds && String(before.bounds) !== String(status.bounds)) frame()
        }
        if (page === 'login' && status.browser_login && !before.browser_login) browser.open()
      }
      if (gen === generation) timer = setTimeout(refresh, 1000)
    }
    if (page) show(page)
    refresh()
  }
  return {
    active: () => active,
    loginVisible: () => active && page === 'login' && status.dialog === 'login' && !status.browser_login,
    browser,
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
