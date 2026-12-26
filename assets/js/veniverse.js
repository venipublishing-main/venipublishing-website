(() => {
  const explorer = document.querySelector('.ve');
  if (!explorer) return;
  const choice = explorer.querySelector('#ve-choice');
  const identities = new Map(Array.from(choice.options, option => [option.value, option]));
  const families = explorer.querySelector('#ve-family');
  const link = explorer.querySelector('#ve-link');
  const motion = explorer.querySelector('.ve-motion');
  const preference = window.matchMedia('(prefers-reduced-motion: reduce)');
  let paused = false;

  // Re-request a failed local emblem once, including parser-loaded images
  // that failed before this deferred script registered its error listener.
  function retryEmblem(image) {
    if (!(image instanceof HTMLImageElement)) return;
    const url = new URL(image.src);
    if (url.origin !== location.origin || !url.pathname.startsWith('/assets/brand/') || url.search) return;
    url.searchParams.set('retry', '1');
    image.src = url.href;
  }
  explorer.addEventListener('error', event => retryEmblem(event.target), true);
  for (const image of explorer.querySelectorAll('img')) {
    if (image.complete && !image.naturalWidth) retryEmblem(image);
  }

  function updateMotion() {
    explorer.toggleAttribute('data-paused', paused || preference.matches);
    motion.hidden = preference.matches;
    motion.textContent = paused ? 'Resume motion' : 'Pause motion';
  }

  function select(id) {
    const option = identities.get(id);
    if (!option) return;
    choice.value = id;
    const data = option.dataset;
    const parent = identities.get(data.parent);
    const lineage = [];
    for (let node = option; node; node = identities.get(node.dataset.parent)) lineage.unshift(node.text);
    explorer.querySelector('#ve-icon').src = data.image;
    explorer.querySelector('#ve-name').textContent = option.text;
    explorer.querySelector('#ve-description').textContent = data.role + ' \u00b7 ' + data.state;
    explorer.querySelector('#ve-lineage').textContent = lineage.join(' \u203a ');
    const root = id === 'publishing';
    link.setAttribute('href', root ? '/platforms/' : data.href);
    link.querySelector('#ve-action').textContent = root ? 'Explore all 20 identities' : 'Explore ' + option.text;
    for (const row of families.children) {
      row.hidden = !root && ![id, parent?.value].includes(row.dataset.family);
    }
    for (const anchor of explorer.querySelectorAll('[data-identity]')) {
      anchor.toggleAttribute('data-selected', anchor.dataset.identity === id);
    }
  }

  choice.hidden = false;
  choice.labels[0].hidden = false;
  explorer.querySelector('.ve-detail').hidden = false;
  // Browsers may restore the selector after history navigation.
  window.addEventListener('pageshow', () => select(choice.value));
  choice.addEventListener('change', () => select(choice.value));
  motion.addEventListener('click', () => { paused = !paused; updateMotion(); });
  preference.addEventListener('change', updateMotion);
  updateMotion();
  select(choice.value);
  explorer.setAttribute('data-is-ready', '');
})();
