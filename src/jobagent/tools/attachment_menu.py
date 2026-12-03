"""The observed Jobvite attachment menu, bound to its original document slot.

The menu's file inputs already exist in hidden, body-level dialogs. Their DOM
order does not identify a resume or cover letter. Only the source dialog opened
by that slot's own Select button may provide its input.
"""

OWNER_JS = r'''e => {
 const clean=t=>(t||'').replace(/\s+/g,' ').trim();
 if(!e.matches('button[type=button][jv-add-attachment][aria-haspopup=true]') || e.disabled)return null;
 const role=clean(e.getAttribute('attachment-label'));
 if(!/^(Resume|Cover Letter)$/i.test(role))return null;
 const box=e.closest('.jv-apply-section');
 if(!box || box.querySelectorAll('button[jv-add-attachment]').length!==1 ||
    box.querySelector('input:not([type=hidden]):not([type=file]),select,textarea:not([id^=jv-edit-resume-textarea])'))return null;
 const ids=(e.getAttribute('aria-labelledby')||'').split(/\s+/).filter(Boolean);
 const caption=clean(ids.map(id=>e.ownerDocument.getElementById(id)?.textContent||'').join(' ') || e.getAttribute('aria-label'));
 if(!caption || !caption.toLowerCase().includes(role.toLowerCase()))return null;
 return box;
}'''


def resolve(page, trigger):
    """Open only this trigger's source menu; return its one file input.

    Returns None when the control is not this observed component. A recognized
    but ambiguous menu raises ValueError before any file is dispatched.
    """
    if not trigger.evaluate(OWNER_JS):
        return None
    frame = trigger.owner_frame() if hasattr(trigger, 'owner_frame') else trigger.element_handle().owner_frame()
    dialogs = frame.locator('[role=dialog][aria-label="Attachment Options"]')
    before = [dialogs.nth(i).element_handle() for i in range(dialogs.count()) if dialogs.nth(i).is_visible()]
    if before:
        raise ValueError('An attachment source menu was already open')
    trigger.click(timeout=8000)
    opened = dialogs.filter(visible=True)
    opened.first.wait_for(state='visible', timeout=5000)
    if opened.count() != 1 or trigger.get_attribute('aria-expanded') != 'true':
        raise ValueError('The document slot did not open exactly one attachment menu')
    dialog = opened.first
    # Jobvite retains the inactive paste editor in the same dialog. It must
    # stay hidden, and no candidate/other visible answer field may be present.
    if dialog.locator('input:not([type=file]):not([type=hidden]),select,textarea').filter(visible=True).count():
        raise ValueError('The attachment menu contains unrelated visible fields')
    inputs = dialog.locator('input[type=file]')
    labels = dialog.locator('label[jv-file-input][for]').filter(visible=True)
    if inputs.count() != 1 or labels.count() != 1 or inputs.first.is_disabled():
        raise ValueError('The attachment menu has no unique enabled file source')
    if labels.first.get_attribute('for') != inputs.first.get_attribute('id'):
        raise ValueError('The file source label does not name this menu input')
    if labels.first.inner_text().strip() != 'File':
        raise ValueError('The attachment source is not a local file')
    # No click on the File label is necessary: this exact labelled native input
    # is the file source in the menu the agent just opened.
    return inputs.first
