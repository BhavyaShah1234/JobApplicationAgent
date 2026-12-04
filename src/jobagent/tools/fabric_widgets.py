"""Read the owned captions and values of observed BambooHR Fabric components."""
import json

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

UPLOAD_OWNER_JS = r'''e => {
  if(!e.matches('input[type=file]'))return null;
  const host=e.closest('[data-fabric-component=FileUpload]'),box=host?.parentElement;
  if(!host||!box)return null;
  const controls=[...box.querySelectorAll('input:not([type=hidden]),select,textarea,[role=combobox]')];
  const uploads=[...box.querySelectorAll('[data-fabric-component=FileUpload]')];
  if(controls.length!==1||controls[0]!==e||uploads.length!==1||uploads[0]!==host)return null;
  const captions=[...box.children].filter(n=>n.matches('p[data-fabric-component=BodyText]')&&
    n.getClientRects().length&&n.innerText.trim());
  return captions.length===1?host:null;
}'''


# Upload instructions are not a question. The first alternative mirrors forms.GENERIC_UPLOAD_CAPTION (kept here because forms imports this
# module; a parity test holds them together); the others are the helper lines Fabric layouts put beside an upload. Each must start the caption,
# so a real question that merely mentions a format or size ("Resume (PDF only)", "Writing sample (max 5MB)") is untouched.
UPLOAD_HELPER_PATTERN = (
    r"^\s*(?:attach|upload|browse|file|accepted file types?:.*|(?:choose|select|browse|drop|upload|attach)(?: an?| your| the)? files?"
    r"(?: or (?:drag and )?drop (?:it |them )?here)?)\s*[*:]?\s*$"
    r"|^\s*(?:accepted|allowed|supported|permitted)\b.*\b(?:files?|types?|formats?|extensions?)\b"
    r"|^\s*(?:max(?:imum)?\.?\s+(?:file\s+)?size|file\s+(?:size|types?|formats?))\b"
    r"|^\s*(?:drag|drop)\b.*\b(?:drop|here|files?)\b"
    r"|^\s*(?:\.?(?:pdf|docx?|rtf|txt|odt)\b\s*(?:,|/|or\b|and\b)?\s*)+(?:files?\b\s*)?(?:only|accepted|allowed)?\s*"
    r"(?:(?:up to|max\.?)\s*\d+\s*[kmg]b)?\s*[.*:]?\s*$"
    r"|^\s*up to\s+\d+\s*[kmg]b\b")


UPLOAD_LABEL_JS = r'''e => {
  const explicit=(e.getAttribute('aria-label')||'').trim();
  if(explicit&&!/^(?:file-input|file|choose file|upload)$/i.test(explicit))return '';
  const clean=t=>(t||'').replace(/\s+/g,' ').trim();
  const helper=new RegExp(__HELPER__,'i');
  const host=(__OWNER__)(e);
  if(!host)return '';
  // A question the input itself declares wins over a nearby caption. aria-labelledby and label[for]: decline, the ordinary reader takes them.
  // A wrapping label's own text: return it here, because the ordinary reader would put the meaningless aria-label ("file-input") first.
  const root=e.getRootNode();
  const declared=(e.getAttribute('aria-labelledby')||'').split(/\s+/).filter(Boolean)
    .map(id=>clean(((root.getElementById&&root.getElementById(id))||document.getElementById(id)||{}).innerText));
  // A wrapping label's own question may be nested (<label><span>Cover Letter</span><input></label>). Its text is read from the subtree,
  // leaving out controls, any block that holds an upload button (the widget's own chrome), hidden nodes, instructions and file status lines.
  const status=/^no files? (?:selected|chosen|uploaded)\.?$/i;
  const ownText=label=>{
    const out=[];
    const walk=node=>{for(const child of node.childNodes){
      if(child.nodeType===3){const t=clean(child.textContent);if(t&&!helper.test(t)&&!status.test(t))out.push(t);}
      else if(child.nodeType===1){
        if(child.matches('input,select,textarea,button,[role=button]')||child.querySelector('button,[role=button]')||!child.getClientRects().length)continue;
        walk(child);
      }
    }};
    walk(label);return clean(out.join(' '));
  };
  const wrapping=[],around=e.closest('label');
  for(const l of e.labels||[]) {
    if(l.contains(e))wrapping.push(ownText(l));
    else declared.push(clean(l.innerText));
  }
  // HTML gives a label to its FIRST labelable descendant, so an upload button inside it takes the label from the input: the enclosing
  // label's own caption is still the input's local question, and a sibling caption must not override it with another document role.
  if(around&&![...(e.labels||[])].includes(around))wrapping.push(ownText(around));
  if(declared.some(t=>t&&!helper.test(t)))return '';
  const own=wrapping.find(t=>t&&!helper.test(t));
  if(own)return own;
  const text=clean([...host.parentElement.children].find(n=>n.matches('p[data-fabric-component=BodyText]')&&
    n.getClientRects().length&&n.innerText.trim()).innerText);
  return helper.test(text)?'':text;
}'''.replace('__OWNER__', UPLOAD_OWNER_JS).replace('__HELPER__', json.dumps(UPLOAD_HELPER_PATTERN))
