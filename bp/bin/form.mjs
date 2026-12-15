// What `bp form` prints: every visible field and whether it is filled. `formText` runs in the page as its own source text, so it may
// use nothing from this file.
export function formText(doc) {
  // react-select keeps its input empty and shows the chosen value beside it, in an element whose class ends in `__single-value` (with a
  // classNamePrefix) or `-singleValue` (without one); the parent of that element holds the whole value, every chip of a multi-select included.
  const picked = (e) => e.parentElement?.closest('[class*="__control"],[class*="-control"]')
    ?.querySelector('[class*="__single-value"],[class*="-singleValue"],[class*="__multi-value"],[class*="-multiValue"]')?.parentElement.innerText.trim() || '';
  const tick = (e) => e.type === 'checkbox' || e.type === 'radio';
  const f = [...doc.querySelectorAll('input,textarea,select')].filter((e) => e.type !== 'hidden' && e.getBoundingClientRect().height > 0)
    .map((e) => ({ e, size: tick(e) ? 0 : (e.value || picked(e)).length }));
  const filled = f.filter(({ e, size }) => (tick(e) ? e.checked : size > 0));
  return `fields ${f.length} filled ${filled.length}\n` + f.map(({ e, size }) => `${e.type || e.tagName} ${JSON.stringify((e.labels?.[0]?.innerText || e.placeholder || e.name || e.id || '').slice(0, 50))} => ${tick(e) ? e.checked : size ? `[filled ${size}]` : '[empty]'}`).join('\n');
}
