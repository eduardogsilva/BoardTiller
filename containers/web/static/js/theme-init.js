// Loaded synchronously in <head> so the theme is applied before the page is painted.
(function () {
    var root = document.documentElement;
    // Signed in, the choice of the account applies. Otherwise, the one saved in the browser.
    var choice = root.getAttribute('data-theme-choice-saved');
    if (!choice) {
        try {
            choice = localStorage.getItem('boardtiller-theme');
        } catch (error) {
            choice = null;
        }
    }
    var prefersDark = window.matchMedia('(prefers-color-scheme: dark)').matches;
    var theme = choice === 'light' || choice === 'dark' ? choice : (prefersDark ? 'dark' : 'light');
    root.setAttribute('data-bs-theme', theme);
})();
