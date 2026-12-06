/* Home entry points: route into the two business workflows.
 *
 * The home page never calls an API by itself. Each button simply activates an existing
 * workspace tab, so every downstream handler keeps its original binding.
 */
(function () {
  'use strict';
  const q = s => document.querySelector(s);

  function goto(tab) {
    const button = q(`.nav-item[data-tab="${tab}"]`);
    if (button) {
      button.click();
      return true;
    }
    return false;
  }

  document.addEventListener('DOMContentLoaded', () => {
    document.querySelectorAll('#tab-home [data-goto]').forEach(button => {
      button.addEventListener('click', () => {
        const tab = button.dataset.goto;
        if (button.dataset.sample) {
          // The sample is a labelled secondary path; it must not look like live data.
          window.alphaSampleRequested = true;
        }
        goto(tab);
      });
    });
    // Keyboard and deep-link friendliness: #home reaches the entry page.
    if (window.location.hash === '#home') goto('home');
  });
})();
