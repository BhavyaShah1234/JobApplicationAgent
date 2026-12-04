"""A read-only map of Oracle's saved profile records and the one editor that may be open, from the author's own markup.

It reads. It presses nothing, calls no framework code, sends nothing and writes no attribute or property to the page. It adopts and
verifies nothing: what it returns is what the portal shows (titles, subtitles and editor values are the candidate's own history and
stay private). Anything that is not the recognised shape is listed under ``problems`` and never widens what belongs to what.

Result (JSON-serialisable)::

    {"frames": [{"frame": <PageView frame key>, "route": "https://host/path", "document_epoch": str | None,
                 "blocks": [{"block_id": str, "entity": str, "variant": "tiles" | "skills", "required": bool, "region_label": str,
                             "records": [{"tile_id": str, "title": str, "subtitle": str, "invalid": bool, "read_only": bool,
                                          "active": bool, "edit": <action>, "delete": <action>}],
                             "list_disabled": bool,
                             "editor": None | {"active_tile_id": str | None, "pinned": bool, "fields": [<field>],
                                               "save": <action>, "cancel": <action>},
                             "problems": [str]}],
                 "problems": [str]}]}

A block the portal declares empty (the captured optional Licenses section, or a required Education section holding only its own Add
button) has ``records: []`` and ``empty_declared: true``; the Education one also describes that button under ``add``. This is a
reading, not a permission: nothing here presses Add, and the application guard keeps blocking such an Education section.

``<action>``: ``{"count", "tag", "type", "type_attribute", "bind_matches", "overrides": [...], "owned_by_application_form",
"disabled", "shown", "supported_type", "actionable_now"}``. ``count`` is how many such controls the record or footer holds; every other key describes
the single one (absent unless count is 1). A hover-only control is counted although it is not ``shown``.

``<field>``: ``{"key", "kind": "select" | "text" | "textarea" | "checkbox" | "radio" | "month_year", "id", "label", "required",
"disabled", "value"}``, plus ``checked`` for a checkbox, ``options: [{"caption", "selected"}]`` for a radio group and, for a
month / year pair, ``parts: [{"part": "month" | "year", "id", "disabled", "value"}]`` (its own ``value`` is empty: no date is
composed here). ``required`` is true when the control OR its row's authored label says so: a date row marks only its label.
A row or control that is not understood is a problem, never silently left out.

``records`` lists only shown cards. The portal may hide the whole record list while an editor is open, so ``active_tile_id`` comes from
the active mark among ALL authored cards of that one list, shown or not: exactly one, with an identifier no other card of the list has,
and not hidden apart from its list. Nothing else of a hidden card is read or reported, and none of its actions is described.

Identifiers (``block_id``, ``tile_id``, field ``id``) are the author's, generated per document: a controller may use them only inside
the very document that was mapped, after mapping it again and finding the same owner, never across a navigation or by id alone.
"""
from urllib.parse import urlsplit

from jobagent.tools import application_handoff

BINDS = {
    "edit": "click: $parent.editProfileItem.bind($parent)",
    "delete": "click: $parent.onDelete.bind($parent)",
    "save": "click: save, disable: isValidationInProgress",
    "cancel": "click: cancel, event: { mousedown: preventBlurOnCancel }, clickBubble: false",
}

