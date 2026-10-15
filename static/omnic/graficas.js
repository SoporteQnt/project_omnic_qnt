/* Omnic: letra y grises de la marca en todas las gráficas Chart.js.
   Se carga justo después de chart.umd.min.js. */
(function () {
  if (!window.Chart) return;
  var css = getComputedStyle(document.documentElement);
  var v = function (n, d) { return (css.getPropertyValue(n) || '').trim() || d; };
  Chart.defaults.font.family = v('--font-sans', 'Manrope, sans-serif');
  Chart.defaults.font.size = 12;
  Chart.defaults.color = v('--text-2', '#4D5762');
  Chart.defaults.borderColor = v('--border', '#DFE4EA');
  Chart.defaults.plugins.tooltip.backgroundColor = v('--n-900', '#14181D');
  Chart.defaults.plugins.tooltip.cornerRadius = 8;
})();
