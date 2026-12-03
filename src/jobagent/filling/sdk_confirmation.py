"""Read and guard the captured SPL empty-history deletion confirmation.

The dialog lives outside the history section, and its host can use display:
contents. Native button capabilities determine clickability. A Yes is allowed
only with the still-connected Delete handle of the same verified-empty row.
"""
from jobagent.tools import forms
from jobagent.tools.shadow import field_element


READ_JS = r'''(dialog, entity) => {
  const title=entity==='experience'?'Experience':'Education';
  const root=e=>window.__jobagentRoot?.(e)||e.shadowRoot;
  const clean=s=>(s||'').replace(/\s+/g,' ').trim();
  if(!dialog?.isConnected||dialog.localName!=='spl-dialog'||!dialog.hasAttribute('open')||
     dialog.getAttribute('title')!==title||clean(dialog.getAttribute('bodycontent')))return null;
  const children=[...dialog.children],prompt=children[0],footer=children[1];
  if(children.length!==2||prompt?.localName!=='p'||prompt.children.length||
     clean(prompt.textContent)!=='Would you like to delete this entry?'||
     footer?.localName!=='div'||footer.getAttribute('slot')!=='footer')return null;
  const hosts=[...footer.children];
  if(hosts.length!==2||hosts.some((h,i)=>h.localName!=='spl-button'||h.children.length||
     clean(h.textContent)!==['No','Yes'][i]||h.getAttribute('type')!==['secondary','primary'][i]))return null;
  if([...dialog.childNodes,...footer.childNodes].some(n=>n.nodeType===3&&clean(n.textContent)))return null;
  const roles=[...(root(dialog)?.querySelectorAll('[role=dialog]')||[])];
  if(roles.length!==1||roles[0].getAttribute('aria-modal')!=='true'||
     roles[0].getAttribute('aria-label')!==title)return null;
  const buttons=hosts.map(h=>[...(root(h)?.querySelectorAll('button')||[])]);
  if(buttons.some(b=>b.length!==1||b[0].type!=='button'||b[0].form))return null;
  const enabled=(h,b)=>!h.hasAttribute('disabled')&&h.getAttribute('aria-disabled')!=='true'&&
    !b.disabled&&b.getAttribute('aria-disabled')!=='true';
  const registry=window.__jobagentFieldNodes;
  if(!registry)return null;
  if(!registry.ids.has(dialog))registry.ids.set(dialog,++registry.next);
  return {entity,id:registry.epoch+':'+registry.ids.get(dialog),
    cancel_enabled:enabled(hosts[0],buttons[0][0]),confirm_enabled:enabled(hosts[1],buttons[1][0])};
}'''

CHECK_JS = r'''(button,[entity,id,choice,emptyId,deletedFrom])=>{
  if(!button?.isConnected||button.tagName!=='BUTTON'||button.type!=='button'||button.form||
     button.disabled||button.getAttribute('aria-disabled')==='true')return false;
  const host=button.getRootNode().host,footer=host?.parentElement,dialog=footer?.parentElement;
  const meta=('''+READ_JS+r''')(dialog,entity);
  const index=choice==='No'?0:choice==='Yes'?1:-1;
  if(!meta||meta.id!==id||index<0||footer.children[index]!==host||
     !(index===0?meta.cancel_enabled:meta.confirm_enabled))return false;
  if(choice==='No')return true;
  const sourceHost=deletedFrom?.getRootNode()?.host;
  const entry=sourceHost?.closest('oc-'+entity+'-entry'),registry=window.__jobagentFieldNodes;
  return !!emptyId&&!!entry&&deletedFrom.isConnected&&deletedFrom.tagName==='BUTTON'&&
    deletedFrom.type==='button'&&!deletedFrom.form&&sourceHost.localName==='spl-button'&&
    sourceHost.getAttribute('data-test')===entity+'-entry-delete'&&
    entry.closest('oc-'+entity)?.getAttribute('data-jf-sdk-owner')==='sdk:'+entity&&
    !!registry&&registry.epoch+':'+registry.ids.get(entry)===emptyId&&
    ('''+forms.SDK_EMPTY_ENTRY_JS+r''')(entry,entity,'oc-'+entity+'-entry');
}'''

GUARD_ON_JS = r'''(button,args)=>{
  const check=('''+CHECK_JS+r''');
  const guard={button,blocked:false};
  guard.fn=event=>{if(guard.blocked||!check(button,args)){
    guard.blocked=true;event.preventDefault();event.stopImmediatePropagation();
  }};
  for(const name of ['pointerdown','mousedown','pointerup','mouseup','click'])button.addEventListener(name,guard.fn,true);
  window.__jobagentSdkConfirmationGuard=guard;
}'''
GUARD_OFF_JS = r'''()=>{
  const guard=window.__jobagentSdkConfirmationGuard;if(!guard)return null;
  for(const name of ['pointerdown','mousedown','pointerup','mouseup','click'])guard.button.removeEventListener(name,guard.fn,true);
  window.__jobagentSdkConfirmationGuard=null;return guard.blocked;
}'''


def read(view, frame):
    """Read the sole open SPL dialog, returning None when no dialog is present.

    Args:
        view: Current form capture with its frame objects.
        frame: Index of the history section's frame.

    Returns:
        Its identity and native capabilities, or an unknown-entity marker.

    Raises:
        forms.FillError: Several dialogs or an unknown deletion layout is open.
    """
    loc=field_element(view.frames[frame],'spl-dialog[open]')
    count=loc.count()
    if not count:return None
    if count!=1:raise forms.FillError('More than one SPL dialog is open')
    host=loc.element_handle(timeout=2000)
    entity={'Experience':'experience','Education':'education'}.get(host.get_attribute('title'))
    if entity is None:return {'entity':None}
    meta=host.evaluate(READ_JS,entity)
    if meta is None:raise forms.FillError('The SPL deletion confirmation has an unrecognized layout')
    return meta


def target(view, info, meta, choice, empty_id='', deleted_from=None):
    """Return a pinned No/Yes button, rechecking the dialog and any empty-row ownership.

    Args:
        view: Current frame collection.
        info: Owned SDK section metadata.
        meta: Dialog identity returned by read.
        choice: Exact No or Yes caption.
        empty_id: Original empty entry identity, required for Yes.
        deleted_from: Original Delete native handle, required for Yes.

    Returns:
        Native button handle and arguments for the event-time guard.

    Raises:
        forms.FillError: The dialog, button or original empty entry changed.
    """
    if choice not in ('No','Yes'):raise forms.FillError('Unknown deletion confirmation action')
    loc=field_element(view.frames[info['frame']],'spl-dialog[open]')
    if loc.count()!=1:raise forms.FillError('The deletion confirmation is no longer unique')
    dialog=loc.element_handle(timeout=2000)
    handle=dialog.evaluate_handle(r'''(dialog,index)=>{
      const host=dialog.children[1]?.children[index];
      return (window.__jobagentRoot?.(host)||host?.shadowRoot)?.querySelector('button')||null;
    }''',0 if choice=='No' else 1).as_element()
    args=[info['entity'],meta['id'],choice,empty_id,deleted_from]
    if handle is None or not handle.evaluate(CHECK_JS,args):
        raise forms.FillError('The deletion confirmation or empty row changed; nothing was clicked')
    return handle,args
