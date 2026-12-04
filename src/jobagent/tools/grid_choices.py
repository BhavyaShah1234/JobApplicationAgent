"""Selectable cells of one declared ARIA combobox popup, never page data grids."""
OPTIONS_JS = r'''e => {
  if(!e.matches('[role=combobox][aria-haspopup=grid]'))return null;
  const ids=(e.getAttribute('aria-controls') || e.getAttribute('aria-owns') || '').trim().split(/\s+/).filter(Boolean);
  if(ids.length!==1)return [];
  const root=e.getRootNode(), hits=[...root.querySelectorAll('[id="'+CSS.escape(ids[0])+'"]')];
  if(hits.length!==1)return [];
  const grid=hits[0];
  const shown=n=>!!n.getClientRects().length && getComputedStyle(n).visibility!=='hidden' && getComputedStyle(n).display!=='none' &&
    !n.closest('[hidden],[inert],[aria-hidden=true]');
  if(!grid.matches('[role=grid]') || !shown(grid) || grid.getAttribute('aria-busy')==='true')return [];
  return [...grid.querySelectorAll('[role=gridcell]')].filter(c=>
    c.closest('[role=grid]')===grid && c.closest('[role=row]') && shown(c) &&
    ['true','false'].includes(c.getAttribute('aria-selected')) && !c.closest('[aria-disabled=true]') &&
    !c.querySelector('input,select,textarea,button,a,[contenteditable=true],[role=grid],[role=button],[role=combobox]'));
}'''
