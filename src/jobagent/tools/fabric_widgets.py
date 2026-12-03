"""Read the owned captions and values of observed BambooHR Fabric components."""

SELECT_JS = r'''e => {
  if(!e.matches('button.fab-SelectToggle[aria-haspopup=listbox]'))return null;
  const host=e.closest('.fab-Select[data-fabric-component=Select]');
  if(!host)return null;
  const buttons=[...host.querySelectorAll('button.fab-SelectToggle[aria-haspopup=listbox]')];
  const natives=[...host.querySelectorAll('select')];
  if(buttons.length!==1||buttons[0]!==e||natives.length!==1)return null;
  const parts=[...e.querySelectorAll('.fab-SelectToggle__content,.fab-SelectToggle__placeholder')];
  if(parts.length!==1)return null;
  const clean=t=>(t||'').replace(/\s+/g,' ').trim();
  const display=clean(parts[0].innerText),aria=clean(e.getAttribute('aria-label'));
  const labels=[...(natives[0].labels||[])].filter(l=>!l.contains(e)&&l.getClientRects().length);
  let label=labels.length===1?clean(labels[0].innerText):'';
  // Fabric composes aria-label from the static question and current display.
  // Remove only that exact suffix inside this uniquely owned component.
  if(!label && display && aria.endsWith(' '+display))label=aria.slice(0,-display.length).trim();
  if(!label)return null;
  return {label,value:parts[0].classList.contains('fab-SelectToggle__placeholder')?'':display,
    required:natives[0].required||e.getAttribute('aria-required')==='true'};
}'''

UPLOAD_LABEL_JS = r'''e => {
  if(!e.matches('input[type=file]'))return '';
  const explicit=(e.getAttribute('aria-label')||'').trim();
  if(explicit&&!/^(?:file-input|file|choose file|upload)$/i.test(explicit))return '';
  const host=e.closest('[data-fabric-component=FileUpload]'),box=host?.parentElement;
  if(!host||!box)return '';
  const controls=[...box.querySelectorAll('input:not([type=hidden]),select,textarea,[role=combobox]')];
  const uploads=[...box.querySelectorAll('[data-fabric-component=FileUpload]')];
  if(controls.length!==1||controls[0]!==e||uploads.length!==1||uploads[0]!==host)return '';
  const captions=[...box.children].filter(n=>n.matches('p[data-fabric-component=BodyText]')&&
    n.getClientRects().length&&n.innerText.trim());
  return captions.length===1?captions[0].innerText.replace(/\s+/g,' ').trim():'';
}'''