_MAP = r"""(binds) => {
  // Every read goes through the prototypes: a form control named "querySelectorAll", "getAttribute", "closest", "parentElement",
  // "hidden" or the like must not change what is seen.
  const all = (node, selector) => [...(node === document ? Document.prototype.querySelectorAll : Element.prototype.querySelectorAll)
    .call(node, selector)];
  const attr = (e, n) => Element.prototype.getAttribute.call(e, n);
  const has = (e, n) => Element.prototype.hasAttribute.call(e, n);
  const is = (e, s) => Element.prototype.matches.call(e, s);
  const up = (e, s) => Element.prototype.closest.call(e, s);
  const kids = (e, s) => all(e, ':scope > ' + s);
  const getter = (proto, name) => Object.getOwnPropertyDescriptor(proto.prototype, name).get;
  const parentOf = getter(Node, 'parentElement'), contentOf = getter(Node, 'textContent'), tagOf = getter(Element, 'tagName');
  const typeOf = getter(Node, 'nodeType');
  const holds = (a, b) => Node.prototype.contains.call(a, b);
  const box = e => Element.prototype.getBoundingClientRect.call(e);
  // the same rules as tools/form_scope.CONCEALED_CONTROL_JS, read natively
  const concealed = element => {
    for (let a = element; a; a = parentOf.call(a) || Node.prototype.getRootNode.call(a).host) {
      if (typeOf.call(a) !== 1) continue;
      const style = getComputedStyle(a), area = box(a);
      if (has(a, 'hidden') || attr(a, 'aria-hidden') === 'true' || style.display === 'none' ||
          style.visibility === 'hidden' || style.visibility === 'collapse') return true;
      if (a !== element && ((['hidden', 'clip'].includes(style.overflowX) && area.width <= 1) ||
          (['hidden', 'clip'].includes(style.overflowY) && area.height <= 1))) return true;
    }
    return false;
  };
  const flat = t => (t || '').replace(/\s+/g, ' ').trim();
  const text = e => e ? flat(contentOf.call(e)).slice(0, 300) : '';
  const classes = e => ' ' + (attr(e, 'class') || '') + ' ';
  const marked = (e, c) => classes(e).includes(' ' + c + ' ');
  const shown = e => { const r = box(e), s = getComputedStyle(e);
    return r.width > 0 && r.height > 0 && s.opacity !== '0' && !concealed(e); };
  const native = (proto, name, e) => { try { return Object.getOwnPropertyDescriptor(proto.prototype, name).get.call(e); } catch (x) { return null; } };

  const specs = {'RESUME-UPLOAD-BUTTON': 'model:resumeUploadButtonViewModel',
                 'COVER-LETTER-UPLOAD-BUTTON': 'model:coverLetterUploadButtonViewModel'};
  if (!all(document, 'resume-upload-button,cover-letter-upload-button')
        .some(h => specs[tagOf.call(h)] === (attr(h, 'params') || '').replace(/\s+/g, ''))) return null;

  const action = (found, kind, form) => {
    if (found.length !== 1) return {count: found.length};
    const e = found[0], button = tagOf.call(e) === 'BUTTON';
    const bind = flat(attr(e, 'data-bind'));
    const matches = (kind === 'edit' || kind === 'delete') ? (bind === binds[kind] || bind.startsWith(binds[kind] + ',')) : bind === binds[kind];
    const overrides = ['form', 'formaction', 'formmethod', 'formtarget'].filter(n => has(e, n));
    const owner = button ? native(HTMLButtonElement, 'form', e) : null;
    const owned = !!form && owner === form;
    const disabled = (button && native(HTMLButtonElement, 'disabled', e)) || attr(e, 'aria-disabled') === 'true';
    const visible = shown(e);
    const type = button ? native(HTMLButtonElement, 'type', e) : null;
    const supported = type === 'button' || (type === 'submit' && attr(e, 'type') === null);
    return {count: 1, tag: tagOf.call(e).toLowerCase(), type,
            type_attribute: attr(e, 'type'), bind_matches: matches, overrides, owned_by_application_form: owned, disabled: !!disabled,
            shown: visible, supported_type: supported,
            actionable_now: button && supported && matches && !overrides.length && owned && !disabled && visible};
  };

  const fieldsOf = (builder) => {
    const fields = [], claimed = new Set(), problems = [];
    for (const row of all(builder, 'div.input-row')) {
      if (concealed(row)) continue;
      const labels = all(row, 'form-element-label label, label.apply-flow-input-checkbox__label, span.input-row__label');
      const marked_required = all(row, 'form-element-label label.input-row__label--required, label.apply-flow-input-checkbox__label--required')
        .length > 0 || all(row, 'form-element-label .input-row__label--required-star').some(s => marked(parentOf.call(s), 'input-row__label--required'));
      const holder = all(row, '.input-row__control-container[data-qa]')[0];
      const group = all(row, 'ul[role=radiogroup]');
      const controls = all(row, 'input:not([type=hidden]),textarea,select');
      const base = {key: holder ? attr(holder, 'data-qa') : null, label: text(labels[0])};
      if (marked(row, 'datepicker-row')) {
        // one month and one year picker of one name under one row label; the row label alone carries "required"
        controls.forEach(c => claimed.add(c));
        const name = controls.length ? attr(controls[0], 'name') : null;
        const parts = controls.map(c => {
          const id = attr(c, 'id') || '', found = /^(month|year)-(.+)-(\d+)$/.exec(id);
          const caption = found ? Document.prototype.getElementById.call(document, 'inputFieldLabel-' + id) : null;
          return {ok: !!found && found[2] === name && attr(c, 'name') === name && is(c, 'input.cx-select-input[role=combobox]') &&
                    !!caption && holds(row, caption) && text(caption).toLowerCase() === found[1],
                  part: found ? found[1] : '', suffix: found ? found[3] : '', id,
                  disabled: !!native(HTMLInputElement, 'disabled', c), value: native(HTMLInputElement, 'value', c) || ''};
        });
        if (group.length || parts.length !== 2 || !name || !parts.every(x => x.ok) || parts.map(x => x.part).join() !== 'month,year' ||
            parts[0].suffix !== parts[1].suffix || !base.label || flat(attr(row, 'aria-label')) !== base.label) {
          problems.push('a date row is not the authored month and year pair'); continue;
        }
        fields.push({key: name, kind: 'month_year', id: name + '-' + parts[0].suffix, label: base.label, required: marked_required,
                     disabled: parts.every(x => x.disabled), value: '',
                     parts: parts.map(({part, id, disabled, value}) => ({part, id, disabled, value}))});
        continue;
      }
      if (group.length === 1 && !controls.length) {
        const radios = all(group[0], 'button[role=radio]');
        const options = radios.map(b => ({caption: text(b), selected: attr(b, 'aria-checked') === 'true'}));
        all(group[0], 'button').forEach(b => claimed.add(b));
        const chosen = options.filter(o => o.selected);
        if (radios.length < 2 || all(group[0], 'button').length !== radios.length ||
            all(group[0], '[role=radio]').length !== radios.length ||
            radios.some(b => !['true', 'false'].includes(attr(b, 'aria-checked'))) ||
            options.some(o => !o.caption) || new Set(options.map(o => o.caption)).size !== options.length || chosen.length > 1)
          problems.push('the editor radio group has an ambiguous option catalogue or selection');
        fields.push({...base, kind: 'radio', id: attr(group[0], 'id') || '', label: base.label || flat(attr(group[0], 'aria-label')),
                     required: attr(group[0], 'aria-required') === 'true' || marked_required,
                     disabled: false, options, value: chosen.length === 1 ? chosen[0].caption : ''});
        continue;
      }
      if (controls.length !== 1 || group.length) {
        controls.forEach(c => claimed.add(c));
        if (controls.length || group.length) problems.push('an editor row does not hold exactly one control');
        else if (base.label || marked_required) problems.push('a labelled editor row exposes no recognised control');
        continue;
      }
      const c = controls[0];
      claimed.add(c);
      const type = (attr(c, 'type') || '').toLowerCase();
      const kind = tagOf.call(c) === 'TEXTAREA' ? 'textarea' : type === 'checkbox' ? 'checkbox' :
        is(c, 'input.cx-select-input[role=combobox]') ? 'select' : is(c, 'input.input-row__control') ? 'text' : '';
      if (!kind) { problems.push('an editor control of an unrecognised kind'); continue; }
      const entry = {...base, kind, id: attr(c, 'id') || '', key: base.key || attr(c, 'name') ||
                       ((/^af-checkbox-(.+?)-\d+$/.exec(attr(c, 'id') || '') || [])[1] || null),
                     required: attr(c, 'aria-required') === 'true' || has(c, 'required') || marked_required,
                     disabled: !!native(tagOf.call(c) === 'TEXTAREA' ? HTMLTextAreaElement : HTMLInputElement, 'disabled', c)};
      if (kind === 'checkbox') {
        const named = (attr(c, 'aria-labelledby') || '').split(/\s+/).map(i => i && Document.prototype.getElementById.call(document, i)).filter(Boolean);
        entry.label = named.map(text).join(' ') || entry.label;
        entry.checked = !!native(HTMLInputElement, 'checked', c);
        entry.value = entry.checked ? 'checked' : '';
      } else entry.value = native(tagOf.call(c) === 'TEXTAREA' ? HTMLTextAreaElement : HTMLInputElement, 'value', c) || '';
      if (!entry.key) problems.push('an editor field has no authored key');
      fields.push(entry);
    }
    const custom = '[contenteditable=""],[contenteditable=true],[role=textbox],[role=combobox],[role=checkbox],[role=switch],' +
                   '[role=radio],[role=listbox],[role=spinbutton],[role=slider]';
    const stray = all(builder, 'input:not([type=hidden]),textarea,select,' + custom).filter(c => !claimed.has(c) && !concealed(c));
    if (stray.length) problems.push('editor controls outside any recognised row: ' + stray.length);
    const keys = fields.map(f => f.key).filter(Boolean);
    if (new Set(keys).size !== keys.length) problems.push('two editor fields share one authored key');
    return {fields, problems};
  };

  const blocks = [], general = [];
  for (const block of all(document, 'apply-flow-block > div.apply-flow-block')) {
    const variant = marked(block, 'apply-flow-block--tile-profile-items') ? 'tiles' : marked(block, 'apply-flow-block--skill') ? 'skills' : '';
    if (!variant || concealed(block)) continue;
    const problems = [];
    const titles = all(block, 'apply-flow-block-title span[data-bind="text: title"]');
    const entity = titles.length === 1 ? text(titles[0]) : '';
    if (!entity) problems.push('the block has no single authored title');
    const regions = all(block, 'div.apply-flow-block__form-list[role=region]');
    const holders = all(block, 'div.apply-flow-block__form-list div.standard-apply-flow-profile-item');
    const heading = all(block, 'apply-flow-block-title .apply-flow-block__title')[0];
    const entry = {block_id: attr(up(block, 'apply-flow-block'), 'id') || '', entity, variant,
                   required: !!heading && marked(heading, 'apply-flow-block__title--required'),
                   region_label: regions.length === 1 ? flat(attr(regions[0], 'aria-label')) : '',
                   records: [], list_disabled: false, editor: null, problems};
    blocks.push(entry);
    if (regions.length !== 1 || holders.length !== 1) { problems.push('the block does not hold one record region'); continue; }
    const holder = holders[0], form = up(holder, 'form.apply-flow__content-form');
    if (!form) problems.push('the records are not inside the application form');
    const lists = kids(holder, 'div.profile-item-list');
    const licences = !entry.required && entity === 'Licenses and Certificates';
    const education = entry.required && entity === 'Education' && entry.region_label === 'Education Required';
    const experience = entry.required && entity === 'Experience' && entry.region_label === 'Experience Required';
    const skill = entry.required && entity === 'Skills' && entry.region_label === 'Skills Required' && variant === 'skills';
    const history = education || experience || skill;
    const addCaption = skill ? 'Add Skill' : 'Add ' + entity;
    if (!lists.length && form && (licences || history)) {
      // Captured empty shapes (optional Licenses, required Education): no list/editor/record, only the owned Add
      // button and empty native wrappers. This grants no action and states nothing about the candidate.
      const adds = all(holder, 'button.apply-flow-profile-item-tile__new-tile');
      const add = adds.length === 1 ? adds[0] : null;
      const bind = "enable: canAddProfileItem, attr: { id: addButtonId, 'data-qa': qaAttributeAdd, " +
        "'data-profile-item-invalid': $component.isNidBlock || $component.isCitizenshipBlock ? !$component.isValid() : " +
        "!isRequiredValidation() || customJsValidation?.showMessage?.()}, click: addProfileItem";
      const nodes = all(holder, '*');
      const unsupported = [holder, ...nodes].some(n => native(Element, 'shadowRoot', n) || window.__jobagentRoot?.(n) ||
        !['DIV', 'SPAN', 'BUTTON'].includes(tagOf.call(n)) ||
        (tagOf.call(n) === 'BUTTON' && n !== add) || has(n, 'contenteditable') ||
        (attr(n, 'role') && !(add && holds(add, n))));
      const walker = Document.prototype.createTreeWalker.call(document, holder, NodeFilter.SHOW_TEXT);
      let outsideText = false;
      while (walker.nextNode()) if (flat(walker.currentNode.nodeValue) && (!add || !holds(add, walker.currentNode))) outsideText = true;
      // the captured Education wrappers exactly: holder > div.profile-add-item (not disabled) > button > span, shown and
      // enabled, with no other button in the block and no text anywhere else in the record region
      let exact = true;
      if (history) {
        const wraps = kids(holder, '*'), wrap = wraps[0];
        const inside = wraps.length === 1 && is(wrap, 'div.profile-add-item') && !marked(wrap, 'profile-add-item--disabled') &&
          kids(wrap, '*').length === 1 && kids(wrap, '*')[0] === add && !!add && kids(add, '*').length === 1 &&
          is(kids(add, '*')[0], 'span.button__label');
        const reading = Document.prototype.createTreeWalker.call(document, regions[0], NodeFilter.SHOW_TEXT);
        let stray = false;
        while (reading.nextNode()) if (flat(reading.currentNode.nodeValue) && (!add || !holds(add, reading.currentNode))) stray = true;
        exact = inside && !stray && all(block, 'button,[role=button],a[href],[contenteditable]').filter(n => !(
                  tagOf.call(n) === 'A' && !attr(n, 'role') && holds(all(block, 'p.apply-flow-block__instructions')[0] || add, n)))
                  .every(n => n === add) &&
                shown(add) && !native(HTMLButtonElement, 'disabled', add) && attr(add, 'aria-disabled') !== 'true';
      }
      if (add && exact && !unsupported && !outsideText && !all(block, 'article,form-builder,input,textarea,select,iframe').length &&
          flat(attr(add, 'data-bind')) === bind && text(add) === (licences ? 'Add License' : addCaption) &&
          native(HTMLButtonElement, 'type', add) === 'button' && native(HTMLButtonElement, 'form', add) === form &&
          !['form', 'formaction', 'formmethod', 'formtarget'].some(n => has(add, n))) {
        entry.empty_declared = true;
        // description only: where the portal's own Add is; it is not an action this map offers or permits
        if (history) entry.add = {caption: text(add), type: 'button', id: attr(add, 'id') || '', owned_by_application_form: true,
                                    shown: true, disabled: false};
        continue;
      }
    }
    if (lists.length !== 1) { problems.push('the block does not hold one record list'); continue; }
    entry.list_disabled = marked(lists[0], 'profile-item-list--disabled');
    const tiles = kids(lists[0], 'article.apply-flow-profile-item-tile');
    if (all(block, 'article.apply-flow-profile-item-tile').length !== tiles.length) problems.push('record tiles outside the record list');
    for (const tile of tiles) {
      if (concealed(tile)) continue;
      const summary = all(tile, '.apply-flow-profile-item-tile__summary')[0];
      const record = {tile_id: attr(tile, 'id') || '', title: text(all(tile, '.apply-flow-profile-item-tile__summary-title')[0] ||
                        all(tile, 'span[data-bind="text: form[$parent.inlineFormInfo.itemKey]"]')[0]),
                      subtitle: text(all(tile, '.apply-flow-profile-item-tile__summary-subtitle')[0]),
                      invalid: marked(tile, 'apply-flow-profile-item-tile--invalid') ||
                        (!!summary && attr(summary, 'data-profile-item-invalid') === 'true'),
                      read_only: marked(tile, 'apply-flow-profile-item-tile--readonly'),
                      active: marked(tile, 'apply-flow-profile-item-tile--active'),
                      edit: action(all(tile, '.apply-flow-profile-item-tile__edit-item-icon'), 'edit', form),
                      delete: action(all(tile, '.apply-flow-profile-item-tile__delete-icon'), 'delete', form)};
      if (!record.tile_id) problems.push('a record tile has no identifier');
      if (record.edit.count !== 1 || record.delete.count !== 1) problems.push('a record does not hold exactly one Edit and one Delete');
      for (const a of [record.edit, record.delete])
        if (a.count === 1 && (!a.bind_matches || !a.supported_type || a.overrides.length || !a.owned_by_application_form))
          problems.push('a record action is not the authored one');
      entry.records.push(record);
    }
    const ids = entry.records.map(r => r.tile_id);
    if (new Set(ids).size !== ids.length) problems.push('two records share one identifier');

    const builders = all(holder, 'form-builder').filter(b => all(b, 'input:not([type=hidden]),textarea,select,ul[role=radiogroup]')
                       .some(c => !concealed(c)));
    // identity only: which authored card of this one list is marked active, even when the portal hides the whole list while editing
    const active = tiles.filter(t => marked(t, 'apply-flow-profile-item-tile--active'));
    const activeId = active.length === 1 ? attr(active[0], 'id') || '' : '';
    const unique = !!activeId && tiles.filter(t => attr(t, 'id') === activeId).length === 1;
    const apart = active.length === 1 && concealed(active[0]) && !concealed(lists[0]);
    const loose = all(block, 'input:not([type=hidden]),textarea,select').filter(c => !concealed(c) && !builders.some(b => holds(b, c)));
    if (loose.length) problems.push('controls are shown outside a record editor: ' + loose.length);
    if (!builders.length) {
      if (active.length) problems.push('a record is marked active but no editor is shown');
      if (tiles.length && concealed(lists[0])) problems.push('saved cards are concealed without an owned editor');
      // Description only, for the captured closed nonempty Education shape. Existing rows remain unverified.
      const wraps = kids(holder, 'div.profile-add-item');
      const add = wraps.length === 1 ? kids(wraps[0], 'button.apply-flow-profile-item-tile__new-tile')[0] : null;
      const bind = "enable: canAddProfileItem, attr: { id: addButtonId, 'data-qa': qaAttributeAdd, " +
        "'data-profile-item-invalid': $component.isNidBlock || $component.isCitizenshipBlock ? !$component.isValid() : " +
        "!isRequiredValidation() || customJsValidation?.showMessage?.()}, click: addProfileItem";
      if (history && tiles.length && !problems.length && !entry.list_disabled &&
          kids(holder, '*').length === 2 && wraps.length === 1 && kids(wraps[0], '*').length === 1 &&
          !marked(wraps[0], 'profile-add-item--disabled') && add &&
          kids(add, '*').length === 1 && is(kids(add, '*')[0], 'span.button__label') &&
          all(block, 'button.apply-flow-profile-item-tile__new-tile').length === 1 &&
          flat(attr(add, 'data-bind')) === bind && text(add) === addCaption &&
          native(HTMLButtonElement, 'type', add) === 'button' && native(HTMLButtonElement, 'form', add) === form &&
          !['form', 'formaction', 'formmethod', 'formtarget'].some(n => has(add, n)) &&
          shown(add) && !native(HTMLButtonElement, 'disabled', add) && attr(add, 'aria-disabled') !== 'true')
        entry.add = {caption: text(add), type: 'button', id: attr(add, 'id') || '', owned_by_application_form: true,
                     shown: true, disabled: false};
      continue;
    }
    const authored = kids(holder, 'div.profile-item-content > div.profile-item-content--form > form-builder')
      .filter(b => flat(attr(b, 'params')) === 'form: activeForm');
    if (builders.length !== 1 || authored.length !== 1 || authored[0] !== builders[0]) {
      problems.push('the shown editor is not the one authored active form'); continue;
    }
    const footers = kids(holder, 'div.profile-item-footer').filter(f => !concealed(f));
    const bar = footers.length === 1 ? footers[0] : null;
    if (!bar) problems.push('the editor does not have exactly one footer of its own');
    const read = fieldsOf(builders[0]);
    problems.push(...read.problems);
    const save = action(bar ? all(bar, 'div.app-dialog__buttons-bar > button.save-btn') : [], 'save', form);
    const cancel = action(bar ? all(bar, 'div.app-dialog__buttons-bar > button.cancel-btn') : [], 'cancel', form);
    for (const a of [save, cancel])
      if (a.count !== 1 || !a.bind_matches || !a.supported_type || a.overrides.length || !a.owned_by_application_form)
        problems.push('the editor does not have its own authored Save and Cancel');
    if (active.length !== 1) problems.push('the open editor does not belong to exactly one active record: ' + active.length);
    else if (!unique) problems.push('the active record has no identifier of its own');
    else if (apart) problems.push('the active record is hidden although its list is shown');
    // "pinned": one active record, the one authored editor, both own actions, and nothing unexplained in the block
    entry.editor = {active_tile_id: unique && !apart ? activeId : null, pinned: false, fields: read.fields, save, cancel};
    entry.editor.pinned = !problems.length;
  }
  const seen = blocks.map(b => b.entity).filter(Boolean);
  if (new Set(seen).size !== seen.length) {
    general.push('two shown blocks carry the same title');
    for (const b of blocks) if (seen.filter(n => n === b.entity).length > 1) {
      b.problems.push('another shown block has the same title'); if (b.editor) b.editor.pinned = false;
    }
  }
  if (blocks.filter(b => b.editor).length > 1) {
    general.push('more than one record editor is shown');
    for (const b of blocks) if (b.editor) b.editor.pinned = false;
  }
  const registry = window.__jobagentFieldNodes;          // the reader's own document marker, if it has read this document
  return {document_epoch: registry ? registry.epoch : null, blocks: blocks.map(b => ({...b, problems: [...new Set(b.problems)]})),
          problems: general};
}"""


def map_records(view) -> dict:
    """Map every frame of ``view`` that is an application route of one posting and declares Oracle's upload components."""
    frames = []
    for key, frame in view.frames.items():
        url = getattr(frame, "url", "")
        if not application_handoff.same_application(url, url):
            continue
        parts = urlsplit(url)
        route = f"{parts.scheme}://{parts.netloc}{parts.path}"
        try:
            found = frame.evaluate(_MAP, BINDS)
        except Exception as exc:
            frames.append({"frame": key, "route": route, "document_epoch": None, "blocks": [],
                           "problems": [f"the records could not be read ({type(exc).__name__})"]})
            continue
        if found is not None:
            frames.append({"frame": key, "route": route, **found})
    return {"frames": frames}
