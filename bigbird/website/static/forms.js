// The forms. Progressive enhancement only: every form works without it, with the full lists.
// 1. The pickers' filter: typing in a filter box sends /find the names the picker shows (the forgiving search of
//    bigbird/situation.py: case, punctuation, word order, small typos, 4-letter codes) and shows only the names it
//    returns. The list keeps its height, so nothing below it moves.
// 2. The count: "13 species" ticked, kept up to date.
// 3. Unsaved changes: a quiet "Unsaved changes" beside Save while a form has edits, and the browser asks before leaving
//    the page (beforeunload). Saving clears it.
// 4. The alert form and Today show the hotspot list or the place fields; a trip's "already taken" hotspots show under Yes.
// 5. The "i" buttons: a tap opens the explanation (a phone has no hover), a tap anywhere else or Escape closes it, and it
//    is kept inside the screen. A chase card is swapped in later, so the buttons are found when they are used.
// 6. A new home's road times: while they are fetched the plan is the estimate. This asks /road-times until they are
//    saved, then reloads the page, which plans again with them.
(function () {
  // Run fn only after ms milliseconds without a new call (one request per pause in typing)
  function debounce(fn, ms) {
    var timer = null;
    return function () { clearTimeout(timer); timer = setTimeout(fn, ms); };
  }

  // 1 and 2: every picker
  document.querySelectorAll(".picker").forEach(function (picker) {
    var filter = picker.querySelector(".pick-filter");
    var list = picker.querySelector(".pick-list");
    var none = picker.querySelector(".pick-none");
    var count = picker.querySelector(".pick-count");
    var items = Array.prototype.slice.call(picker.querySelectorAll(".pick"));
    var groups = Array.prototype.slice.call(picker.querySelectorAll(".pick-group"));
    var shownNames = items.map(function (item) { return item.dataset.name; });
    var asked = 0;

    // Show only these names (null: all), and a line when nothing matches
    function show(names, suggestions, query) {
      var allowed = names === null ? null : new Set(names);
      items.forEach(function (item) { item.hidden = allowed !== null && !allowed.has(item.dataset.name); });
      groups.forEach(function (group) {
        group.hidden = !Array.prototype.some.call(group.querySelectorAll(".pick"), function (item) { return !item.hidden; });
      });
      none.hidden = !(allowed !== null && allowed.size === 0);
      none.textContent = "";
      if (!none.hidden) {
        none.appendChild(document.createTextNode(picker.dataset.none.replace("{query}", query)));
        if (suggestions.length > 0) none.appendChild(document.createTextNode(" " + picker.dataset.suggest));
        suggestions.forEach(function (name) {
          var button = document.createElement("button");
          button.type = "button";
          button.className = "btn quiet";
          button.textContent = name;
          button.addEventListener("click", function () { filter.value = name; filter.dispatchEvent(new Event("input")); });
          none.appendChild(document.createTextNode(" "));
          none.appendChild(button);
        });
      }
      list.scrollTop = 0;
    }

    if (filter) {
      filter.addEventListener("input", debounce(function () {
        var query = filter.value.trim();
        if (query === "") { show(null, [], ""); return; }
        var number = ++asked;
        // the names this picker shows go with the query, so the filter searches exactly them (a trip's birds and
        // hotspots, the ABA Area checklist) rather than the home area's own list
        fetch("/find", { method: "POST", headers: { "Content-Type": "application/json" },
                         body: JSON.stringify({ list: picker.dataset.source, q: query, names: shownNames }) })
          .then(function (response) { return response.json(); })
          .then(function (found) { if (number === asked) show(found.names, found.suggestions, query); })
          .catch(function () { show(null, [], ""); });
      }, 120));
      // Enter in the filter box filters; it never sends the form
      filter.addEventListener("keydown", function (event) { if (event.key === "Enter") event.preventDefault(); });
    }
    if (count) {
      picker.addEventListener("change", function () {
        var ticked = picker.querySelectorAll("input:checked").length;
        count.textContent = (ticked === 1 ? picker.dataset.one : picker.dataset.many).replace("{n}", ticked);
      });
    }
  });

  // 3: Unsaved changes: the quiet line beside Save, and the bar fixed to the bottom of the screen (base.html) with the
  // form's own button and Discard, so a Save at the end of a long page isn't forgotten. The bar overlays the page (which
  // keeps room for it below its last field) and slides in and out. It compares rather than counts: an edit undone puts
  // the form back as saved, and the line and the bar go. The demo birder's form starts "dirty" and is unsaved until Save.
  var unsaved = null;
  var bar = document.querySelector(".save-bar");
  window.addEventListener("beforeunload", function (event) {
    if (unsaved !== null) { event.preventDefault(); event.returnValue = ""; }
  });
  function showBar(form) {
    unsaved = form;
    if (!bar) return;
    if (form) bar.querySelector("[data-save]").textContent = form.querySelector(".save-row button[type=submit]").textContent;
    bar.classList.toggle("shown", form !== null);
    bar.setAttribute("aria-hidden", form === null ? "true" : "false");
  }
  // What a form would send, as one string (a chosen file left out; the filter boxes have no name, so they are never in
  // it): two equal strings mean the same form
  function contents(form) {
    return JSON.stringify(Array.from(new FormData(form)).filter(function (pair) { return !(pair[1] instanceof File); }));
  }
  var saving = Array.prototype.slice.call(document.querySelectorAll("form.saving"));
  saving.forEach(function (form) {
    var state = form.querySelector(".save-state");
    var quiet = false;   // while Discard puts the form back, its changes are not edits
    function mark(event) {
      if (quiet || event.target.classList.contains("pick-filter")) return;
      form.edited = true;
      if (!form.classList.contains("dirty") && contents(form) === form.saved) {   // back as it was saved
        if (state) state.textContent = state.dataset.saved;
        if (unsaved === form) showBar(null);
        return;
      }
      if (state) state.textContent = bar ? bar.dataset.unsaved : "Unsaved changes";
      showBar(form);
    }
    if (form.classList.contains("dirty")) showBar(form);
    form.addEventListener("input", mark);
    form.addEventListener("change", mark);
    form.addEventListener("submit", function () { unsaved = null; });
    // Put every field back to the saved snapshot. form.reset() restores a field's first value, but a map tap sets the
    // latitude from script, and on a phone that reset stopped at the previous tap. A file can't be put back, so a chosen
    // file is cleared. Hidden fields are not edits.
    form.discard = function () {
      var pairs = {};
      JSON.parse(form.saved).forEach(function (pair) { (pairs[pair[0]] = pairs[pair[0]] || []).push(pair[1]); });
      quiet = true;
      form.restoring = true;
      Array.prototype.forEach.call(form.elements, function (field) {
        if (!field.name || field.type === "submit" || field.type === "button" || field.type === "hidden") return;
        if (field.type === "file") { field.value = ""; return; }
        var values = pairs[field.name] || [];
        if (field.type === "checkbox" || field.type === "radio") field.checked = values.indexOf(field.value) !== -1;
        else field.value = values.length ? values[0] : "";
      });
      // the parts that follow a field: the map pin, "At a hotspot", this week's days
      form.querySelectorAll("input, select, textarea").forEach(function (field) {
        if (field.classList.contains("pick-filter") || field.type === "hidden" || field.type === "file") return;
        field.dispatchEvent(new Event("change", { bubbles: true }));
      });
      form.restoring = false;
      quiet = false;
      if (state) state.textContent = state.dataset.saved;
      showBar(null);
    };
  });
  if (bar) {
    bar.querySelector("[data-save]").addEventListener("click", function () {
      if (unsaved) unsaved.requestSubmit(unsaved.querySelector(".save-row button[type=submit]"));
    });
    bar.querySelector("[data-discard]").addEventListener("click", function () { if (unsaved) unsaved.discard(); });
  }

  // 4: "At a hotspot" or "Somewhere else" (the alert form's Where, Today's You are at): the hotspot list, or the place
  // fields, of the same form
  function showWhere(place) {
    place.form.querySelectorAll(".where-hotspot").forEach(function (part) { part.hidden = place.checked; });
    place.form.querySelectorAll(".where-place").forEach(function (part) { part.hidden = !place.checked; });
    document.dispatchEvent(new Event("bigbird-shown"));
  }
  document.querySelectorAll('input[name="where"][value="place"], input[name="at_where"][value="place"]').forEach(function (place) {
    place.form.querySelectorAll('input[name="' + place.name + '"]').forEach(function (radio) {
      radio.addEventListener("change", function () { showWhere(place); });
    });
    showWhere(place);
  });

  // 4b: A trip under way's "Have you already taken one of this trip's outings?" (the trip page): its hotspots show only
  // under Yes, so a hotspot can never be ticked while No is chosen (No saves no hotspot)
  document.querySelectorAll(".taken-places").forEach(function (places) {
    var form = places.closest("form");
    function show() {
      places.hidden = !form.querySelector('input[name="done_any"][value="yes"]').checked;
      document.dispatchEvent(new Event("bigbird-shown"));
    }
    form.querySelectorAll('input[name="done_any"]').forEach(function (radio) { radio.addEventListener("change", show); });
    show();
  });

  // 5: The "i" buttons. The explanation starts at the button's left edge; when that would run past the screen's right
  // edge (16 px margin), it moves left by the difference, but never past the left edge. It opens below its button, or
  // above it when below would cover a control (a choice, a field, a button, a link) and above covers fewer and stays on
  // the screen. Where both ways cover a control, an open tip takes the next tap and closes, so a tap never reaches a
  // control the birder couldn't see.
  var CONTROLS = "input, select, textarea, button, a[href], label, summary";
  function infos() {
    return Array.prototype.slice.call(document.querySelectorAll(".info"));
  }
  // How many controls a box lies over (not the "i" itself, nor the label or legend it sits in)
  function controlsUnder(info, box) {
    var count = 0;
    document.querySelectorAll(CONTROLS).forEach(function (control) {
      if (info.contains(control) || control.contains(info)) return;
      var r = control.getBoundingClientRect();
      if (r.width > 0 && r.height > 0 && r.left < box.right && r.right > box.left && r.top < box.bottom && r.bottom > box.top) count++;
    });
    return count;
  }
  function placeTip(info) {
    var tip = info.querySelector(".info-tip");
    info.classList.remove("above");
    tip.style.left = "0px";
    var box = tip.getBoundingClientRect();
    if (box.width === 0) return;   // not shown
    var over = box.right - (document.documentElement.clientWidth - 16);
    if (over > 0) tip.style.left = -Math.min(over, box.left - 16) + "px";
    box = tip.getBoundingClientRect();
    var below = controlsUnder(info, box);
    if (below === 0) return;
    info.classList.add("above");
    var up = tip.getBoundingClientRect();
    if (up.top < 0 || controlsUnder(info, up) >= below) info.classList.remove("above");
  }
  function setOpen(info, open) {
    info.classList.toggle("open", open);
    info.querySelector(".info-btn").setAttribute("aria-expanded", open ? "true" : "false");
    if (open) placeTip(info);
  }
  document.addEventListener("click", function (event) {
    var button = event.target.closest ? event.target.closest(".info-btn") : null;
    if (button) {
      event.preventDefault();   // inside a label or legend: never ticks a choice
      var info = button.parentNode;
      var open = !info.classList.contains("open");
      info.classList.remove("shut");
      infos().forEach(function (other) { if (other !== info) setOpen(other, false); });
      setOpen(info, open);
      return;
    }
    // a tap on an open tip closes it (the tip covers what is under it, so the tap is the tip's); a tap anywhere else
    // closes every tip and reaches its control
    var tip = event.target.closest ? event.target.closest(".info-tip") : null;
    if (tip) event.preventDefault();
    infos().forEach(function (info) { if (tip || !info.contains(event.target)) setOpen(info, false); });
  });
  // Escape shuts a tip shown by its button's focus too (CSS :focus-visible shows it), until the focus moves on
  document.addEventListener("focusout", function (event) {
    var info = event.target.closest ? event.target.closest(".info") : null;
    if (info) info.classList.remove("shut");
  });
  document.addEventListener("mouseover", function (event) {
    var info = event.target.closest ? event.target.closest(".info") : null;
    if (info) placeTip(info);
  });
  document.addEventListener("focusin", function (event) {
    var button = event.target.closest ? event.target.closest(".info-btn") : null;
    if (button) placeTip(button.parentNode);
  });
  document.addEventListener("keydown", function (event) {
    if (event.key === "Escape") infos().forEach(function (info) {
      if (info.contains(document.activeElement)) info.classList.add("shut");
      setOpen(info, false);
    });
  });

  // 5b: Where you bird (My Setup): "Home area and trips" shows the trip options, and "The states and provinces I pick"
  // shows their boxes; a text with data-home and data-trips (the money's label and purpose) says the one for the choice
  // ticked. The server shows the same from the saved values without scripts.
  var where = document.querySelector(".where-choice");
  var tripOptions = document.querySelector(".trip-options");
  if (where && tripOptions) {
    var regionPick = tripOptions.querySelector(".region-pick");
    var showTrips = function () {
      var trips = where.querySelector('input[value="trips"]');
      tripOptions.hidden = !(trips && trips.checked);
      document.querySelectorAll("[data-home][data-trips]").forEach(function (text) {
        text.textContent = trips && trips.checked ? text.dataset.trips : text.dataset.home;
      });
      var pick = tripOptions.querySelector('input[name="trip_regions_mode"][value="pick"]');
      if (regionPick) regionPick.hidden = !(pick && pick.checked);
    };
    where.addEventListener("change", showTrips);
    tripOptions.addEventListener("change", showTrips);
  }

  // 6: A new home. Ask until the road times are saved, then reload. A failure keeps the estimate and says so. Without
  // this script the estimate stays until the next visit.
  var notice = document.querySelector("[data-road-times='working']");
  if (notice) {
    function look() {
      fetch("/road-times").then(function (response) { return response.json(); }).then(function (status) {
        if (status.state === "ready") window.location.reload();
        else if (status.state === "failed") {
          notice.hidden = false;
          notice.className = "small road-times";
          notice.textContent = notice.dataset.failed;
        }
        else setTimeout(look, 3000);
      }).catch(function () { setTimeout(look, 3000); });
    }
    setTimeout(look, 3000);
  }

  // The forms as saved (section 3 compares with them): taken now, once every part above has set itself up, and again
  // when the page has loaded (the map sets the home's fields once it draws), unless the birder has already edited it
  saving.forEach(function (form) { form.saved = contents(form); });
  window.addEventListener("load", function () {
    saving.forEach(function (form) { if (!form.edited) form.saved = contents(form); });
  });
})();

// The line after a change (changes.html change_line): Close takes its bar away, and the address loses its note, so a
// reload or Back doesn't show it again
document.addEventListener('click', function (event) {
  var button = event.target.closest && event.target.closest('[data-close-change]');
  if (!button) return;
  var bar = button.closest('.change-bar');
  if (bar) bar.hidden = true;
  try {
    var url = new URL(location.href);
    url.searchParams.delete('note');      // the line shows only with it (changes.py change_note)
    history.replaceState(history.state, '', url.pathname + url.search + url.hash);
  } catch (error) { /* an old browser keeps the address as it is */ }
});
