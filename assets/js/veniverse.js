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

  function showFamily(parent, children) {
    const row = document.createElement('div');
    row.className = 've-family-row';
    const name = document.createElement('strong');
    name.textContent = parent.text + ' family';
    row.append(name);
    for (const child of children) {
      const button = document.createElement('button');
      button.type = 'button';
      button.dataset.identity = child.value;
      const image = document.createElement('img');
      image.src = child.dataset.image;
      image.width = image.height = 24;
      image.alt = '';
      button.append(image, child.text);
      row.append(button);
    }
    families.append(row);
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
    link.hidden = !data.href;
    if (data.href) link.setAttribute('href', data.href);
    else link.removeAttribute('href');
    families.replaceChildren();
    for (const family of identities.values()) {
      if (family.value === 'publishing') continue;
      if (id !== 'publishing' && family !== option && family !== parent) continue;
      const children = Array.from(identities.values()).filter(child => child.dataset.parent === family.value);
      if (children.length) showFamily(family, children);
    }
    for (const button of explorer.querySelectorAll('[data-identity]')) {
      button.setAttribute('aria-pressed', String(button.dataset.identity === id));
    }
  }

  explorer.addEventListener('click', event => {
    const button = event.target.closest('[data-identity]');
    if (!button) return;
    const fromFamily = families.contains(button);
    select(button.dataset.identity);
    if (fromFamily) choice.focus();
  });
  choice.addEventListener('change', () => select(choice.value));
  motion.addEventListener('click', () => { paused = !paused; updateMotion(); });
  preference.addEventListener('change', updateMotion);
  updateMotion();
  select(choice.value);
  explorer.setAttribute('data-is-ready', '');
})();
