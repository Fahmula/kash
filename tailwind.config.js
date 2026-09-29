/**
 * Tailwind CSS 3 config for Kash.
 *
 * The compiled file (src/kash/web/static/css/tailwind.min.css) is committed, so
 * running Kash needs no Node or build step. Rebuild it after changing classes
 * in templates:  ./scripts/build_css.sh   (add --watch while editing)
 *
 * DaisyUI components come from the separate vendored daisyui.min.css.
 */
module.exports = {
  content: [
    "./src/kash/web/templates/**/*.html",
    // Python that returns HTML snippets (e.g. HTMX responses)
    "./src/kash/web/**/*.py",
  ],
  // Dark mode follows the DaisyUI theme attribute set by the theme toggle.
  darkMode: ["selector", '[data-theme="dark"]'],
  theme: {
    extend: {
      boxShadow: {
        xs: "0 1px 2px 0 rgb(0 0 0 / 0.05)",
      },
    },
  },
  plugins: [],
};
