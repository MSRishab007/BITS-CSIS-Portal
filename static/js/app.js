/* Site-wide interactions. Loaded on every page (before Alpine).
 *
 *   - Tri-colour progress bar when leaving a page or submitting a form
 *   - Apple-Pay style tilt on .tilt cards (pointer devices only)
 *   - Count-up for [data-count] numbers
 *   - Sliding indicator for the sidebar and segmented controls
 *   - Alpine components: sidebar (collapse), cmdk (Ctrl+K command menu), donut
 *
 * Everything respects "reduce motion".
 */
(function () {
  const reduceMotion = window.matchMedia("(prefers-reduced-motion: reduce)").matches;
  // Low-powered machines (2 cores or 2 GB) skip the page-level cross-fade
  // snapshot, which is the heaviest effect; everything else stays.
  const lowPower = (navigator.hardwareConcurrency || 8) <= 2 || (navigator.deviceMemory || 8) <= 2;
  if (lowPower) document.documentElement.classList.add("low-power");
  document.addEventListener("htmx:load", () => { if (lowPower && window.htmx) htmx.config.globalViewTransitions = false; }, { once: true });

  // Two harmless rejections happen when a page swap interrupts an animation:
  //  - Alpine: a closing x-transition was cut short ({isFromCancelledTransition})
  //  - browser: a page transition was skipped because a new load started
  // Swallow just these so real errors stand out in the console.
  window.addEventListener("unhandledrejection", (e) => {
    const r = e.reason;
    const benign = (r && r.isFromCancelledTransition) ||
      (typeof DOMException !== "undefined" && r instanceof DOMException &&
       ["AbortError", "InvalidStateError"].includes(r.name));
    if (benign) e.preventDefault();
  });
  const finePointer = window.matchMedia("(hover: hover) and (pointer: fine)").matches;

  // ---------------------------------------------------------------- progress
  function startProgress() {
    const bar = document.querySelector(".nav-progress");
    if (!bar) return;
    bar.classList.remove("done");
    void bar.offsetWidth;
    bar.classList.add("run");
  }
  document.addEventListener("click", (e) => {
    const a = e.target.closest("a[href]");
    if (!a || e.defaultPrevented || e.button !== 0 || e.metaKey || e.ctrlKey || e.shiftKey) return;
    const href = a.getAttribute("href");
    if (!href || href.startsWith("#") || a.target === "_blank" || a.hasAttribute("download")) return;
    if (href.includes("export.xlsx") || href.includes("template.") || href.includes("/bill/")) return;
    if (a.closest("[hx-boost='true']") && !a.closest("[hx-boost='false']")) return;  // htmx shows its own progress
    if (a.origin === location.origin) startProgress();
  });
  document.addEventListener("submit", (e) => {
    if (e.target.closest("[hx-boost='true']") && !e.target.closest("[hx-boost='false']")) return;
    if (!e.defaultPrevented) startProgress();
  });
  function finishProgress() {
    const bar = document.querySelector(".nav-progress");
    if (bar) { bar.classList.remove("run"); bar.classList.add("done"); }
  }
  window.addEventListener("pageshow", finishProgress);

  // ---------------------------------------------------------------- tilt
  function bindTilt(el) {
    if (reduceMotion || !finePointer || el.dataset.tiltBound) return;
    el.dataset.tiltBound = "1";
    const max = parseFloat(el.dataset.tilt || "7");
    // Measure once when the pointer comes in and update at most once a frame,
    // so moving the mouse never forces extra layout work.
    let rect = null, frame = 0, px = 0, py = 0;
    el.addEventListener("pointerenter", () => { rect = el.getBoundingClientRect(); });
    el.addEventListener("pointermove", (e) => {
      px = e.clientX; py = e.clientY;
      if (frame) return;
      frame = requestAnimationFrame(() => {
        frame = 0;
        const r = rect || (rect = el.getBoundingClientRect());
        const x = (px - r.left) / r.width, y = (py - r.top) / r.height;
        // The edge under the cursor is pushed away from you, like pressing a card.
        el.style.setProperty("--ry", `${(x - 0.5) * -max * 2}deg`);
        el.style.setProperty("--rx", `${(y - 0.5) * max * 2}deg`);
        el.style.setProperty("--gx", `${x * 100}%`);
        el.style.setProperty("--gy", `${y * 100}%`);
        el.classList.add("is-tilting");
      });
    }, { passive: true });
    window.addEventListener("scroll", () => { rect = null; }, { passive: true });
    el.addEventListener("pointerleave", () => {
      cancelAnimationFrame(frame); frame = 0; rect = null;
      el.classList.remove("is-tilting");
      el.style.setProperty("--rx", "0deg");
      el.style.setProperty("--ry", "0deg");
    });
  }

  // ---------------------------------------------------------------- count-up
  function countUp(el) {
    if (el.dataset.counted) return;
    el.dataset.counted = "1";
    const target = parseFloat(el.dataset.count);
    const from = parseFloat(el.dataset.from || "0") || 0;   // set when morphing between filter states
    const decimals = parseInt(el.dataset.decimals || "0", 10);
    const prefix = el.dataset.prefix || "";
    const fmt = (v) => prefix + v.toLocaleString("en-IN", { minimumFractionDigits: decimals, maximumFractionDigits: decimals });
    if (reduceMotion || !isFinite(target)) { el.textContent = fmt(target || 0); return; }
    if (from === target) { el.textContent = fmt(target); return; }
    el.textContent = fmt(from);
    const start = performance.now(), dur = from ? 600 : 700;
    const tick = (now) => {
      const t = Math.min(1, (now - start) / dur);
      const eased = 1 - Math.pow(1 - t, 3);
      el.textContent = fmt(from + (target - from) * eased);
      if (t < 1) requestAnimationFrame(tick);
      else el.textContent = fmt(target);
    };
    requestAnimationFrame(tick);
  }

  // ---------------------------------------------------------------- sliding thumbs
  function placeThumb(container, thumb, active, vertical) {
    if (!active) { thumb.style.opacity = 0; return; }
    const c = container.getBoundingClientRect(), a = active.getBoundingClientRect();
    thumb.style.opacity = 1;
    if (vertical) {
      thumb.style.transform = `translateY(${a.top - c.top}px)`;
      thumb.style.height = `${a.height}px`;
    } else {
      thumb.style.transform = `translateX(${a.left - c.left}px)`;
      thumb.style.width = `${a.width}px`;
    }
  }
  // Where each segmented control's thumb is just before the content is swapped.
  const segThumbs = new Map();
  document.addEventListener("htmx:beforeSwap", () => {
    document.querySelectorAll("#content .segmented").forEach((seg) => {
      const th = seg.querySelector(".thumb");
      if (!th) return;
      const c = seg.getBoundingClientRect(), r = th.getBoundingClientRect();
      if (r.width) segThumbs.set(seg.getAttribute("aria-label") || "", { x: r.left - c.left, w: r.width });
    });
  });
  function bindSegmented(seg) {
    const thumb = seg.querySelector(".thumb");
    if (!thumb || seg.dataset.bound) return;
    seg.dataset.bound = "1";
    const place = (el) => placeThumb(seg, thumb, el, false);
    // When the page is re-rendered after a click (a filter change swaps the
    // content), the new control takes over from wherever the old thumb was,
    // mid-slide, and finishes the slide; otherwise it starts in place.
    const key = seg.getAttribute("aria-label") || "";
    const was = segThumbs.get(key);
    segThumbs.delete(key);
    thumb.style.transition = "none";
    if (was) { Object.assign(thumb.style, { opacity: 1, transform: `translateX(${was.x}px)`, width: `${was.w}px` }); }
    else place(seg.querySelector(".on"));
    void thumb.offsetWidth;
    thumb.style.transition = "";
    if (was) place(seg.querySelector(".on"));
    seg.querySelectorAll("a, button").forEach((el) => {
      el.addEventListener("click", () => { seg.querySelectorAll(".on").forEach((o) => o.classList.remove("on")); el.classList.add("on"); place(el); });
    });
  }
  function placeNav(nav, link, animate = true) {
    const ind = nav.querySelector(".nav-indicator");
    if (!ind) return;
    if (!animate) ind.style.transition = "none";
    placeThumb(nav, ind, link || nav.querySelector(".nav-link.active"), true);
    if (!animate) { void ind.offsetWidth; ind.style.transition = ""; }
  }
  function bindNav(nav) {
    if (nav.dataset.bound) { placeNav(nav); return; }
    nav.dataset.bound = "1";
    placeNav(nav, null, false);
    // Slide immediately on click (instant feedback); corrected after the swap.
    nav.addEventListener("click", (e) => {
      const link = e.target.closest(".nav-link");
      if (link && !e.metaKey && !e.ctrlKey) placeNav(nav, link);
    });
  }

  // Underline that slides between tabs (Lists & fields).
  function bindTabs(tabs) {
    let ink = tabs.querySelector(".tab-ink");
    if (!ink) { ink = document.createElement("span"); ink.className = "tab-ink"; tabs.appendChild(ink); }
    const active = tabs.querySelector(".tab.active");
    const prev = sessionStorage.getItem("tab-ink");
    const place = (el, animate) => {
      if (!el) return;
      if (!animate) ink.style.transition = "none";
      ink.style.transform = `translateX(${el.offsetLeft}px)`;
      ink.style.width = `${el.offsetWidth}px`;
      if (!animate) { void ink.offsetWidth; ink.style.transition = ""; }
    };
    if (prev && active && !reduceMotion) {        // start where the last tab was, then slide
      const [x, w] = prev.split(",");
      ink.style.transition = "none"; ink.style.transform = `translateX(${x}px)`; ink.style.width = `${w}px`;
      void ink.offsetWidth; ink.style.transition = "";
      requestAnimationFrame(() => place(active, true));
    } else place(active, false);
    tabs.querySelectorAll(".tab").forEach((t) => t.addEventListener("click", () => {
      sessionStorage.setItem("tab-ink", `${t.offsetLeft},${t.offsetWidth}`);
      place(t, true);
    }));
  }

  // Cards that start below the fold rise in when scrolled to (not on filter morphs).
  const revealIO = "IntersectionObserver" in window && !reduceMotion
    ? new IntersectionObserver((entries) => entries.forEach((en) => {
        if (en.isIntersecting) { en.target.classList.add("revealed"); revealIO.unobserve(en.target); }
      }), { rootMargin: "0px 0px -40px 0px" })
    : null;
  function bindReveal(root) {
    if (!revealIO || root.classList?.contains("is-morph")) return;
    const fold = window.innerHeight;
    // Read every position first, then change classes: one layout pass, not one per card.
    const cards = [...root.querySelectorAll(".content > .card, .content > section.card, .viz-grid > .card, .help-sec")];
    const below = cards.filter((card) => card.getBoundingClientRect().top > fold);
    below.forEach((card) => { card.classList.add("reveal-on-scroll"); revealIO.observe(card); });
  }
  function popActiveIcon() {
    if (reduceMotion) return;
    const link = document.querySelector("#nav-links .nav-link.active");
    if (!link) return;
    link.classList.remove("just-active"); void link.offsetWidth; link.classList.add("just-active");
  }

  function init(root = document) {
    bindReveal(root === document ? (document.getElementById("content") || document.body) : root);
    root.querySelectorAll(".tilt").forEach(bindTilt);
    root.querySelectorAll(".segmented").forEach(bindSegmented);
    document.querySelectorAll(".nav").forEach(bindNav);
    root.querySelectorAll(".tabs").forEach(bindTabs);
    document.querySelectorAll("[data-glider]").forEach(bindGlider);
    const counters = root.querySelectorAll("[data-count]");
    if ("IntersectionObserver" in window) {
      const io = new IntersectionObserver((entries) => entries.forEach((en) => {
        if (en.isIntersecting) { countUp(en.target); io.unobserve(en.target); }
      }), { threshold: 0.3 });
      counters.forEach((c) => io.observe(c));
    } else counters.forEach(countUp);
  }
  document.addEventListener("DOMContentLoaded", () => init());
  window.addEventListener("resize", () => {
    document.querySelectorAll(".nav").forEach((n) => placeNav(n, null, false));
    document.querySelectorAll("[data-glider]").forEach((g) => placeGlider(g, false));
  });

  // ---------------------------------------------------------------- gliders (radio tabs)
  // A highlight that slides from the old choice to the new one in radio
  // "tabs" (record type on the purchase form, event kind on the unit log).
  // What changes with the choice slides in from the side the highlight went:
  // elements marked .glide-in (shown/hidden by Alpine) and [data-glide-swap]
  // (text that changes in place). --dir is +1 (moved right/down) or -1.
  function placeGlider(group, animate = true) {
    let g = group.querySelector(":scope > .glider");
    if (!g) {
      g = document.createElement("span");
      g.className = "glider"; g.setAttribute("aria-hidden", "true");
      group.prepend(g);
    }
    const on = group.querySelector("label:has(input:checked)");
    if (!on) { g.style.opacity = "0"; return; }
    if (!animate) g.style.transition = "none";
    Object.assign(g.style, { opacity: "1", left: on.offsetLeft + "px", top: on.offsetTop + "px",
                             width: on.offsetWidth + "px", height: on.offsetHeight + "px" });
    if (!animate) { void g.offsetWidth; g.style.transition = ""; }
  }
  function bindGlider(group) {
    placeGlider(group, false);
    if (group.dataset.bound) return;
    group.dataset.bound = "1";
    const labels = () => [...group.querySelectorAll("label")];
    let last = labels().findIndex((l) => l.querySelector("input:checked"));
    group.addEventListener("change", (e) => {
      if (!e.target.matches("input[type=radio]")) return;
      const now = labels().indexOf(e.target.closest("label"));
      const dir = now >= last ? 1 : -1;
      last = now;
      const scope = group.closest("form") || document;
      scope.style?.setProperty("--dir", dir);
      document.getElementById("content")?.style.setProperty("--dir", dir);
      placeGlider(group);
      const g = group.querySelector(":scope > .glider");
      g.classList.remove("moving"); void g.offsetWidth; g.classList.add("moving");
      requestAnimationFrame(() => document.querySelectorAll("#content [data-glide-swap], main [data-glide-swap]").forEach((el) => {
        el.classList.remove("glide-swap"); void el.offsetWidth; el.classList.add("glide-swap");
      }));
    });
    if ("ResizeObserver" in window) new ResizeObserver(() => placeGlider(group, false)).observe(group);
  }

  // ---------------------------------------------------------------- chart <-> table flip
  // "Show table" turns the chart card over: it rotates edge-on, the content
  // swaps while it can't be seen, and it turns back with the table (and the
  // card's height eases to the new content).
  window.flipCard = function (btn, toggle) {
    const card = btn.closest(".card");
    if (!card || reduceMotion || !card.animate) { toggle(); return; }
    if (card._flipping) return;
    card._flipping = true;
    const dir = card.classList.contains("is-flipped") ? -1 : 1;
    const h0 = card.offsetHeight;
    card.classList.add("flipping");
    const out = card.animate([
      { transform: "perspective(1400px) rotateY(0deg)", filter: "brightness(1)" },
      { transform: `perspective(1400px) rotateY(${88 * dir}deg)`, filter: "brightness(.82)" },
    ], { duration: 230, easing: "cubic-bezier(.45, 0, .9, .5)" });
    out.onfinish = () => {
      toggle();
      card.classList.toggle("is-flipped");
      requestAnimationFrame(() => requestAnimationFrame(() => {   // let Alpine render the other side
        const h1 = card.offsetHeight;
        const back = card.animate([
          { transform: `perspective(1400px) rotateY(${-88 * dir}deg)`, height: h0 + "px", filter: "brightness(.82)" },
          { transform: "perspective(1400px) rotateY(0deg)", height: h1 + "px", filter: "brightness(1)" },
        ], { duration: 420, easing: "cubic-bezier(.2, .9, .3, 1.15)" });
        back.onfinish = () => { card._flipping = false; card.classList.remove("flipping"); };
      }));
    };
  };

  // ---------------------------------------------------------------- file size check
  // Inputs marked data-max-mb refuse an oversized file straight away, before a
  // long upload that the server would reject anyway.
  document.addEventListener("change", (e) => {
    const input = e.target;
    if (!input.matches?.("input[type=file][data-max-mb]")) return;
    const max = Number(input.dataset.maxMb) * 1024 * 1024;
    const big = [...(input.files || [])].find((f) => f.size > max);
    const box = input.closest(".field, form") || input.parentElement;
    box.querySelector(".error.size-error")?.remove();
    if (!big) { input.setCustomValidity(""); return; }
    const mb = (big.size / 1048576).toFixed(1);
    const msg = `“${big.name}” is ${mb} MB; the limit is ${input.dataset.maxMb} MB. Scan at a lower resolution or save a smaller PDF.`;
    input.value = "";
    input.dispatchEvent(new Event("input", { bubbles: true }));
    const err = document.createElement("div");
    err.className = "error size-error"; err.setAttribute("role", "alert"); err.textContent = msg;
    (input.hidden ? input.closest("label") || input : input).insertAdjacentElement("afterend", err);
  }, true);

  // ---------------------------------------------------------------- email domain
  // Inputs marked data-email-domain="pilani.bits-pilani.ac.in" get:
  //  * a button inside the field that adds the domain ("ravi" -> "ravi@pilani…"),
  //    shown once something is typed and the address isn't complete yet;
  //  * a greyed-out completion after "@" ("ravi@pi" + "lani.bits-pilani.ac.in")
  //    that Tab or → accepts. Submitting with a half-typed domain completes it.
  function setupEmailDomain(input) {
    if (input.dataset.domainReady) return;
    const domains = (input.dataset.emailDomain || "").split(",").map((d) => d.trim().toLowerCase()).filter(Boolean);
    if (!domains.length) return;
    input.dataset.domainReady = "1";

    const wrap = document.createElement("span");
    wrap.className = "email-wrap";
    input.parentNode.insertBefore(wrap, input);
    wrap.appendChild(input);
    const ghost = document.createElement("span");
    ghost.className = "email-ghost";
    ghost.setAttribute("aria-hidden", "true");
    ghost.innerHTML = '<span class="eg-typed"></span><span class="eg-rest"></span>';
    const [typedEl, restEl] = ghost.children;
    const btn = document.createElement("button");
    btn.type = "button";
    btn.className = "domain-btn";
    btn.tabIndex = -1;                       // keyboard users have Tab completion
    btn.setAttribute("aria-label", `Add @${domains[0]}`);
    btn.title = `Add @${domains[0]}`;
    btn.innerHTML = `<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.2" stroke-linecap="round" aria-hidden="true"><path d="M12 5v14M5 12h14"/></svg><span>@${domains[0]}</span>`;
    wrap.append(ghost, btn);

    const parts = () => {
      const v = input.value, at = v.indexOf("@");
      return at < 0 ? { local: v, after: null } : { local: v.slice(0, at), after: v.slice(at + 1) };
    };
    // The rest of the domain to suggest, or "".
    const suggestion = () => {
      const { local, after } = parts();
      if (after === null || !local.trim() || after.includes("@")) return "";
      const typed = after.toLowerCase();
      const d = domains.find((x) => x.startsWith(typed) && x !== typed);
      return d ? d.slice(typed.length) : "";
    };
    const complete = (domain) => {
      const local = parts().local.trim();
      if (!local) { input.focus(); return; }
      input.value = `${local}@${domain}`;
      input.dispatchEvent(new Event("input", { bubbles: true }));
      input.focus();
      try { input.setSelectionRange(input.value.length, input.value.length); } catch (err) { /* type=email: caret is already at the end */ }
      wrap.classList.remove("just-done"); void wrap.offsetWidth; wrap.classList.add("just-done");
      update();
    };
    const acceptSuggestion = () => {
      const rest = suggestion();
      if (!rest) return false;
      const typed = parts().after.toLowerCase();
      complete(domains.find((x) => x.startsWith(typed)));
      return true;
    };
    function update() {
      const v = input.value;
      const { local, after } = parts();
      const done = after !== null && domains.includes(after.trim().toLowerCase());
      const showBtn = !!local.trim() && !done;
      wrap.classList.toggle("has-btn", showBtn);
      if (showBtn && !wrap.style.getPropertyValue("--dbtn-w")) wrap.style.setProperty("--dbtn-w", `${btn.offsetWidth}px`);
      btn.disabled = !showBtn;
      // Ghost text only while typing at the end of a field that isn't scrolled.
      // (type=email inputs don't report the caret: assume it's at the end)
      const atEnd = input.selectionStart === null || (input.selectionStart === v.length && input.selectionEnd === v.length);
      const rest = document.activeElement === input && atEnd ? suggestion() : "";
      typedEl.textContent = v;
      restEl.textContent = rest;
      wrap.classList.toggle("has-ghost", !!rest && input.scrollWidth <= input.clientWidth);
    }

    btn.addEventListener("mousedown", (e) => e.preventDefault());   // keep focus in the field
    btn.addEventListener("click", () => {
      const typed = (parts().after || "").toLowerCase();
      complete(domains.find((x) => typed && x.startsWith(typed)) || domains[0]);
    });
    input.addEventListener("keydown", (e) => {
      if (e.key === "Tab" && !e.shiftKey && wrap.classList.contains("has-ghost")) { if (acceptSuggestion()) e.preventDefault(); }
      else if (e.key === "ArrowRight" && wrap.classList.contains("has-ghost")) { if (acceptSuggestion()) e.preventDefault(); }
      else if (e.key === "Enter") acceptSuggestion();                 // complete, then submit as usual
    });
    ["input", "focus", "blur", "keyup", "click", "select"].forEach((ev) => input.addEventListener(ev, update));
    input.addEventListener("scroll", update);
    input.form?.addEventListener("submit", () => { acceptSuggestion(); }, true);
    update();
  }
  const initEmailDomains = (root) => (root || document).querySelectorAll?.("input[data-email-domain]").forEach(setupEmailDomain);
  document.addEventListener("DOMContentLoaded", () => initEmailDomains());
  document.addEventListener("htmx:load", (e) => initEmailDomains(e.detail?.elt));

  // ---------------------------------------------------------------- live search
  // Highlight the searched words in the result rows (invoice, vendor, faculty,
  // what-matched note), dim the old results while new ones load, and let "/"
  // jump to the search box from anywhere on the page.
  function highlightResults(root) {
    const res = (root || document).querySelector?.("#results") || document.getElementById("results");
    if (!res) return;
    const words = (res.dataset.q || "").trim().split(/\s+/).filter((w) => w.length > 0).slice(0, 6);
    if (!words.length) return;
    const re = new RegExp("(" + words.map((w) => w.replace(/[.*+?^${}()|[\]\\]/g, "\\$&")).join("|") + ")", "gi");
    res.querySelectorAll("[data-hl], .match-hint span").forEach((cell) => {
      const walker = document.createTreeWalker(cell, NodeFilter.SHOW_TEXT);
      const nodes = [];
      while (walker.nextNode()) if (walker.currentNode.nodeValue.trim() && !walker.currentNode.parentElement.closest("mark, .badge")) nodes.push(walker.currentNode);
      nodes.forEach((n) => {
        if (!re.test(n.nodeValue)) return;
        re.lastIndex = 0;
        const frag = document.createDocumentFragment();
        n.nodeValue.split(re).forEach((part, i) => {
          if (!part) return;
          if (i % 2) { const m = document.createElement("mark"); m.className = "hl"; m.textContent = part; frag.appendChild(m); }
          else frag.appendChild(document.createTextNode(part));
        });
        n.replaceWith(frag);
      });
    });
  }
  document.addEventListener("DOMContentLoaded", () => highlightResults());
  window.addEventListener("navigated", () => highlightResults());
  document.addEventListener("htmx:beforeRequest", (e) => {
    if (e.detail.elt.matches?.("form.is-live")) document.getElementById("results")?.classList.add("is-loading");
  });
  document.addEventListener("htmx:afterSettle", (e) => {
    if (e.detail.elt?.matches?.("form.is-live") || e.detail.target?.id === "results") {
      highlightResults();
      init(document.getElementById("results") || document);
    }
  });
  document.addEventListener("keydown", (e) => {
    if (e.key !== "/" || e.ctrlKey || e.metaKey || e.altKey) return;
    if (e.target.closest("input, textarea, select, [contenteditable=true]")) return;
    const q = document.getElementById("q");
    if (!q) return;
    e.preventDefault(); q.focus(); q.select();
  });

  // ---------------------------------------------------------------- downloads
  // Links marked data-download fetch the file here instead of leaving it to the
  // browser, so the button and a small card can show what is happening:
  // preparing (the server builds the spreadsheet), downloading (with % when the
  // size is known), saved. Any failure falls back to a normal download.
  const wait = (ms) => new Promise((r) => setTimeout(r, ms));
  const fmtSize = (n) => n > 1048576 ? (n / 1048576).toFixed(1) + " MB" : Math.max(1, Math.round(n / 1024)) + " KB";
  function fileNameFrom(cd) {
    const m = /filename\*?=(?:UTF-8'')?"?([^";]+)"?/i.exec(cd || "");
    return m ? decodeURIComponent(m[1]) : "";
  }
  function downloadCard(title) {
    let stack = document.querySelector(".dl-stack");
    if (!stack) { stack = document.createElement("div"); stack.className = "dl-stack"; stack.setAttribute("aria-live", "polite"); document.body.appendChild(stack); }
    const card = document.createElement("div");
    card.className = "dl-card is-busy";
    card.innerHTML = `<span class="dl-file" aria-hidden="true"><span class="dl-ext">XLSX</span>
        <svg viewBox="0 0 24 24" class="dl-tick"><path d="m6 12.5 4 4 8-9"/></svg></span>
      <span class="dl-text"><strong class="dl-name"></strong><small class="dl-sub">Preparing…</small>
        <span class="dl-bar"><i></i></span></span>
      <button type="button" class="dl-x" aria-label="Dismiss">×</button>`;
    card.querySelector(".dl-name").textContent = title;
    card.querySelector(".dl-x").onclick = () => close();
    stack.appendChild(card);
    const sub = card.querySelector(".dl-sub"), bar = card.querySelector(".dl-bar i");
    let closer = 0;
    function close() { card.classList.add("is-leaving"); setTimeout(() => card.remove(), 350); }
    return {
      name(n) {
        card.querySelector(".dl-name").textContent = n;
        const ext = (n.split(".").pop() || "").toUpperCase();
        if (ext && ext.length <= 4) card.querySelector(".dl-ext").textContent = ext;
      },
      progress(frac, got) {
        card.classList.add("is-loading");
        if (frac == null) { sub.textContent = `Downloading… ${fmtSize(got)}`; return; }
        card.classList.add("is-known");
        bar.style.width = Math.round(frac * 100) + "%";
        sub.textContent = `Downloading… ${Math.round(frac * 100)}%`;
      },
      done(size) {
        card.classList.remove("is-busy", "is-loading"); card.classList.add("is-done");
        bar.style.width = "100%";
        sub.textContent = `Saved to your downloads · ${fmtSize(size)}`;
        closer = setTimeout(close, 4200);
        card.addEventListener("mouseenter", () => clearTimeout(closer));
        card.addEventListener("mouseleave", () => { closer = setTimeout(close, 1800); });
      },
      fail() { card.classList.remove("is-busy"); card.classList.add("is-failed"); sub.textContent = "Trying a normal download…"; setTimeout(close, 2500); },
    };
  }
  document.addEventListener("click", async (e) => {
    const a = e.target.closest("a[data-download]");
    if (!a || e.metaKey || e.ctrlKey || e.shiftKey || e.button || !window.fetch || !window.ReadableStream) return;
    if (document.documentElement.dataset.preview === "static") return;
    e.preventDefault();
    if (a.classList.contains("dl-busy")) return;
    a.classList.remove("dl-done");
    a.classList.add("dl-busy");
    a.closest(".menu")?.querySelector("[aria-expanded=true]")?.click();
    const card = downloadCard(a.dataset.download || "Download");
    const started = performance.now();
    try {
      const res = await fetch(a.href, { credentials: "same-origin" });
      if (!res.ok || /text\/html/.test(res.headers.get("Content-Type") || "")) throw new Error(String(res.status));
      const name = fileNameFrom(res.headers.get("Content-Disposition")) || "download";
      card.name(name);
      const total = Number(res.headers.get("Content-Length")) || 0;
      const reader = res.body.getReader();
      const chunks = []; let got = 0;
      for (;;) {
        const { done, value } = await reader.read();
        if (done) break;
        chunks.push(value); got += value.length;
        card.progress(total ? got / total : null, got);
      }
      // Let the animation be seen even when the file is ready instantly.
      const left = (reduceMotion ? 0 : 650) - (performance.now() - started);
      if (left > 0) await wait(left);
      const blob = new Blob(chunks, { type: res.headers.get("Content-Type") || "application/octet-stream" });
      const url = URL.createObjectURL(blob);
      const tmp = document.createElement("a");
      tmp.href = url; tmp.download = name; tmp.hidden = true;
      document.body.appendChild(tmp); tmp.click(); tmp.remove();
      setTimeout(() => URL.revokeObjectURL(url), 10000);
      a.classList.replace("dl-busy", "dl-done");
      card.done(blob.size);
      setTimeout(() => a.classList.remove("dl-done"), 2400);
    } catch (err) {
      a.classList.remove("dl-busy");
      card.fail();
      window.location.href = a.href;
    }
  });

  // ---------------------------------------------------------------- static preview (GitHub Pages)
  // The read-only copy has no server: stop form submits and server-only links
  // and say why, instead of failing with a 404.
  if (document.documentElement.dataset.preview === "static") {
    const note = (text) => {
      let t = document.getElementById("preview-note");
      if (!t) {
        t = document.createElement("div");
        t.id = "preview-note"; t.className = "preview-note"; t.setAttribute("role", "status");
        document.body.appendChild(t);
      }
      t.textContent = text;
      t.classList.remove("show"); void t.offsetWidth; t.classList.add("show");
      clearTimeout(t._timer); t._timer = setTimeout(() => t.classList.remove("show"), 3200);
    };
    document.addEventListener("submit", (e) => {
      e.preventDefault(); e.stopImmediatePropagation();
      note("This is a read-only preview: saving and filter forms work in the live portal.");
    }, true);
    document.addEventListener("click", (e) => {
      const a = e.target.closest("[data-static-blocked]");
      if (!a) return;
      e.preventDefault(); e.stopImmediatePropagation();
      note("That page needs the live portal (it changes data or downloads a file).");
    }, true);
  }

  // ---------------------------------------------------------------- loading placeholders
  // A slow page change shows a skeleton of the next page; a slow filter
  // change (same page) keeps the current page and shimmers its cards.
  let loadingTimer = null;
  const SKELETON = `<div class="page-skeleton" aria-hidden="true">
      <div class="sk sk-eyebrow"></div><div class="sk sk-title"></div><div class="sk sk-line"></div>
      <div class="sk-stats"><div class="sk sk-card"></div><div class="sk sk-card"></div><div class="sk sk-card"></div><div class="sk sk-card"></div></div>
      <div class="sk sk-block"></div><div class="sk-row"><div class="sk sk-block"></div><div class="sk sk-block"></div></div></div>`;
  function startLoading(samePage) {
    clearTimeout(loadingTimer);
    loadingTimer = setTimeout(() => {
      const c = document.getElementById("content");
      if (!c) return;
      if (samePage) c.classList.add("is-refreshing");
      else if (!c.querySelector(".page-skeleton")) {
        c.classList.add("is-skeleton");
        c.insertAdjacentHTML("afterbegin", SKELETON);
      }
    }, samePage ? 120 : 220);
  }
  function stopLoading() {
    clearTimeout(loadingTimer);
    const c = document.getElementById("content");
    if (!c) return;
    c.classList.remove("is-refreshing", "is-skeleton");
    c.querySelectorAll(".page-skeleton").forEach((s) => s.remove());
  }
  window.addEventListener("pageshow", stopLoading);

  // ---------------------------------------------------------------- morphing between filter states
  // When a filter changes, the page is re-rendered by the server. Instead of
  // replaying the entrance animations, numbers count from their old value
  // and bars/donut slices grow or shrink from where they were.
  const EASE = "cubic-bezier(.2, .8, .2, 1)";
  const cardKey = (el) => {
    const card = el.closest(".card, section");
    const h = card && card.querySelector("h2, .stat-label");
    return h ? h.textContent.trim() : "";
  };
  function captureMorph(root) {
    const st = { counts: new Map(), bars: new Map(), vbars: new Map(), segs: new Map() };
    root.querySelectorAll("[data-count]").forEach((el, i) => {
      const v = parseFloat(el.textContent.replace(/[^0-9.\-]/g, "")) || 0;
      st.counts.set(cardKey(el) + "|" + i, v);
      st.counts.set("#" + i, v);   // fallback when a label changes with the filter
    });
    root.querySelectorAll(".hbar").forEach((row) => {
      const fill = row.querySelector(".hbar-fill"), label = row.querySelector(".hbar-label");
      if (fill && label) st.bars.set(cardKey(row) + "|" + label.textContent.trim(), fill.getBoundingClientRect().width);
    });
    root.querySelectorAll(".vbar").forEach((bar, i) => {
      const fill = bar.querySelector(".vbar-fill");
      if (fill) st.vbars.set(cardKey(bar) + "|" + i, fill.getBoundingClientRect().height);
    });
    root.querySelectorAll(".donut circle.seg").forEach((seg) => {
      st.segs.set(cardKey(seg) + "|" + seg.dataset.key, {
        len: parseFloat(getComputedStyle(seg).getPropertyValue("--len")) || 0,
        offset: parseFloat(seg.getAttribute("stroke-dashoffset")) || 0,
      });
    });
    return st;
  }
  function playMorph(root, st) {
    root.classList.add("is-morph");
    const counts = root.querySelectorAll("[data-count]");
    counts.forEach((el, i) => {
      const old = st.counts.get(cardKey(el) + "|" + i) ?? st.counts.get("#" + i);
      if (old !== undefined) {
        el.dataset.from = old;
        if (Math.abs(old - parseFloat(el.dataset.count)) > 0.001 && !reduceMotion) {
          el.classList.add("value-changed");
          setTimeout(() => el.classList.remove("value-changed"), 1200);
        }
      }
      countUp(el);
    });
    if (reduceMotion) return;
    const opts = { duration: 620, easing: EASE };
    root.querySelectorAll(".hbar").forEach((row, i) => {
      const fill = row.querySelector(".hbar-fill"), label = row.querySelector(".hbar-label");
      if (!fill || !label) return;
      const old = st.bars.get(cardKey(row) + "|" + label.textContent.trim());
      const now = fill.getBoundingClientRect().width;
      if (old === undefined) row.animate([{ opacity: 0, transform: "translateY(6px)" }, { opacity: 1, transform: "none" }],
                                         { ...opts, delay: i * 30, fill: "backwards" });
      else if (Math.abs(old - now) > 0.5) fill.animate([{ width: old + "px" }, { width: now + "px" }], opts);
    });
    root.querySelectorAll(".vbar").forEach((bar, i) => {
      const fill = bar.querySelector(".vbar-fill");
      if (!fill) return;
      const old = st.vbars.get(cardKey(bar) + "|" + i), now = fill.getBoundingClientRect().height;
      fill.animate([{ height: (old ?? 0) + "px" }, { height: now + "px" }], { ...opts, delay: i * 12 });
    });
    root.querySelectorAll(".donut circle.seg").forEach((seg) => {
      const old = st.segs.get(cardKey(seg) + "|" + seg.dataset.key) || { len: 0, offset: parseFloat(seg.getAttribute("stroke-dashoffset")) || 0 };
      const len = parseFloat(getComputedStyle(seg).getPropertyValue("--len")) || 0;
      seg.animate([{ strokeDasharray: `${old.len} 999`, strokeDashoffset: old.offset },
                   { strokeDasharray: `${len} 999`, strokeDashoffset: parseFloat(seg.getAttribute("stroke-dashoffset")) || 0 }], opts);
    });
    // Rows of a filtered table: a quick fade so the change is noticed.
    root.querySelectorAll("tbody.stagger > tr, .condition-strip > a").forEach((el, i) =>
      el.animate([{ opacity: 0 }, { opacity: 1 }], { duration: 260, delay: Math.min(i, 12) * 18, fill: "backwards" }));
  }
  let morphState = null;

  // ---------------------------------------------------------------- htmx (smooth navigation)
  // Only #content (and the nav links) are swapped; the sidebar stays put.
  const samePath = (url) => {
    try { return new URL(url, location.href).pathname === location.pathname; } catch (err) { return false; }
  };
  document.addEventListener("htmx:beforeRequest", (e) => {
    if (e.detail.boosted) {
      startProgress();
      const cfg = e.detail.requestConfig || {};
      startLoading(cfg.verb === "get" && samePath(e.detail.pathInfo.requestPath));
    }
    const form = e.detail.elt.tagName === "FORM" ? e.detail.elt : null;
    const btn = form && (lastSubmitter || form.querySelector("button[type=submit]:not([formnovalidate])"));
    if (btn && form.contains(btn)) btn.classList.add("is-loading");
  });
  let lastSubmitter = null;
  document.addEventListener("submit", (e) => { lastSubmitter = e.submitter || null; }, true);

  document.addEventListener("htmx:beforeSwap", (e) => {
    const xhr = e.detail.xhr;
    if (!e.detail.boosted || !xhr) return;
    // Not an app page (sign-in, technical admin, a server error page…): load it normally.
    if (!/id="content"/.test(xhr.responseText || "")) {
      e.preventDefault();
      window.location.href = xhr.responseURL || e.detail.pathInfo.requestPath;
      return;
    }
    // Same page, new filters: keep the scroll position, skip the page slide, morph the values.
    const cfg = e.detail.requestConfig || {};
    if (cfg.verb === "get" && samePath(xhr.responseURL || e.detail.pathInfo.requestPath)) {
      e.detail.swapOverride = "outerHTML show:none transition:false";
      const c = document.getElementById("content");
      morphState = c ? captureMorph(c) : null;
      keepScroll = window.scrollY;
    } else { morphState = null; keepScroll = null; }
  });
  // htmx scrolls boosted links to the top; on a filter change, stay where you were.
  let keepScroll = null;
  document.addEventListener("htmx:afterSwap", () => {
    // Runs right after the new content is inserted, before it is painted.
    if (keepScroll !== null) { window.scrollTo({ top: keepScroll, behavior: "instant" }); }
    const c = document.getElementById("content");
    if (morphState && c) { playMorph(c, morphState); morphState = null; }
    c?.querySelectorAll(".segmented").forEach(bindSegmented);   // before paint: no frame without the thumb
  });
  document.addEventListener("htmx:afterSettle", (e) => {
    finishProgress();
    lastSubmitter = null;
    stopLoading();
    if (e.detail.target && e.detail.target.id === "content") {
      const c = document.getElementById("content");
      if (keepScroll !== null) { window.scrollTo({ top: keepScroll, behavior: "instant" }); keepScroll = null; }
      init(c || document);
      if (!c?.classList.contains("is-morph")) popActiveIcon();
      window.dispatchEvent(new CustomEvent("navigated"));
    }
  });
  ["htmx:sendError", "htmx:timeout"].forEach((ev) => document.addEventListener(ev, (e) => {
    // Network trouble: fall back to a normal page load.
    finishProgress();
    stopLoading();
    if (e.detail.requestConfig && e.detail.requestConfig.verb === "get") window.location.href = e.detail.pathInfo.requestPath;
  }));

  // Navigate with the same smooth swap from code (e.g. the command menu).
  // One permanent hidden link inside the boosted shell: htmx reads its
  // inherited settings (target/select) when the response arrives, so it must
  // still be in the page then — never create-and-remove it.
  window.portalNavigate = function (url) {
    const app = document.querySelector(".app[hx-boost]");
    if (!window.htmx || !app) { window.location = url; return; }
    let a = document.getElementById("portal-nav-link");
    if (!a) {
      a = document.createElement("a");
      a.id = "portal-nav-link"; a.hidden = true; a.setAttribute("aria-hidden", "true");
      app.appendChild(a);
    }
    a.setAttribute("href", url);
    htmx.process(a);
    a.click();
  };

  // ---------------------------------------------------------------- theme (light / dark)
  // The page starts in the saved theme, or the computer's (script in <head>).
  // The switch saves a choice and reveals the new theme in a circle that
  // spreads from the switch itself.
  const root = document.documentElement;
  function syncThemeSwitches() {
    const dark = root.dataset.theme === "dark";
    document.querySelectorAll("[data-theme-toggle]").forEach((b) => {
      b.setAttribute("aria-checked", dark ? "true" : "false");
      b.title = dark ? "Switch to light mode" : "Switch to dark mode";
    });
  }
  function setTheme(next, from) {
    const apply = () => {
      root.dataset.theme = next;
      try { localStorage.setItem("theme", next); } catch (e) { /* storage off */ }
      syncThemeSwitches();
    };
    if (reduceMotion || !document.startViewTransition || !from) {
      root.classList.add("theme-fade");
      apply();
      setTimeout(() => root.classList.remove("theme-fade"), 400);
      return;
    }
    const r = from.getBoundingClientRect();
    const x = r.left + r.width / 2, y = r.top + r.height / 2;
    const radius = Math.hypot(Math.max(x, innerWidth - x), Math.max(y, innerHeight - y));
    root.classList.add("theme-switching");
    const t = document.startViewTransition(apply);
    t.ready.then(() => {
      root.animate({ clipPath: [`circle(0px at ${x}px ${y}px)`, `circle(${radius}px at ${x}px ${y}px)`] },
                   { duration: 700, easing: "cubic-bezier(.4, 0, .2, 1)", pseudoElement: "::view-transition-new(root)" });
    }).catch(() => {});
    t.finished.finally(() => root.classList.remove("theme-switching"));
  }
  document.addEventListener("click", (e) => {
    const b = e.target.closest("[data-theme-toggle]");
    if (!b) return;
    setTheme(root.dataset.theme === "dark" ? "light" : "dark", b);
  });
  // Follow the computer's setting until a choice has been made here.
  matchMedia("(prefers-color-scheme: dark)").addEventListener("change", (e) => {
    let saved = null;
    try { saved = localStorage.getItem("theme"); } catch (err) { /* storage off */ }
    if (!saved) { root.dataset.theme = e.matches ? "dark" : "light"; syncThemeSwitches(); }
  });
  document.addEventListener("DOMContentLoaded", syncThemeSwitches);
  document.addEventListener("htmx:afterSettle", syncThemeSwitches);

  // ---------------------------------------------------------------- logo flip
  // One coin-flip per hover; it completes even if the pointer leaves early.
  document.addEventListener("pointerover", (e) => {
    const brand = e.target.closest(".brand, .auth-logo");
    if (!brand || reduceMotion || brand.contains(e.relatedTarget)) return;
    const logo = brand.matches(".auth-logo") ? brand : brand.querySelector(".brand-logo");
    if (!logo || logo.classList.contains("spin")) return;
    logo.classList.add("spin");
    // "settled" stops the sign-in logo's entrance animation replaying afterwards.
    logo.addEventListener("animationend", () => logo.classList.replace("spin", "settled"), { once: true });
  });

  // ---------------------------------------------------------------- button ripple
  // A soft circle spreads from where a button is pressed.
  document.addEventListener("pointerdown", (e) => {
    if (reduceMotion || e.button !== 0) return;
    const btn = e.target.closest(".btn");
    if (!btn || btn.disabled) return;
    const r = btn.getBoundingClientRect();
    const dot = document.createElement("span");
    dot.className = "ripple";
    dot.style.left = `${e.clientX - r.left}px`;
    dot.style.top = `${e.clientY - r.top}px`;
    dot.style.setProperty("--ripple-scale", String(Math.ceil(Math.hypot(r.width, r.height) / 4)));
    btn.appendChild(dot);
    dot.addEventListener("animationend", () => dot.remove());
  });

  // ---------------------------------------------------------------- rail tooltips
  // When the sidebar is collapsed, hovering (or focusing) an icon shows its
  // label beside it. Positioned against the window, so the rail can't clip it.
  let tipEl = null, tipTimer = null;
  function hideTip() {
    clearTimeout(tipTimer);
    if (tipEl) tipEl.classList.remove("show");
  }
  function showTip(target) {
    const app = document.querySelector(".app");
    if (!app || !app.classList.contains("collapsed") || window.innerWidth <= 900) return;
    const label = target.querySelector(".nav-label, .btn-label")?.textContent.trim()
      || target.getAttribute("aria-label") || "";
    if (!label) return;
    if (!tipEl) { tipEl = document.createElement("div"); tipEl.className = "rail-tip"; tipEl.setAttribute("role", "tooltip"); document.body.appendChild(tipEl); }
    const r = target.getBoundingClientRect();
    tipEl.textContent = label;
    tipEl.style.left = `${r.right + 12}px`;
    tipEl.style.top = `${r.top + r.height / 2}px`;
    clearTimeout(tipTimer);
    tipTimer = setTimeout(() => tipEl.classList.add("show"), 60);
  }
  const RAIL_ITEMS = ".sidebar .nav-link, .sidebar .btn-new, .sidebar .cmdk-trigger, .sidebar .collapse-btn";
  document.addEventListener("pointerover", (e) => {
    const t = e.target.closest(RAIL_ITEMS);
    if (t) showTip(t); else if (!e.target.closest(".sidebar")) hideTip();
  });
  document.addEventListener("pointerout", (e) => {
    const t = e.target.closest(RAIL_ITEMS);
    if (t && !t.contains(e.relatedTarget)) hideTip();
  });
  document.addEventListener("focusin", (e) => { const t = e.target.closest(RAIL_ITEMS); if (t) showTip(t); else hideTip(); });
  document.addEventListener("htmx:beforeRequest", hideTip);

  // ---------------------------------------------------------------- Alpine components
  document.addEventListener("alpine:init", () => {
    // Sidebar: open on mobile, collapse on desktop (remembered per browser).
    Alpine.data("shell", () => ({
      nav: false,
      collapsed: false,
      init() {
        window.addEventListener("navigated", () => { this.nav = false; });
        try { this.collapsed = localStorage.getItem("sidebar-collapsed") === "1"; } catch (e) { /* storage off */ }
        this.$watch("collapsed", (v) => {
          try { localStorage.setItem("sidebar-collapsed", v ? "1" : "0"); } catch (e) { /* storage off */ }
          hideTip();
          // Width changes only; keep the active-page marker glued to its link while it animates.
          const until = performance.now() + 420;
          const follow = () => {
            document.querySelectorAll(".nav").forEach((n) => placeNav(n, null, false));
            if (performance.now() < until) requestAnimationFrame(follow);
          };
          requestAnimationFrame(follow);
        });
        // "[" toggles the sidebar (when not typing).
        window.addEventListener("keydown", (e) => {
          if (e.key === "[" && !e.ctrlKey && !e.metaKey && !e.altKey
              && !/input|textarea|select/i.test(document.activeElement.tagName)
              && !document.activeElement.isContentEditable) { this.collapsed = !this.collapsed; }
        });
      },
    }));

    // Ctrl+K / ⌘K command menu: pages + live search of invoices, vendors, people.
    Alpine.data("cmdk", () => ({
      open: false, q: "", results: [], active: 0, loading: false, url: "", pages: [], timer: null,
      indexUrl: "", index: null,
      init() {
        this.url = this.$el.dataset.url;
        this.indexUrl = this.$el.dataset.index || "";   // static preview: saved search index
        this.pages = JSON.parse(document.getElementById("cmdk-pages").textContent);
        this.results = this.pageMatches("");
        window.addEventListener("keydown", (e) => {
          if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === "k") { e.preventDefault(); this.toggle(); }
          else if (e.key === "/" && !this.open && !/input|textarea|select/i.test(document.activeElement.tagName)) {
            e.preventDefault(); this.toggle();
          }
        });
        window.addEventListener("open-cmdk", () => this.toggle(true));
      },
      toggle(force) {
        this.open = force ?? !this.open;
        if (this.open) { this.q = ""; this.results = this.pageMatches(""); this.active = 0;
          // The input lives inside x-if, so wait until it exists.
          requestAnimationFrame(() => document.querySelector(".cmdk-input input")?.focus()); }
      },
      pageMatches(q) {
        q = q.toLowerCase();
        return this.pages.filter((p) => !q || p.label.toLowerCase().includes(q) || (p.keywords || "").includes(q))
          .map((p) => ({ ...p, group: "Go to" }));
      },
      search() {
        clearTimeout(this.timer);
        const q = this.q.trim();
        const pages = this.pageMatches(q);
        this.results = pages;
        this.active = 0;
        if (q.length < 2) return;
        this.loading = true;
        this.timer = setTimeout(async () => {
          try {
            let found;
            if (this.indexUrl) {   // static preview: search a saved index instead of the server
              this.index = this.index || await (await fetch(this.indexUrl)).json();
              const needle = q.toLowerCase();
              found = this.index.filter((r) => (r.label + " " + r.sub).toLowerCase().includes(needle)).slice(0, 12);
            } else {
              const res = await fetch(`${this.url}?q=${encodeURIComponent(q)}`, { credentials: "same-origin" });
              found = (await res.json()).results;
            }
            if (this.q.trim() === q) this.results = [...pages, ...found];
          } catch (e) { /* offline: keep page matches */ }
          this.loading = false;
        }, 150);
      },
      move(step) {
        const n = this.results.length;
        if (!n) return;
        this.active = (this.active + step + n) % n;
        this.$nextTick(() => this.$refs.list.querySelector(".cmdk-item.active")?.scrollIntoView({ block: "nearest" }));
      },
      go(item) {
        if (!item) return;
        this.open = false;
        window.portalNavigate(item.url);
      },
      groupStart(i) { return i === 0 || this.results[i - 1].group !== this.results[i].group; },
    }));

    // Multi-select filter (checkbox list in a popover).
    Alpine.data("multiSelect", () => ({
      open: false, search: "", selected: [], initial: [], labels: {}, allLabel: "", plural: "",
      init() {
        // Read settings here: inside getters $el is the element being rendered, not the root.
        this.allLabel = this.$el.dataset.allLabel;
        this.plural = this.$el.dataset.plural;
        this.$el.querySelectorAll(".ms-option").forEach((o) => {
          const box = o.querySelector("input");
          this.labels[box.value] = o.dataset.label;
          if (box.checked) this.selected.push(box.value);
        });
        this.initial = [...this.selected];
      },
      get summary() {
        const n = this.selected.length;
        if (!n) return this.allLabel;
        if (n === 1) return this.labels[this.selected[0]];
        if (n === Object.keys(this.labels).length) return "All " + this.plural;
        return `${n} ${this.plural}`;
      },
      toggle() {
        if (this.open) return this.cancel();
        this.open = true;
        this.$nextTick(() => this.$refs.search?.focus());
      },
      matches(el) { return !this.search || el.dataset.label.toLowerCase().includes(this.search.toLowerCase()); },
      get noMatches() { return this.search && !Object.values(this.labels).some((l) => l.toLowerCase().includes(this.search.toLowerCase())); },
      selectAll() { this.selected = Object.keys(this.labels); },
      cancel() {   // closing without Apply puts the ticks back as they were
        if (!this.open) return;
        this.selected = [...this.initial]; this.open = false; this.search = "";
      },
      apply() {
        this.initial = [...this.selected]; this.open = false; this.search = "";
        this.$nextTick(() => this.$el.closest("form").requestSubmit());
      },
    }));

    // Help page: highlight the section in view, with a sliding marker.
    Alpine.data("helpToc", () => ({
      active: "start", ink: "",
      init() {
        const links = [...this.$el.querySelectorAll(".help-toc a")];
        const place = () => {
          const a = links.find((l) => l.getAttribute("href") === "#" + this.active);
          if (a) this.ink = `transform: translateY(${a.offsetTop}px); height: ${a.offsetHeight}px`;
        };
        const io = new IntersectionObserver((entries) => {
          entries.forEach((en) => { if (en.isIntersecting) { this.active = en.target.id; place(); } });
        }, { rootMargin: "-20% 0px -65% 0px" });
        this.$el.querySelectorAll(".help-sec").forEach((s) => io.observe(s));
        links.forEach((l) => l.addEventListener("click", (e) => {
          e.preventDefault();
          const target = document.querySelector(l.getAttribute("href"));
          if (target) target.scrollIntoView({ behavior: reduceMotion ? "auto" : "smooth", block: "start" });
        }));
        this.$nextTick(place);
      },
    }));

    // Units grid: copy the first row's value down a column; mark all verified.
    Alpine.data("unitGrid", () => ({
      submitting: false,
      cells(field) {
        return [...this.$root.querySelectorAll(`tbody [name^="units-"][name$="-${field}"]`)]
          .filter((el) => !el.closest("tr").classList.contains("is-deleted"));
      },
      fill(field) {
        const [first, ...rest] = this.cells(field);
        if (!first) return;
        rest.forEach((el, i) => {
          el.value = first.value;
          el.animate([{ background: "var(--accent-soft)" }, { background: "transparent" }],
                     { duration: 600, delay: i * 25, easing: "ease-out" });
        });
      },
      verifyAll() {
        this.cells("last_verified_on").forEach((el) => { el.value = this.$root.dataset.today; });
      },
    }));

    // Row action menu (⋯). Positioned against the window so table scrolling can't clip it.
    Alpine.data("menu", () => ({
      o: false, x: 0, y: 0,
      toggle() {
        if (this.o) { this.o = false; return; }
        const r = this.$refs.btn.getBoundingClientRect();
        this.x = Math.max(8, r.right - 200);
        this.y = r.bottom + 6;
        if (this.y + 180 > window.innerHeight) this.y = r.top - 6 - 150;
        this.o = true;
      },
      init() { window.addEventListener("scroll", () => (this.o = false), { passive: true }); },
    }));

    // Slide-over preview of an invoice (purchase list).
    Alpine.data("peek", () => ({
      open: false, loading: false, html: "", openId: null,
      async show(id, url) {
        this.openId = id; this.open = true; this.loading = true;
        try {
          const res = await fetch(url, { credentials: "same-origin" });
          this.html = res.ok ? await res.text() : "<p class='muted'>Couldn't load this invoice.</p>";
        } catch (e) { this.html = "<p class='muted'>Couldn't load this invoice.</p>"; }
        this.loading = false;
        this.$nextTick(() => {
          document.querySelectorAll(".drawer a[href]:not([target])").forEach((a) =>
            a.addEventListener("click", (ev) => { ev.preventDefault(); this.close(); window.portalNavigate(a.getAttribute("href")); }, { once: true }));
        });
      },
      close() { this.open = false; this.openId = null; },
    }));

    // "Hold to delete": the button fills while held; a full second submits.
    // A quick click only shows how it works. Works with Enter / Space held too.
    Alpine.data("holdToConfirm", () => ({
      progress: 0, holding: false, done: false, hint: false, raf: 0, t0: 0, ms: 1000,
      start(e) {
        if (this.done || this.holding || (e.button !== undefined && e.button > 0)) return;
        if (e.repeat) return;
        this.holding = true; this.hint = false;
        this.t0 = performance.now() - this.progress * this.ms;
        if (reduceMotion) this.ms = 1000;
        const step = (t) => {
          if (!this.holding) return;
          this.progress = Math.min(1, (t - this.t0) / this.ms);
          if (this.progress >= 1) return this.confirm();
          this.raf = requestAnimationFrame(step);
        };
        this.raf = requestAnimationFrame(step);
        navigator.vibrate?.(10);
      },
      stop() {
        if (!this.holding || this.done) return;
        this.holding = false; cancelAnimationFrame(this.raf);
        // ease back to empty
        const from = this.progress, t0 = performance.now();
        const back = (t) => {
          if (this.holding) return;
          const k = Math.min(1, (t - t0) / 260);
          this.progress = from * (1 - k * (2 - k));
          if (k < 1) requestAnimationFrame(back);
        };
        requestAnimationFrame(back);
      },
      tapped() { if (!this.done && this.progress < 1) { this.hint = true; this.$refs.btn.classList.remove("nudge"); void this.$refs.btn.offsetWidth; this.$refs.btn.classList.add("nudge"); } },
      confirm() {
        this.holding = false; this.done = true; this.progress = 1;
        navigator.vibrate?.([20, 40, 30]);
        setTimeout(() => this.$root.submit(), 180);
      },
    }));

    // Filter bar: every control applies itself; on the purchase list the search is live.
    Alpine.data("filterBar", () => ({
      period: "", q: "", showFilters: false,
      init() { this.period = this.$root.dataset.period || "all"; this.q = this.$root.dataset.q || ""; },
      submit() { this.$nextTick(() => this.$root.requestSubmit()); },
      typing() { /* htmx sends the search after a short pause (hx-trigger) */ },
      clear() {
        if (!this.q) { this.$refs.q?.blur(); return; }
        this.q = ""; this.$refs.q.value = "";
        this.$root.requestSubmit(); this.$refs.q.focus();
      },
    }));

    // QR scanner (/scan/): live camera or a photo, then the unit's card prints out.
    let jsQRLoading = null;
    const loadJsQR = (src) => window.jsQR ? Promise.resolve(window.jsQR) : (jsQRLoading ||= new Promise((ok, fail) => {
      const s = document.createElement("script");
      s.src = src; s.onload = () => ok(window.jsQR); s.onerror = () => { jsQRLoading = null; fail(new Error("jsQR")); };
      document.head.appendChild(s);
    }));
    const wait = (ms) => new Promise((r) => setTimeout(r, ms));

    Alpine.data("scanner", () => ({
      mode: "upload", state: "idle", status: "", camError: "", camOn: false, preview: "", drag: false,
      receipt: false, manual: "", stream: null, timer: 0, detector: null, canvas: null, run: 0, lookupUrl: "", jsqrUrl: "",
      init() {
        this.lookupUrl = this.$el.dataset.lookup; this.jsqrUrl = this.$el.dataset.jsqr;
        // Phones and tablets scan live; laptops and PCs start with a photo upload.
        this.mode = matchMedia("(pointer: coarse)").matches ? "camera" : "upload";
        if ("BarcodeDetector" in window) {
          Promise.resolve(BarcodeDetector.getSupportedFormats?.() || ["qr_code"]).then((f) => {
            if (f.includes("qr_code")) this.detector = new BarcodeDetector({ formats: ["qr_code"] });
          }).catch(() => {});
        }
        this.onPaste = (e) => {
          const f = [...(e.clipboardData?.files || [])].find((x) => x.type.startsWith("image/"));
          if (f) { e.preventDefault(); this.setMode("upload"); this.readFile(f); }
        };
        document.addEventListener("paste", this.onPaste);
        this.onHide = () => { if (document.hidden) this.stopCamera(); else if (this.mode === "camera" && !this.receipt) this.startCamera(); };
        document.addEventListener("visibilitychange", this.onHide);
        if (this.mode === "camera") this.$nextTick(() => this.startCamera());
      },
      destroy() {
        this.stopCamera();
        document.removeEventListener("paste", this.onPaste);
        document.removeEventListener("visibilitychange", this.onHide);
        if (this.preview) URL.revokeObjectURL(this.preview);
      },
      setMode(m) {
        if (m === this.mode) return;
        this.mode = m; this.status = "";
        if (this.state === "error") this.state = "idle";
        if (m === "camera" && !this.receipt) this.startCamera(); else this.stopCamera();
      },

      // ---- camera
      async startCamera() {
        this.camError = "";
        if (this.stream) return;
        if (!window.isSecureContext || !navigator.mediaDevices?.getUserMedia) {
          this.camError = "The camera only works over a secure (https) connection. Upload a photo of the label instead.";
          return;
        }
        const run = ++this.run;
        try {
          const stream = await navigator.mediaDevices.getUserMedia({
            audio: false, video: { facingMode: { ideal: "environment" }, width: { ideal: 1280 }, height: { ideal: 720 } },
          });
          if (run !== this.run || this.mode !== "camera") { stream.getTracks().forEach((t) => t.stop()); return; }
          this.stream = stream;
          const v = this.$refs.video;
          v.srcObject = stream;
          await v.play();
          this.camOn = true; this.state = "scanning"; this.status = "Looking for a QR code…";
          this.tick();
        } catch (e) {
          this.camError = e.name === "NotAllowedError"
            ? "Camera access was blocked. Allow it from the address bar, or upload a photo of the label."
            : "No camera could be opened on this device. Upload a photo of the label instead.";
        }
      },
      stopCamera() {
        this.run++;
        clearTimeout(this.timer);
        this.stream?.getTracks().forEach((t) => t.stop());
        this.stream = null; this.camOn = false;
        if (this.state === "scanning") { this.state = "idle"; this.status = ""; }
      },
      async tick() {
        if (!this.stream || this.state !== "scanning") return;
        const v = this.$refs.video;
        if (v.readyState >= 2 && v.videoWidth) {
          const text = await this.decode(v, v.videoWidth, v.videoHeight, true);
          if (text && this.state === "scanning") { v.pause(); this.found(text); return; }
        }
        this.timer = setTimeout(() => this.tick(), 110);
      },

      // ---- decoding (built-in detector first, jsQR otherwise)
      async decode(src, w, h, live) {
        if (this.detector) {
          try { const r = await this.detector.detect(src); if (r[0]) return r[0].rawValue; if (live) return null; }
          catch (e) { this.detector = null; }
        }
        let jsQR;
        try { jsQR = await loadJsQR(this.jsqrUrl); } catch (e) { return null; }
        this.canvas ||= document.createElement("canvas");
        const ctx = this.canvas.getContext("2d", { willReadFrequently: true });
        // Photos from phones are large and the code may be small: try a few sizes.
        for (const size of live ? [720] : [1800, 1200, 800, 500]) {
          const k = Math.min(1, size / Math.max(w, h));
          const cw = Math.round(w * k), ch = Math.round(h * k);
          this.canvas.width = cw; this.canvas.height = ch;
          ctx.drawImage(src, 0, 0, cw, ch);
          const r = jsQR(ctx.getImageData(0, 0, cw, ch).data, cw, ch, { inversionAttempts: live ? "dontInvert" : "attemptBoth" });
          if (r?.data) return r.data;
        }
        return null;
      },

      // ---- photo
      pick(e) { const f = e.target.files?.[0]; if (f) this.readFile(f); e.target.value = ""; },
      drop(e) { this.drag = false; const f = [...(e.dataTransfer?.files || [])].find((x) => x.type.startsWith("image/")); if (f) this.readFile(f); else this.fail("That isn't an image. Drop a photo of the label."); },
      async readFile(file) {
        if (!file.type.startsWith("image/")) return this.fail("That isn't an image. Choose a photo of the label.");
        if (this.receipt) this.clearReceipt();
        if (this.preview) URL.revokeObjectURL(this.preview);
        this.preview = URL.createObjectURL(file);
        this.state = "decoding"; this.status = "Reading the photo…";
        let img;
        try { img = await createImageBitmap(file); }
        catch (e) { img = new Image(); img.src = this.preview; try { await img.decode(); } catch (err) { return this.fail("Couldn't open that image."); } }
        const w = img.width || img.naturalWidth, h = img.height || img.naturalHeight;
        // Let the sweep play at least once so a fast result still feels like a scan.
        const [text] = await Promise.all([this.decode(img, w, h, false), wait(reduceMotion ? 0 : 950)]);
        if (text) this.found(text);
        else this.fail("No QR code found in this photo. Try a closer, sharper, well-lit photo of the label.");
      },
      manualLookup() { const t = this.manual.trim(); if (t) { this.stopCamera(); this.found(t, true); } },

      // ---- result
      fail(msg) { this.state = "error"; this.status = msg; },
      async found(text, typed) {
        this.state = "found"; this.status = typed ? "Looking it up…" : "Label read. Looking it up…";
        if (!this.lookupUrl) { this.stopCamera(); return this.fail("Label read. Looking units up needs the live portal; this is a static preview."); }
        if (!typed) navigator.vibrate?.(35);
        let data;
        try {
          const res = await fetch(`${this.lookupUrl}?code=${encodeURIComponent(text)}`, {
            credentials: "same-origin", headers: { Accept: "application/json" },
          });
          data = await res.json();
        } catch (e) { data = { ok: false, message: "Couldn't reach the portal. Check the connection and try again." }; }
        if (!typed) this.stopCamera();
        if (!data.ok) {
          this.fail(data.message);
          if (this.mode === "camera" && !typed) setTimeout(() => { if (this.state === "error" && !this.receipt) this.startCamera(); }, 2200);
          return;
        }
        this.status = `Found ${data.code}.`;
        this.showReceipt(data.html);
      },
      showReceipt(html) {
        const out = this.$refs.out;
        out.innerHTML = html;
        this.receipt = false;
        requestAnimationFrame(() => {
          this.receipt = true; this.state = "done";
          // Phones: bring the card into view as it prints.
          if (matchMedia("(max-width: 900px)").matches) {
            setTimeout(() => out.closest(".printer").scrollIntoView({ behavior: reduceMotion ? "auto" : "smooth", block: "start" }), 250);
          }
          out.querySelectorAll("a[href]").forEach((a) => a.addEventListener("click", (ev) => {
            if (window.portalNavigate && document.querySelector("#content")) { ev.preventDefault(); window.portalNavigate(a.getAttribute("href")); }
          }));
        });
      },
      clearReceipt() { this.receipt = false; this.$refs.out.innerHTML = ""; },
      reset() {
        this.clearReceipt(); this.status = ""; this.state = "idle"; this.manual = "";
        if (this.preview) { URL.revokeObjectURL(this.preview); this.preview = ""; }
        if (this.mode === "camera") { this.$refs.video.play?.().catch(() => {}); this.startCamera(); }
        else this.$refs.file.click();
      },
    }));

    // Donut: hovering a legend row highlights its slice, and vice versa.
    Alpine.data("donut", () => ({
      hot: null,
      set(i) { this.hot = i; },
      clear() { this.hot = null; },
    }));
  });
})();
