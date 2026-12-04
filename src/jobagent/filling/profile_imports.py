"""Keep optional profile parsing separate from a required document attachment."""
import hashlib
import re
from pathlib import Path

_IMPORT = re.compile(r'^\s*import\s+(?:your\s+)?profile\s+from\s+(?:your\s+)?(?:resume|cv)\b',re.I)
_SEPARATE_RESUME = r'''e => {
  if(!e.matches('input[type=file]') || e.required || e.getAttribute('aria-required')==='true' || e.disabled)return null;
  const caption=x=>(x.getAttribute('aria-label') || x.labels?.[0]?.textContent || '').replace(/\s+/g,' ').trim();
  const candidates=[...e.ownerDocument.querySelectorAll('input[type=file]')].filter(x=>x!==e && !x.disabled &&
    (x.required || x.getAttribute('aria-required')==='true') &&
    /^(?:upload\s+)?(?:resume|cv|cv\s*\/\s*resume)\s*[*:]?$/i.test(caption(x)));
  if(candidates.length!==1)return null;
  const slot=candidates[0];
  if(!slot.id || e.ownerDocument.querySelectorAll('[id="'+CSS.escape(slot.id)+'"]').length!==1)return null;
  return {role:'resume',label:caption(slot),native_id:slot.id,
          source:'distinct required native file control in the same parser document'};
}'''


# The component fallback applies only to the same optional importer, and only when no native resume input competes with it.
_NO_NATIVE_RESUME = r'''e => {
  if(!e.matches('input[type=file]') || e.required || e.getAttribute('aria-required')==='true' || e.disabled)return false;
  return ![...e.ownerDocument.querySelectorAll('input[type=file]')].some(x=>x!==e &&
    /^(?:upload\s+)?(?:resume|cv|cv\s*\/\s*resume)\s*[*:]?$/i.test((x.getAttribute('aria-label')||x.labels?.[0]?.textContent||'').replace(/\s+/g,' ').trim()));
}'''


def deferred_resume(view,field):
    """Read a distinct required CV slot before declining the optional parser.

    This never dispatches a file or infers upload success. Hidden wizard-step
    inputs can establish a future obligation, which final review must enforce.
    """
    if field.kind!='file' or field.required or not field.frame_identity or not _IMPORT.search(field.label):
        return None
    from jobagent.tools import forms
    from jobagent.filling import slot_attachment
    try:
        control=forms.locate(view,field)
        found=control.evaluate(_SEPARATE_RESUME)
        if not found and control.evaluate(_NO_NATIVE_RESUME):
            # A saved resume leaves no file input at all: its declared, filled component is the separate slot.
            if saved:=slot_attachment.filled_resume(view.frames[field.frame]):
                found={**saved,'component':'resume-upload-button','source':'declared filled resume component in the same parser document'}
        return {**found,'frame_identity':field.frame_identity} if found else None
    except Exception:
        return None  # Unknown structure retains the ordinary upload path.


def missing_deferred(filler,records,files):
    """Require byte-verified actual attachments when their parser was declined."""
    missing=[]
    for role in getattr(filler,'deferred_document_roles',{}):
        path=Path(files[role]) if role in files else None
        try:
            digest=hashlib.sha256(path.read_bytes()).hexdigest() if path and path.is_file() else None
        except OSError:
            digest=None
        attached=digest is not None and any(r.get('kind')=='file' and r.get('answer')==role and
            (r.get('verified') is True or ('verified' not in r and r.get('outcome')=='verified')) and
            r.get('held_file_sha256')==digest and r.get('upload_verification')
            for r in records)
        if not attached:
            missing.append(f'provided {role} is not attached after skipping the optional profile importer')
    return missing


def deferred_field(item,requirements):
    """A deferred obligation explains only its exact hidden native file slot."""
    return item.get('source')=='DOM' and item.get('type')=='file' and any(
        item.get('native_id') and item['native_id']==r.get('native_id') and
        item.get('frame_identity')==r.get('frame_identity') and item.get('label')==r.get('label')
        for r in requirements.values())
