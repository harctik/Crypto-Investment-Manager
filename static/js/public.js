/* Landing and sign-in pages. */
(function () {
  "use strict";
  const { $, $$ } = QR;

  // The example portfolio's distance below its high.
  const dataNode = $("#waterline-data");
  const host = $("#waterline-chart");
  if (dataNode && host) {
    try {
      QR.chart.waterline(host, JSON.parse(dataNode.textContent));
    } catch (err) {
      host.textContent = "The example chart could not be drawn.";
    }
  }

  // Sign in / register panels.
  const forms = { "login-form": $("#login-form"), "register-form": $("#register-form") };
  if (!forms["login-form"]) return;

  function showPanel(id) {
    const incoming = forms[id];
    const outgoing = Object.values(forms).find((f) => f !== incoming && !f.hidden);
    QR.swap(outgoing, incoming, id === "register-form" ? 1 : -1).then(() => {
      const first = $("input", incoming);
      if (first) first.focus({ preventScroll: true });
    });
  }
  $$("[data-show]").forEach((b) => b.addEventListener("click", () => showPanel(b.dataset.show)));

  $$("[data-reveal]").forEach((b) => b.addEventListener("click", () => {
    const input = document.getElementById(b.dataset.reveal);
    const show = input.type === "password";
    input.type = show ? "text" : "password";
    b.textContent = show ? "Hide" : "Show";
    b.setAttribute("aria-pressed", String(show));
  }));

  function fail(form, message, field) {
    const box = $(".form-error", form);
    box.textContent = message;
    box.hidden = false;
    $$("input", form).forEach((i) => i.removeAttribute("aria-invalid"));
    if (field) { field.setAttribute("aria-invalid", "true"); field.focus(); }
  }

  async function submit(form, path, payload, button) {
    $(".form-error", form).hidden = true;
    button.setAttribute("aria-busy", "true");
    button.disabled = true;
    try {
      const result = await QR.api(path, { method: "POST", body: payload, redirectOn401: false });
      window.location.assign(result.redirect || "/dashboard");
    } catch (err) {
      fail(form, err.message);
      button.disabled = false;
      button.removeAttribute("aria-busy");
    }
  }

  forms["login-form"].addEventListener("submit", (e) => {
    e.preventDefault();
    const f = e.currentTarget;
    const user = f.elements.username, pass = f.elements.password;
    if (!user.value.trim()) return fail(f, "Enter your username.", user);
    if (!pass.value) return fail(f, "Enter your password.", pass);
    submit(f, "/login", { username: user.value.trim(), password: pass.value }, $("button[type=submit]", f));
  });

  forms["register-form"].addEventListener("submit", (e) => {
    e.preventDefault();
    const f = e.currentTarget;
    const user = f.elements.username, pass = f.elements.password, again = f.elements.password2;
    if (!/^[A-Za-z0-9_.-]{3,32}$/.test(user.value.trim())) return fail(f, "Use 3 to 32 letters, numbers, dots, dashes or underscores.", user);
    if (pass.value.length < +pass.getAttribute("minlength")) return fail(f, "Use a password of at least " + pass.getAttribute("minlength") + " characters.", pass);
    if (pass.value !== again.value) return fail(f, "The two passwords do not match.", again);
    submit(f, "/register", { username: user.value.trim(), password: pass.value }, $("button[type=submit]", f));
  });
})();
