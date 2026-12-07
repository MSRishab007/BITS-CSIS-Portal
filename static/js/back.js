/* Back button (templates/partials/back.html), on every app page and the
 * stand-alone label sheet.
 *
 * Where it goes: the page you came from inside the portal (skipping forms you
 * have already submitted and error pages), or the page's parent when you
 * arrived directly. The portal keeps its own short history per browser tab
 * for this (sessionStorage), with each page's title so the button can say
 * where it goes: "Back to Asset register".
 *
 * How it feels:
 *   hover    the BITS dots fold into an arrow, "to <page>" slides out, and the
 *            arrow is drawn gently towards the pointer (magnetic)
 *   press    a slingshot: the arrow pulls back and its shaft stretches
 *   release  it launches left with tri-colour trails, the ring rewinds, the
 *            page slides off to the right and the previous one comes in from
 *            the left; the loading bar runs backwards
 *   arrival  the link you had opened on that page (a table row, a card)
 *            glows briefly and is scrolled into view: "you were here"
 */
(function () {
  "use strict";
  const reduceMotion = window.matchMedia("(prefers-reduced-motion: reduce)").matches;
  const root = document.documentElement;
  const STACK = "portal-back-stack";
  const FROM = "portal-back-from";
  const here = () => location.pathname + location.search;
  const store = {
    get(k, d) { try { return JSON.parse(sessionStorage.getItem(k)) ?? d; } catch (e) { return d; } },
    set(k, v) { try { sessionStorage.setItem(k, JSON.stringify(v)); } catch (e) { /* storage off */ } },
    del(k) { try { sessionStorage.removeItem(k); } catch (e) { /* storage off */ } },
  };
  const readStack = () => store.get(STACK, []);
  const writeStack = (st) => store.set(STACK, st.slice(-40));
  const pageTitle = () => (document.title || "").split(" · ")[0].trim();

  // Where Back would go from here: index into the stack, or -1 (use the parent link).
  function targetIndex(st) {
    const u = here();
    let i = st.length - 1;
    while (i >= 0 && (st[i].u === u || st[i].skip)) i--;
    return i;
  }

  function recordPage() {
    if (location.pathname.endsWith("/accounts/login/")) { writeStack([]); return; }   // new sign-in, fresh history
    const st = readStack(), u = here();
    const skip = !!document.querySelector("[data-back-skip]") || u.includes("/accounts/");
    const t = pageTitle();
    if (st.length && st[st.length - 1].u === u) Object.assign(st[st.length - 1], { skip, t });
    else if (st.length > 1 && st[st.length - 2].u === u) st.pop();      // the browser's own Back
    else st.push({ u, skip, t });
    writeStack(st);
  }

  // Fill in "to <page>" on every Back button.
  function label() {
    const st = readStack(), i = targetIndex(st);
    document.querySelectorAll("[data-back]").forEach((btn) => {
      const name = (i >= 0 ? st[i].t : "") || btn.dataset.toLabel || "";
      const slot = btn.querySelector("[data-bk-dest]");
      if (slot) slot.textContent = name;
      btn.classList.toggle("has-dest", !!name);
      btn.setAttribute("aria-label", name ? `Back to ${name}` : "Back");
      btn.title = name ? `Back to ${name}` : "Back";
    });
  }

  // "You were here": highlight the link to the page we just came back from.
  function arrived() {
    const from = store.get(FROM, null);
    if (!from) return;
    store.del(FROM);
    setTimeout(() => root.classList.remove("nav-back"), 700);
    const path = from.split("?")[0];
    const scope = document.getElementById("content") || document.body;
    const links = [...scope.querySelectorAll("a[href]")].filter((a) => {
      if (a.matches("[data-back]")) return false;
      try { const url = new URL(a.href, location.href); return url.pathname + url.search === from || url.pathname === path; }
      catch (e) { return false; }
    });
    const link = links[0];
    if (!link) return;
    const box = link.closest("tr, li, .attention-item, .qa, .card-link") || link;
    if (reduceMotion) return;
    const r = box.getBoundingClientRect();
    if (r.top < 60 || r.bottom > innerHeight - 40) box.scrollIntoView({ block: "center", behavior: "instant" });
    box.classList.remove("bk-came-from"); void box.offsetWidth;
    box.classList.add("bk-came-from");
    setTimeout(() => box.classList.remove("bk-came-from"), 2600);
  }

  function onPage() { recordPage(); label(); arrived(); }
  if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", onPage);
  else onPage();
  window.addEventListener("navigated", onPage);     // htmx page swaps (app.js)
  // Live search rewrites the address without a page swap: keep the history's
  // current entry in step, so Back returns to the same search.
  document.addEventListener("htmx:replacedInHistory", () => {
    const st = readStack();
    if (st.length && st[st.length - 1].u.split("?")[0] === location.pathname) { st[st.length - 1].u = here(); writeStack(st); }
  });

  // ---- go
  function go(btn) {
    if (btn.classList.contains("launch")) return;
    const st = readStack();
    const i = targetIndex(st);
    const dest = i >= 0 ? st[i].u : btn.getAttribute("href");
    writeStack(i >= 0 ? st.slice(0, i + 1) : st.filter((x) => x.u !== here()));
    store.set(FROM, here());
    btn.classList.remove("charge");
    btn.classList.add("launch");
    root.classList.add("nav-back");
    const leave = () => {
      const inApp = window.portalNavigate && document.querySelector(".app[hx-boost]");
      if (inApp) window.portalNavigate(dest);
      else window.location.href = dest;          // full page (e.g. the label sheet): the next page reads FROM
    };
    setTimeout(leave, reduceMotion ? 0 : 320);
  }
  document.addEventListener("click", (e) => {
    const btn = e.target.closest("[data-back]");
    if (!btn || e.metaKey || e.ctrlKey || e.shiftKey || e.button) return;
    e.preventDefault();
    go(btn);
  });

  // ---- slingshot (press) and magnetic pull (hover)
  document.addEventListener("pointerdown", (e) => {
    const btn = e.target.closest("[data-back]");
    if (btn && e.button === 0 && !reduceMotion) btn.classList.add("charge");
  });
  ["pointerup", "pointercancel"].forEach((t) => document.addEventListener(t, () => {
    // keep the charge until click fires the launch; drop it if the press was cancelled
    setTimeout(() => document.querySelectorAll("[data-back].charge:not(.launch)").forEach((b) => b.classList.remove("charge")), 60);
  }));
  document.addEventListener("pointermove", (e) => {
    if (reduceMotion || e.pointerType !== "mouse") return;
    const btn = e.target.closest?.("[data-back]");
    document.querySelectorAll("[data-back].magnet").forEach((b) => {
      if (b !== btn) { b.classList.remove("magnet", "charge"); b.style.removeProperty("--mx"); b.style.removeProperty("--my"); }
    });
    if (!btn) return;
    const icon = btn.querySelector(".bk-icon").getBoundingClientRect();
    const dx = (e.clientX - (icon.left + icon.width / 2)) / 18, dy = (e.clientY - (icon.top + icon.height / 2)) / 18;
    const clamp = (v) => Math.max(-3.5, Math.min(3.5, v));
    btn.classList.add("magnet");
    btn.style.setProperty("--mx", clamp(dx) + "px");
    btn.style.setProperty("--my", clamp(dy) + "px");
  }, { passive: true });
})();
