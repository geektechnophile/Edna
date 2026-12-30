// Opt-in XP-rig model flag, shared by AvatarRig (model selection) and the UI
// (expression/pose chips): ?xp URL param, or VITE_XP_MODEL=1 baked at build time.
// Kept dependency-free so UI modules can read it without importing three.js.
export const XP_MODEL: boolean = (() => {
  try { if (new URLSearchParams(location.search).has('xp')) return true; } catch { /* non-browser (tests) */ }
  return import.meta.env?.VITE_XP_MODEL === '1';
})();
