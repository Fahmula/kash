// Loaded with each Settings page. Keep panel listeners on this copy of the page.
(function () {
  const root = document.querySelector(".ks-settings");
  if (!root || root.dataset.ready) return;
  root.dataset.ready = "true";
  const menu = root.querySelector(".ks-menu");
  const links = [...menu.querySelectorAll("[data-settings-link]")];
  const panels = [...root.querySelectorAll(".kash-settings-section")];
  const desktop = matchMedia("(min-width: 1024px)");
  const html = document.documentElement;
  const display = root.querySelector("#display");
  const sync = root.querySelector("#sync");
  const status = root.closest("main").querySelector(":scope > [role=status]");
  if (status) setTimeout(() => status.remove(), 2700);

  // Make the whole row a native picker. The visible copy can wrap at large text sizes.
  for (const select of root.querySelectorAll(".ks-row select")) {
    const value = document.createElement("span");
    value.className = "ks-value";
    value.setAttribute("aria-hidden", "true");
    select.before(value);
    select.dataset.expanded = "";
    const update = () => { value.textContent = select.selectedOptions[0].textContent; };
    select.addEventListener("change", update);
    select.form.addEventListener("reset", () => queueMicrotask(update));
    update();
  }

  function previewTheme(theme) {
    const dark = theme === "system" ? matchMedia("(prefers-color-scheme: dark)").matches : theme === "dark";
    html.dataset.themeSetting = theme;
    html.dataset.theme = dark ? "dark" : "light";
    document.getElementById("theme-toggle").checked = dark;
  }

  function preview() {
    const fields = display.elements;
    const size = display.querySelector("[name=font_scale]:checked");
    const sample = display.querySelector(".ks-preview");
    const currency = fields.currency.selectedOptions[0].dataset;
    const format = fields.locale.selectedOptions[0].dataset;
    const digits = currency.decimals === "0"
      ? "1" + format.group + "235"
      : "1" + format.group + "234" + format.decimal + "56";
    const parts = [currency.symbol, digits];
    if (format.after === "1") parts.reverse();
    sample.querySelector("[data-amount]").textContent = "-" + parts.join(format.space === "1" ? " " : "");
    sample.querySelector("small").textContent = format.date;
    sample.style.fontSize = 14 * size.value / 100 + "px";
    display.querySelector("[data-size-name]").textContent = size.dataset.label + " · " + size.value + "%";
    previewTheme(fields.theme.value);
  }
  display.addEventListener("change", preview);

  // The sidebar switch saves immediately. Keep the saved choice and the form in sync.
  document.getElementById("theme-toggle").addEventListener("change", () => {
    const theme = html.dataset.themeSetting;
    display.querySelectorAll("[name=theme]").forEach(radio => {
      radio.defaultChecked = radio.checked = radio.value === theme;
    });
    const savedCurrency = display.querySelector("[name=currency] option[selected]").value;
    menu.querySelector('[data-settings-link="display"] .ks-value').textContent =
      (theme === "light" ? "Light" : "Dark") + " · " + savedCurrency;
  });

  const cronPreview = sync.querySelector("#sync-cron-preview");
  const initialCronPreview = cronPreview.cloneNode(true);
  function schedule() {
    const fields = sync.elements;
    const frequency = fields.interval.value;
    const custom = frequency === "cron";
    sync.querySelector("#sync-schedule").inert = !fields.enabled.checked;
    sync.querySelector("#sync-cron").classList.toggle("hidden", !custom);
    sync.querySelector("[data-frequency]").textContent = custom ? "" :
      (24 / Number(frequency)) + " of 24 daily SimpleFIN requests per connection, starting at midnight.";
    const next = sync.querySelector("[data-next-sync]");
    if (next) next.hidden = !fields.enabled.checked || !fields.interval.selectedOptions[0].defaultSelected ||
      !fields.timezone.selectedOptions[0].defaultSelected || fields.cron.value !== fields.cron.defaultValue;
  }
  sync.addEventListener("change", schedule);
  schedule();

  function select(id) {
    const active = id || "account";
    root.dataset.section = id;
    for (const panel of panels) panel.classList.toggle("hidden", panel.id !== active);
    for (const link of links) {
      if (link.dataset.settingsLink === active) link.setAttribute("aria-current", "page");
      else link.removeAttribute("aria-current");
    }
  }

  // Old bookmarks and links from the People and Connected apps forms.
  const hash = location.hash.slice(1);
  if (!root.dataset.section && links.some(link => link.dataset.settingsLink === hash)) {
    select(hash);
    window.kashReplaceUrl("/settings?section=" + hash);
  }
  if (root.dataset.section === "display") preview();

  root.addEventListener("click", event => {
    const link = event.target.closest("[data-settings-link]");
    if (!link || event.defaultPrevented || event.button || event.metaKey || event.ctrlKey ||
        event.shiftKey || event.altKey) return;
    // Never retain a one-time credential or a rejected schedule between sections.
    if (root.querySelector("#new-link, #new-app-token, [data-cron-draft]")) return;
    event.preventDefault();
    const id = link.dataset.settingsLink;
    const previous = root.dataset.section;
    if (id === previous || root.querySelector("form[data-busy]")) return;
    const leaving = root.querySelector(".kash-settings-section:not(.hidden)");
    leaving.querySelectorAll('input[type="password"]').forEach(input => { input.value = ""; });
    if (previous === "display") {
      display.reset();
      previewTheme(display.elements.theme.value);
    }
    if (previous === "sync") {
      sync.reset();
      cronPreview.replaceChildren(...initialCronPreview.cloneNode(true).childNodes);
      schedule();
    }
    root.closest("main").querySelectorAll(":scope > [role=status], :scope > [role=alert]").forEach(el => el.remove());
    if (!id && history.state?.settingsMenu) {
      history.back();
      return;
    }
    if (!previous && !desktop.matches) {
      window.kashPushUrl(link.href, { settingsMenu: true });
    } else {
      window.kashReplaceUrl(link.href);
    }
    select(id);
    if (id === "display") preview();
    const target = id ? document.getElementById(id) : menu;
    window.scrollTo(0, 0);
    const focus = id ? target.querySelector("h2") : links.find(a => a.dataset.settingsLink === previous);
    focus?.focus({ preventScroll: true });
    target.classList.add("ks-enter");
  });
})();
