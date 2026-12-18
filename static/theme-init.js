/* Apply the saved theme before first paint (external file so the CSP can forbid inline scripts). */
(function () {
  try {
    var t = localStorage.getItem("vpi-theme");
    if (t === "light" || t === "dark") {
      document.documentElement.dataset.theme = t;
    }
  } catch (e) {}
})();
