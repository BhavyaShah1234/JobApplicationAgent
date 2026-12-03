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
  return element => {
    if (element.matches?.('input[type=password],input[type=file]')) return false;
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
