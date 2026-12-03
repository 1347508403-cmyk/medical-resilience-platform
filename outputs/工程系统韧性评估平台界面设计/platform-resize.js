/* Resize the shared grid without rebuilding a case, map or task input. */
(() => {
  'use strict';
  const app = document.getElementById('app');
  const sidebar = document.querySelector('.platform-sidebar');
  const assistant = document.getElementById('aiDock');
  const handles = {sidebar:document.getElementById('sidebar-resizer'), assistant:document.getElementById('assistant-resizer')};
  if (!app || !sidebar || !assistant || !handles.sidebar || !handles.assistant) return;

  const STORAGE = 'platform-pane-sizes-v1';
  const preferences = {};
  const clamp = (value, min, max) => Math.min(max, Math.max(min, value));
  let drag = null;
  try {
    const stored = JSON.parse(localStorage.getItem(STORAGE) || '{}');
    for (const axis of ['sidebar','assistant']) {
      if (typeof stored?.[axis] === 'number' && Number.isFinite(stored[axis]) && stored[axis] > 0) {
        preferences[axis] = Math.min(stored[axis], axis === 'sidebar' ? 400 : 8192);
      }
    }
  } catch (_) { /* Resizing remains available when browser storage is blocked. */ }

  function bounds(axis) {
    const rect = app.getBoundingClientRect();
    if (axis === 'sidebar') {
      const min = Math.min(Math.max(0,rect.width - 7), rect.width <= 760 ? 72 : 144);
      const content = rect.width <= 760 ? 260 : 420;
      return {min, max:Math.max(min, Math.min(400, rect.width - content - 7))};
    }
    const header = document.querySelector('.topbar').getBoundingClientRect().height;
    const context = document.querySelector('.contextbar').getBoundingClientRect().height;
    const available = Math.max(0, rect.height - header - context - 7);
    const max = Math.min(8192, available - Math.min(180, available / 2));
    return {min:Math.min(rect.width <= 760 ? 200 : 180, max), max};
  }
  function actual(axis) {
    const rect = (axis === 'sidebar' ? sidebar : assistant).getBoundingClientRect();
    return axis === 'sidebar' ? rect.width : rect.height;
  }
  function persist() {
    try {localStorage.setItem(STORAGE, JSON.stringify(preferences));} catch (_) {}
  }
  function apply() {
    for (const axis of ['sidebar','assistant']) {
      const property = axis === 'sidebar' ? '--sidebar-width' : '--assistant-height';
      if (axis === 'assistant') app.classList.toggle('assistant-height-set', preferences.assistant !== undefined);
      if (preferences[axis] === undefined) app.style.removeProperty(property);
      else {
        // Library view hides the task pane; retain its size until a case is open.
        if (axis === 'assistant' && getComputedStyle(assistant).display === 'none') continue;
        const {min,max} = bounds(axis);
        app.style.setProperty(property, clamp(preferences[axis],min,max) + 'px');
      }
      const {min,max} = bounds(axis), size = Math.round(actual(axis));
      handles[axis].setAttribute('aria-valuemin', Math.round(Math.min(min,size)));
      handles[axis].setAttribute('aria-valuemax', Math.round(Math.max(max,size)));
      handles[axis].setAttribute('aria-valuenow', size);
      handles[axis].setAttribute('aria-valuetext', (axis === 'sidebar' ? '工作空间栏宽度 ' : '任务助手高度 ') + size + ' 像素');
    }
  }
  function setSize(axis, value) {
    const {min,max} = bounds(axis);
    preferences[axis] = Math.round(clamp(value,min,max));
    apply();
  }
  function stop(save) {
    if (!drag) return;
    const current = drag;
    drag = null;
    if (!save) {
      if (current.previous === undefined) delete preferences[current.axis];
      else preferences[current.axis] = current.previous;
      apply();
    } else persist();
    delete app.dataset.resizeAxis;
    const handle = handles[current.axis];
    if (handle.hasPointerCapture?.(current.id)) handle.releasePointerCapture(current.id);
  }
  function reset(axis) {
    stop(false);
    delete preferences[axis];
    apply();persist();
  }
  for (const [axis,handle] of Object.entries(handles)) {
    handle.addEventListener('pointerdown', event => {
      if (event.button !== 0 || event.isPrimary === false || drag) return;
      event.preventDefault();handle.focus();
      drag = {axis,id:event.pointerId,start:axis === 'sidebar' ? event.clientX : event.clientY,
        size:actual(axis),previous:preferences[axis]};
      app.dataset.resizeAxis = axis;
      handle.setPointerCapture(event.pointerId);
    });
    handle.addEventListener('pointermove', event => {
      if (!drag || drag.id !== event.pointerId || drag.axis !== axis) return;
      const delta = axis === 'sidebar' ? event.clientX - drag.start : drag.start - event.clientY;
      setSize(axis, drag.size + delta);
    });
    handle.addEventListener('pointerup', event => {if (drag?.id === event.pointerId) stop(true);});
    handle.addEventListener('pointercancel', event => {if (drag?.id === event.pointerId) stop(false);});
    handle.addEventListener('lostpointercapture', event => {if (drag?.id === event.pointerId) stop(true);});
    handle.addEventListener('dblclick', () => reset(axis));
    handle.addEventListener('keydown', event => {
      if (event.key === 'Escape' && drag) {event.preventDefault();stop(false);return;}
      if (event.key === 'Enter') {event.preventDefault();reset(axis);return;}
      const {min,max} = bounds(axis), step = event.shiftKey ? 50 : 10;
      let value;
      if (event.key === 'Home') value = min;
      else if (event.key === 'End') value = max;
      else if (event.key === (axis === 'sidebar' ? 'ArrowRight' : 'ArrowUp')) value = actual(axis) + step;
      else if (event.key === (axis === 'sidebar' ? 'ArrowLeft' : 'ArrowDown')) value = actual(axis) - step;
      else return;
      event.preventDefault();setSize(axis,value);persist();
    });
  }
  window.addEventListener('resize', apply);
  window.addEventListener('blur', () => stop(false));
  if (window.ResizeObserver) {
    const observer = new ResizeObserver(apply);
    for (const element of [app,sidebar,assistant]) observer.observe(element);
  }
  apply();
})();
