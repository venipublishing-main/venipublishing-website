(() => {
  const signIn = document.getElementById('settings-sign-in');
  const stack = document.querySelector('.account-settings-stack[data-auth-view="signed-in"]');
  if (!signIn || !stack) return;

  // Keep the return path local and carry only known Settings sections through sign-in.
  const sections = new Set(['#connected-platforms', '#connected-applications', '#performance-connection']);
  const section = () => sections.has(location.hash) ? location.hash : '';
  function updateLink() {
    const url = new URL(signIn.href);
    url.searchParams.set('next', '/account/settings/' + section());
    signIn.href = url.href;
  }
  updateLink();
  window.addEventListener('hashchange', updateLink);

  // Wait for the product templates and the signed-in view. Native fragment
  // navigation may already have run while the account was still hidden.
  document.addEventListener('DOMContentLoaded', () => {
    const observer = new MutationObserver(reveal);
    function reveal() {
      if (stack.hidden) return;
      observer.disconnect();
      const target = section();
      if (target) stack.querySelector(target)?.scrollIntoView({ block: 'start', behavior: 'instant' });
    }
    if (stack.hidden) observer.observe(stack, { attributes: true, attributeFilter: ['hidden'] });
    else reveal();
  }, { once: true });
})();
