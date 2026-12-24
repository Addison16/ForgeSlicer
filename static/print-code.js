// Only signed-in operators edit printer code. The slice form sends a printer ID and revision.
export function printCodeUI(ui) {
  const { $, api, btn, esc, find, formBtn, group, i, note, sheet, consoleView, current, saved } = ui

  function button(p) {
    if (!p || p.machine === 'bambu') return ''
    return btn(
      'print-code',
      `<span class="grow">Start &amp; end G-code<small>${p.print_code ? 'Custom' : 'SimpleAF defaults'}</small></span>${i('chevron-right', 16)}`,
      'pencil',
      'listbtn code-button',
      p.id,
    )
  }

  function edit(id) {
    const printer = find('printers', id)
    const defaults = current().default_print_code
    const code = printer.print_code || defaults
    function editor(key, label, rows) {
      return `<div class="code-label"><label class="grow" for="code-${key}">${label}</label>
        ${btn('reset-code', 'Reset', 'rotate-ccw', 'link', key, 'aria-label="Reset ' + label + '"')}</div>
        <textarea id="code-${key}" name="${key}" rows="${rows}" spellcheck="false" autocapitalize="none"
          autocomplete="off" autocorrect="off" maxlength="8192" required>${esc(code[key])}</textarea>`
    }
    sheet(
      'Start & end G-code',
      `<form id="print-code" data-id="${esc(id)}" data-revision="${esc(printer.revision)}">
      <div class="code-device">${i('printer')}<strong class="grow">${esc(printer.name)}</strong>
        ${btn('editor-console', 'Console', 'messages-square', 'link', id, 'aria-expanded="false" aria-controls="editor-console"')}</div>
      <div id="editor-console"></div>
      <p>For future slices and exports. Saving won’t run commands.</p>
      ${editor('before', 'Before print', 7)}
      ${editor('after', 'After print', 2)}
      <details class="code-help"><summary>SimpleAF commands &amp; variables ${i('chevron-down', 16)}</summary>
        <p>Keep M140 S0 and M104 S0 before START_PRINT. Keep both temperature values on that macro’s line. Include END_PRINT once in After print. Layer tracking is added automatically.</p>
        <p>Use one command per line. Long lines wrap on your screen. Only first-layer temperatures and adaptive mesh bounds are supported as variables.</p>
        <p>Check your printer’s mesh limits before using adaptive bounds. <a href="https://pellcorp.github.io/creality-wiki/slicer_settings/" target="_blank" rel="noopener noreferrer">SimpleAF guide ↗</a></p>
        <div class="code-review"><pre>MESH_MIN={adaptive_bed_mesh_min[0]},{adaptive_bed_mesh_min[1]} MESH_MAX={adaptive_bed_mesh_max[0]},{adaptive_bed_mesh_max[1]}</pre></div>
        <p>Add optional parameters on the START_PRINT line.</p>
        <p>Reset restores a section’s default in this editor. Close without saving to discard edits.</p>
      </details>
      ${note('Commands can move or heat the printer. Check the code before printing.', 'triangle-alert', 'warn')}
      ${formBtn('Save G-code', 'save')}
    </form>`,
    )
  }

  async function submit(form, body) {
    const { id, revision } = form.dataset
    const updated = await api('printers/' + id + '/gcode', { ...body, revision }, 'PUT')
    if (!current()) return
    saved(updated, form.isConnected)
  }

  function review(job) {
    const code = job.metrics?.print_code || job.print_code
    if (!code) return ''
    return group(
      job.kind === 'project' ? 'Custom G-code templates' : 'Custom print G-code',
      `<div class="code-review"><strong>Before print</strong><pre>${esc(code.before)}</pre>
      <strong>After print</strong><pre>${esc(code.after)}</pre></div>`,
      'pencil',
    )
  }

  function matches(job, printer) {
    const code = job.print_code
    if (!code) return !printer.print_code
    return (
      job.printer === printer.id &&
      code.before === printer.print_code?.before &&
      code.after === printer.print_code?.after
    )
  }

  return {
    button,
    submit,
    review,
    matches,
    actions: {
      'print-code': edit,
      'editor-console': (id, button) => {
        const host = $('#editor-console')
        const show = !host.firstElementChild
        button.setAttribute('aria-expanded', String(show))
        if (show) consoleView.mount(find('printers', id), host)
        else {
          consoleView.unmount()
          host.replaceChildren()
        }
      },
      'reset-code': (key) => {
        const field = $('#code-' + key)
        field.value = current().default_print_code[key]
        $('.problem', $('#sheet')).replaceChildren()
      },
    },
  }
}
