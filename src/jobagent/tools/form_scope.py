"""Identify application control ownership and concealed auxiliary inputs."""

# Ordinary controls can have a normal rectangle inside a one-pixel clipped
# ancestor. Off-screen controls in a scrolling form are still real questions.
CONCEALED_CONTROL_JS = r'''element => {
  for(let a=element;a;a=a.parentElement || a.getRootNode?.().host){
    if(a.nodeType!==1)continue;
    const style=getComputedStyle(a),box=a.getBoundingClientRect();
    if(a.hidden || a.getAttribute('aria-hidden')==='true' || style.display==='none' ||
       style.visibility==='hidden' || style.visibility==='collapse')return true;
    if(a!==element && ((['hidden','clip'].includes(style.overflowX) && box.width<=1) ||
       (['hidden','clip'].includes(style.overflowY) && box.height<=1)))return true;
  }
  return false;
}'''

FORM_OWNER_JS = r'''element => {
  const prototypes={INPUT:HTMLInputElement.prototype,SELECT:HTMLSelectElement.prototype,
    TEXTAREA:HTMLTextAreaElement.prototype,BUTTON:HTMLButtonElement.prototype,
    FIELDSET:HTMLFieldSetElement.prototype,OUTPUT:HTMLOutputElement.prototype,OBJECT:HTMLObjectElement.prototype};
  const nativeElements=Object.getOwnPropertyDescriptor(HTMLFormElement.prototype,'elements').get;
  const genuine=form=>{try{nativeElements.call(form);return form}catch{return null}};
  const prototype=prototypes[element.tagName];
  if(prototype){
    try{const form=genuine(Object.getOwnPropertyDescriptor(prototype,'form').get.call(element));if(form)return form}catch{}
  }
  let form=genuine(Element.prototype.closest.call(element,'form'));
  for(let host=element.getRootNode?.().host;!form&&host;host=host.getRootNode?.().host)
    form=genuine(Element.prototype.closest.call(host,'form'));
  return form;
}'''

