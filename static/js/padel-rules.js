// Reglas de un set de pádel, las mismas que match/scoring.py. Las usan result-form.js y performance-training.js.
(function () {
  const VALID = ['6-0', '6-1', '6-2', '6-3', '6-4', '7-5', '7-6'];
  globalThis.ZyraPadel = {
    validSet: (a, b) => VALID.includes(`${Math.max(a, b)}-${Math.min(a, b)}`),
    // Super tie-break a 10 puntos con 2 de diferencia: solo vale en el tercer set.
    validTieBreak(a, b) {
      const high = Math.max(a, b);
      const gap = Math.abs(a - b);
      return high === 10 ? gap >= 2 : high > 10 && gap === 2;
    },
  };
})();
