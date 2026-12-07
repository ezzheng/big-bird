// Keeps the page still while things open, close and save. Progressive enhancement only: without it every part opens at
// once and every link and form works.
// 1. Opening and closing: every <details> opens and closes the same way, animating its height and the opacity of what it
//    holds over 180 ms plus 1 ms per 10 px (at most 360 ms) on a decelerate curve, and at once under
//    prefers-reduced-motion. The Web Animations API runs in Chrome and Safari alike; ::details-content does not.
// 2. Choosing a bird or a day on Alerts: a link marked "swap" replaces only the chase card (and marks the chosen row)
//    without loading the page. The tapped row tints at once; when the card arrives it grows open under that row with the
//    same motion, and the arrow turns with it. Clicking the open row closes it. Choosing a different bird takes the open
//    card down at the click, so the previous bird can't flash under the next row. The tapped row stays where it was,
//    unless the open card was taller than the page can scroll; then the row is placed just under the band. A day link
//    only replaces the card. A late answer for an earlier tap is ignored. While the week is still being planned after
//    the site starts, the card's place says "Planning…" until the plan is made, rather than loading the page.
// 3. A save keeps the place: a form marked "keep-place" remembers the scroll position when it is sent, and the page that
//    comes back scrolls there.
// 4. The on-screen keyboard: on a touch screen, while a text field or a select has focus, the fixed bars (the phone's tab
//    bar, the unsaved-changes bar) step aside so they never cover the field.
(function () {
  var DURATION = 180;
  var reduced = window.matchMedia("(prefers-reduced-motion: reduce)");

  // 1: Open (opening true) or close one <details>, animated. Its height goes from where it is now (it may be part way
  // through an earlier animation) to its open or closed height, and its contents fade in or out. A closing part stays
  // open until the animation ends, so its contents are seen leaving; it is marked "closing" at once, so its chevron turns
  // back with the click (style.css). The time grows with the distance, 180 ms plus 1 ms per 10 px up to 360 ms (600 px
  // takes 240 ms), because at one fixed time a tall form seemed to jump open.
  // A closing part never pulls the view up. When a part near the foot of the page closes, the page can get shorter than
  // the place being read, and the browser would then move the view up. So the body gets a minimum height at a close that
  // reaches the bottom of the view; it shrinks back as the birder scrolls up.
  var body = document.body;
  function keepTheView() {
    var top = body.getBoundingClientRect().top + window.scrollY;
    var needed = window.scrollY + window.innerHeight - top;
    var current = parseFloat(body.style.minHeight) || 0;
    body.style.minHeight = Math.max(current, needed) + "px";
  }
  window.addEventListener("scroll", function () {
    if (!body.style.minHeight) return;
    var top = body.getBoundingClientRect().top + window.scrollY;
    var needed = window.scrollY + window.innerHeight - top;
    if (needed < parseFloat(body.style.minHeight)) body.style.minHeight = needed + "px";
  }, { passive: true });

  // The row's summary stays where it was. With the summary above the view, the browser's scroll anchoring holds on to a
  // part below the row and scrolls the page when the row's height changes. So while a part opens or closes, anchoring is
  // off for the page (overflow-anchor: none on the root) and the summary is put back if anything still moved it.
  var holding = 0;
  function hold(details) {
    if (details.holding) return;
    details.holding = true;
    holding += 1;
    document.documentElement.style.overflowAnchor = "none";
  }
  function release(details, summary, summaryTop) {
    if (summary && summaryTop !== null) {
      var shift = summary.getBoundingClientRect().top - summaryTop;
      if (Math.abs(shift) > 1) window.scrollBy(0, shift);
    }
    if (!details.holding) return;
    details.holding = false;
    holding -= 1;
    if (holding <= 0) { holding = 0; document.documentElement.style.overflowAnchor = ""; }
  }

  function openOrClose(details, opening) {
    if (!opening) keepTheView();
    var summary = details.querySelector(":scope > summary");
    var summaryTop = summary ? summary.getBoundingClientRect().top : null;
    hold(details);
    details.wanted = opening;
    var from = details.getBoundingClientRect().height;
    if (details.animation) details.animation.cancel();
    details.animation = null;
    // a fade still running from the last click (fill "forwards" holds it at opacity 0) would hide the contents after
    // this one finished, so cancel it first
    Array.prototype.forEach.call(details.children, function (part) {
      part.getAnimations().forEach(function (fade) { fade.cancel(); });
    });
    details.classList.toggle("closing", !opening);
    if (reduced.matches) { details.open = opening; details.classList.remove("closing"); release(details, summary, summaryTop); return; }
    details.open = false;
    var closedHeight = details.getBoundingClientRect().height;
    details.open = true;
    var openHeight = details.getBoundingClientRect().height;
    var to = opening ? openHeight : closedHeight;
    var duration = Math.min(DURATION + Math.abs(to - from) / 10, 2 * DURATION);
    var easing = "cubic-bezier(0.2, 0, 0, 1)";
    details.style.overflow = "clip";
    var animation = details.animate({ height: [from + "px", to + "px"] }, { duration: duration, easing: easing });
    Array.prototype.forEach.call(details.children, function (part) {
      if (part.tagName !== "SUMMARY") {
        part.animate({ opacity: opening ? [0, 1] : [1, 0] }, { duration: duration * 0.8, easing: "ease-out", fill: opening ? "none" : "forwards" });
      }
    });
    details.animation = animation;
    animation.onfinish = function () {
      if (details.animation !== animation) return;   // a newer click owns the section now
      details.animation = null;
      details.style.overflow = "";
      details.classList.remove("closing");
      if (!opening) {
        details.open = false;
        Array.prototype.forEach.call(details.children, function (part) {
          part.getAnimations().forEach(function (fade) { fade.cancel(); });
        });
      }
      release(details, summary, summaryTop);
    };
  }

  document.addEventListener("click", function (event) {
    var summary = event.target.closest("summary");
    if (!summary || summary.parentElement.tagName !== "DETAILS" || summary.closest(".maplibregl-map")) return;   // the map's own credit opens its own way
    event.preventDefault();
    var details = summary.parentElement;
    var isOpen = details.animation ? details.wanted : details.open;
    openOrClose(details, !isOpen);
  });

  // 2: A page of the site as a document
  function page(address) {
    return fetch(address).then(function (response) { return response.text(); })
      .then(function (html) { return new DOMParser().parseFromString(html, "text/html"); });
  }

  // The open card sits under its row (the list entry that holds the link)
  function underItsRow(card) {
    if (!card) return;
    var row = document.querySelector("a.alert-row.selected");
    var entry = row && row.closest(".alert-entry");
    if (entry && card.parentElement !== entry) entry.appendChild(card);
  }

  // The answer the birder is waiting for. A tap starts a new one; an answer for an earlier tap is dropped, so a slow
  // first bird can't replace the second.
  var cardRequest = 0;
  var EASING = "cubic-bezier(0.2, 0, 0, 1)";

  // How long a card's height takes, as for a disclosure: 180 ms, plus 1 ms per 10 px, at most 360
  function cardDuration(distance) {
    return Math.min(DURATION + Math.abs(distance) / 10, 2 * DURATION);
  }

  // Drop any height animation and the styles it left, so the next open starts from the card itself
  function stopCard(card) {
    if (!card) return;
    if (card.animation) { card.animation.cancel(); card.animation = null; }
    card.style.height = "";
    card.style.overflow = "";
    card.style.opacity = "";
    card.style.marginTop = "";
    card.style.marginBottom = "";
  }

  // Grow or shrink the card; from and to are heights in px. "open" fades the card in and brings its margins with it
  // (4 px above, 16 px below), so the rows below aren't shoved down before the card has any height. "close" fades it out
  // and hides it when the shrink ends. "resize" (a day change) only changes the height, so the card doesn't blink. Both
  // writes happen before the next paint, so a card never flashes at its full height.
  function moveCard(card, from, to, mode, afterwards) {
    stopCard(card);
    if (reduced.matches || Math.abs(to - from) < 1) {
      if (afterwards) afterwards();
      return;
    }
    card.style.overflow = "clip";
    card.style.height = from + "px";
    var frames = { height: [from + "px", to + "px"] };
    if (mode === "open") {
      frames.opacity = [0, 1];
      frames.marginTop = ["0px", "4px"];
      frames.marginBottom = ["0px", "16px"];
    } else if (mode === "close") {
      frames.opacity = [1, 0];
      frames.marginTop = ["4px", "0px"];
      frames.marginBottom = ["16px", "0px"];
    }
    var animation = card.animate(frames, { duration: cardDuration(to - from), easing: EASING, fill: "forwards" });
    card.animation = animation;
    animation.onfinish = function () {
      if (card.animation !== animation) return;
      if (afterwards) afterwards();   // hide a closed card before the animation is dropped
      stopCard(card);
    };
  }

  // The card's open height, measured with its height free. moveCard sets the starting height in the same turn, before
  // the next paint.
  function openHeight(card) {
    card.style.height = "auto";
    return card.getBoundingClientRect().height;
  }

  // Mark one row as the open card's row (or none)
  function markRow(chosenRow) {
    Array.prototype.forEach.call(document.querySelectorAll("a.alert-row"), function (row) {
      var chosen = row === chosenRow;
      row.classList.toggle("selected", chosen);
      row.classList.remove("waiting");
      if (chosen) row.setAttribute("aria-current", "true"); else row.removeAttribute("aria-current");
    });
  }

  // The tapped row while its card is on the way: tinted, arrow still down. The arrow turns when the card starts to grow,
  // so it doesn't flip and then wait.
  function waitOn(row) {
    Array.prototype.forEach.call(document.querySelectorAll("a.alert-row"), function (one) {
      var chosen = one === row;
      one.classList.toggle("waiting", chosen);
      if (!chosen) {
        one.classList.remove("selected");
        one.removeAttribute("aria-current");
      }
    });
  }

  // Close the open card: it stays in the page, hidden; the row is no longer marked, and the address drops the bird, so a
  // reload stays closed. An answer already on its way is ignored.
  function collapseCard(remember) {
    cardRequest += 1;
    var card = document.querySelector(".chase");
    markRow(null);
    if (card && !card.hidden) {
      var from = card.getBoundingClientRect().height;
      moveCard(card, from, 0, "close", function () { card.hidden = true; card.innerHTML = ""; });
    } else if (card) {
      card.hidden = true;
    }
    if (!remember) return;
    var url = new URL(window.location.href);
    url.searchParams.delete("alert");
    url.searchParams.delete("day");
    history.pushState({ card: false }, "", url.pathname + url.search);
  }

  // Take the open card down and keep the tapped row still. The card sits above the next rows, so removing it would throw
  // the tapped row up the screen; the row is measured before the card is hidden and put back after. When the card is
  // taller than the page can scroll, the row is placed just under the band instead. The card is emptied first, so its
  // text can't show up under the new row.
  function holdRow(row) {
    var card = document.querySelector(".chase");
    if (!card) return;
    var held = row.getBoundingClientRect().top;
    stopCard(card);
    card.hidden = true;
    card.innerHTML = "";
    var entry = row.closest(".alert-entry");
    if (entry && card.parentElement !== entry) entry.appendChild(card);
    waitOn(row);
    var shift = row.getBoundingClientRect().top - held;
    if (Math.abs(shift) > 1) window.scrollBy(0, shift);
    var top = row.getBoundingClientRect().top;
    if (Math.abs(top - held) > 1) {
      var band = document.querySelector(".band").getBoundingClientRect().bottom;
      window.scrollTo(0, Math.max(0, window.scrollY + top - band - 8));
    }
  }

  // Show the chase card of this address in place of the one shown (push: add it to the history; keepPlace: a day link,
  // so the card stays put; row: the bird just tapped). Right after the site starts the answer may be "Planning your
  // week": the card's place then says "Planning…" (aria-busy while it waits), and the plan is asked for (?plan=1 builds
  // it) before the card is swapped in. Never a page load.
  function showCard(address, push, keepPlace, row) {
    var request = cardRequest += 1;
    if (row) holdRow(row);
    else if (!keepPlace) {                 // back/forward: the card on screen is the previous bird
      var open = document.querySelector(".chase");
      if (open) { open.hidden = true; open.innerHTML = ""; }
    }
    var shown = document.querySelector(".chase");
    if (!shown) { window.location.href = address; return; }
    if (keepPlace) shown.hidden = false;
    shown.setAttribute("aria-busy", "true");
    page(address).then(function (fresh) {
      if (request !== cardRequest) return null;
      shown = document.querySelector(".chase");
      if (fresh.querySelector(".chase") || !fresh.querySelector('meta[http-equiv="refresh"]')) return fresh;
      shown.hidden = false;
      var height = shown.getBoundingClientRect().height;
      if (height > 0) shown.style.minHeight = height + "px";
      shown.innerHTML = "";
      var note = document.createElement("p");
      note.className = "small";
      note.textContent = shown.dataset.planning;
      shown.appendChild(note);
      return page(address + (address.indexOf("?") < 0 ? "?" : "&") + "plan=1");
    }).then(function (fresh) {
      if (request !== cardRequest || !fresh) return;
      var card = fresh.querySelector(".chase");
      shown = document.querySelector(".chase");
      if (!card || !shown) { window.location.href = address; return; }   // a problem page: show it
      if (card.hasAttribute("hidden")) { collapseCard(false); return; }
      var from = keepPlace && !shown.hidden ? shown.getBoundingClientRect().height : 0;
      stopCard(shown);
      shown.replaceWith(card);
      card.hidden = false;
      var to = openHeight(card);
      moveCard(card, from, to, from === 0 ? "open" : "resize", null);
      var rows = document.querySelectorAll("a.alert-row"), freshRows = fresh.querySelectorAll("a.alert-row");
      Array.prototype.forEach.call(rows, function (one, number) {
        var chosen = freshRows[number] && freshRows[number].classList.contains("selected");
        one.classList.toggle("selected", Boolean(chosen));
        one.classList.remove("waiting");
        if (chosen) one.setAttribute("aria-current", "true"); else one.removeAttribute("aria-current");
      });
      underItsRow(card);
      if (push) history.pushState({ card: true }, "", address);
      if (keepPlace) return;
      // the row comes back under the band when the card would open off the screen. A long move is instant, since
      // smoothing it swept the previous card across the screen.
      var band = document.querySelector(".band").getBoundingClientRect().bottom;
      var selected = document.querySelector("a.alert-row.selected");
      var top = (selected || card).getBoundingClientRect().top;
      var cardTop = card.getBoundingClientRect().top;
      if (top < band || cardTop > window.innerHeight - 160) {
        var distance = top - band - 8;
        window.scrollTo({ top: window.scrollY + distance, behavior: reduced.matches || Math.abs(distance) > 160 ? "auto" : "smooth" });
      }
    }).catch(function () { if (request === cardRequest) window.location.href = address; });
  }

  document.addEventListener("click", function (event) {
    var link = event.target.closest("a.swap");
    if (!link || event.button !== 0 || event.metaKey || event.ctrlKey || event.shiftKey || event.altKey) return;
    event.preventDefault();
    var row = link.classList.contains("alert-row") ? link : null;
    if (row && row.classList.contains("selected")) { collapseCard(true); return; }
    showCard(link.href, true, !row, row);   // a day link (no row): the card stays where it is
  });
  window.addEventListener("popstate", function () {
    if (document.querySelector(".chase")) showCard(window.location.href, false, false, null);
  });
  underItsRow(document.querySelector(".chase"));

  // 4: While a field has focus on a touch screen the keyboard is up (CSS hides the fixed bars then)
  var touch = window.matchMedia("(pointer: coarse)");
  var typing = "input:not([type=checkbox]):not([type=radio]):not([type=button]), select, textarea";
  document.addEventListener("focusin", function (event) {
    if (touch.matches && event.target.matches(typing)) document.documentElement.classList.add("keyboard");
  });
  document.addEventListener("focusout", function () { document.documentElement.classList.remove("keyboard"); });

  // 3: Keep the place across a save (sessionStorage: this tab only, for 30 seconds)
  var KEY = "bigbird-place";
  document.querySelectorAll("form.keep-place").forEach(function (form) {
    form.addEventListener("submit", function () {
      try {
        sessionStorage.setItem(KEY, JSON.stringify({ path: window.location.pathname, y: window.scrollY, time: Date.now() }));
      } catch (error) { /* not kept: the page opens at the top */ }
    });
  });
  try {
    var place = JSON.parse(sessionStorage.getItem(KEY));
    sessionStorage.removeItem(KEY);
    if (place && place.path === window.location.pathname && Date.now() - place.time < 30000) {
      window.scrollTo(0, place.y);
    }
  } catch (error) { /* nothing kept */ }
})();