UTILITY_CONTROL_JS = r'''(() => {
  const cache = new WeakMap();
  const formOwner=(__FORM_OWNER__);
  // A site-wide locale picker in the page footer (Samsara: SELECT "Select region" in FOOTER#site-footer, options such as
  // "English (CA)", "Deutsch (DE,AT,CH)") navigates the site; it is not an applicant answer. Judged ONLY by structure and
  // option evidence: a plain select with no form owner and no required state, inside a contentinfo landmark (FOOTER or
  // role=contentinfo), whose every real option is a language, optionally qualified by region codes. Never by employer
  // class/id and never by caption alone. A form-owned control, a required one, a multi-select, a select whose own
  // question is about the applicant (preferred language, proficiency...) and any select with a non-language option stay
  // application controls.
  const languageOption = /^[\p{L}\p{M}][\p{L}\p{M} .'’-]*(?:\s*\(\s*[A-Za-z]{2,3}(?:\s*[,\/]\s*[A-Za-z]{2,3})*\s*\))?$|^[a-z]{2,3}(?:[-_][A-Za-z]{2,4})?$/u;
  const nativeLanguages = new Set(['english','deutsch','español','français','italiano','português','nederlands','日本語','한국어','中文','简体中文','繁體中文','german','french','spanish','italian','portuguese','dutch','japanese','korean','chinese']);
  // Unknown language names/codes remain fields; country/city names plus region codes are not language evidence.
  const localeLanguageCodes = new Set(['en','de','es','fr','it','pt','nl','ja','ko','zh']);
  const recognizedLanguageOption = text => {
    const code = text.match(/^([a-z]{2,3})[-_](?:[A-Z]{2}|[0-9]{3})$/);
    if (code) return localeLanguageCodes.has(code[1]);
    const name = text.replace(/\s*\([^)]*\)\s*$/, '').trim().normalize('NFC').toLowerCase();
    return nativeLanguages.has(name);
  };
  const footerLocale = element => {
    if (element.tagName !== 'SELECT' || element.multiple || element.required || element.getAttribute('aria-required') === 'true') return false;
    if (formOwner(element)) return false;
    if (!Element.prototype.closest.call(element, 'footer,[role=contentinfo]')) return false;
    const ids = (element.getAttribute('aria-labelledby') || '').split(/\s+/).filter(Boolean)
      .map(id => element.getRootNode().getElementById?.(id)?.textContent || '');
    const own = [element.getAttribute('aria-label'), ...[...(element.labels || [])].map(l => l.textContent), ...ids].join(' ');
    if (/preferred|proficien|speak|native|fluent|correspondence|communication|fluency|spoken|written/i.test(own)) return false;
    const options = [...element.options].map(o => (o.textContent || '').replace(/\s+/g, ' ').trim()).filter(Boolean);
    if (new Set(options).size < 3) return false;
    // The two or more region/locale-qualified options carry the structural evidence; a bare list needs known language names.
    const evidence = options.filter(t => /\(\s*[A-Za-z]{2,3}(?:\s*[,\/]\s*[A-Za-z]{2,3})*\s*\)$/.test(t) || /^[a-z]{2,3}[-_][A-Za-z]{2,4}$/.test(t));
    const named = options.filter(t => nativeLanguages.has(t.toLowerCase()));
    return options.every(t => languageOption.test(t) && recognizedLanguageOption(t)) && (evidence.length >= 2 || named.length >= 3);
  };
  return element => {
    if (element.matches?.('input[type=password],input[type=file]')) return false;
    if (footerLocale(element)) return true;
    const form = formOwner(element);
    // Posting pages can expose their own URL in a read-only copy/share box.
    // This is not a candidate answer, and must not prevent the real Apply
    // button from opening the form. Do not exempt editable or form-owned URLs.
    if (!form && element.matches?.('input[readonly],textarea[readonly]') && !element.required) {
      const caption = [...(element.labels || [])].map(l => l.innerText).join(' ').trim();
      if (/^(?:link to (?:this|the) job|(?:share|copy) (?:this )?(?:job )?link)\s*[:*]?$/i.test(caption)) {
        try { if (new URL(element.value).href === location.href) return true; } catch {}
      }
    }
    // SuccessFactors also renders a standalone saved-search alert widget.
    const scope = form || element.closest('.savesearch');
    if (!scope) return false;
    if (cache.has(scope)) return cache.get(scope);
    // A control named "elements" shadows form.elements in generated iForms.
    // The native getter also preserves controls associated via form="id".
    const controls = form ? Object.getOwnPropertyDescriptor(HTMLFormElement.prototype,'elements').get.call(form) :
      scope.querySelectorAll('input,select,textarea');
    const nodes = [...new Set([...controls, ...scope.querySelectorAll('button,a[role=button],a[href],input[type=submit]')])];
    const names = nodes.filter(e => e.matches('button,a[role=button],a[href],input[type=submit]'))
      .map(e => (e.innerText || e.value || e.getAttribute('aria-label') || '').trim());
    const application = names.some(t => /\b(?:apply|submit (?:your |my )?application|create (?:an? |your )?(?:account|profile))\b/i.test(t)) ||
      !!scope.querySelector('input[type=password],input[type=file]');
    const search = scope.getAttribute('role') === 'search' || !!scope.closest('[role=search]');
    const fields = nodes.filter(e => e.matches('input,select,textarea') &&
      !['hidden','submit','button','reset','image'].includes(e.type));
    const alert = names.some(t => /^(?:create (?:a |an? )?(?:job )?alert|email jobs to me)$/i.test(t)) && fields.length > 0 &&
      fields.every(e => ['number','email','checkbox','select-one','select-multiple'].includes(e.type) ||
        e.type === 'text' && /e-?mail/i.test([e.name,e.id,e.placeholder,e.getAttribute('aria-label')].join(' ')));
    const utility = !application && (search || alert);
    cache.set(scope, utility);
    return utility;
  };
})()'''.replace('__FORM_OWNER__',FORM_OWNER_JS)
