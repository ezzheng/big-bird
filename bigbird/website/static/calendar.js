// My Setup's calendar (templates/changes.html calendar): one month at a time on a phone, two from 1024 px, with Earlier
// and Later month buttons (off at January and December, since the plan is one calendar year). Under "Availability" the
// birder chooses a mark (Busy, Extra outing or As usual). A tap marks one day, and a second tap with the same mark takes
// it off. A drag marks every day from the first to the one under the pointer, with mouse or touch; the day cells have
// touch-action: none, so a drag inside the grid never scrolls the page. The keyboard marks one day (Enter or Space).
// Marking a booked trip's day Busy shows the line under the months naming that trip (Save unbooks it), and the hidden
// calendar_unbook field lists the trips whose line shows, so the server knows the birder saw it. The marks live in hidden
// fields of My Setup's form (calendar_busy, calendar_free, calendar_unbook), so they are saved with it, the
// unsaved-changes bar sees them, and Discard puts them back.
(function () {
  var box = document.querySelector(".calendar");
  if (!box) return;
  var form = box.closest("form");
  var busyField = box.querySelector('input[name="calendar_busy"]');
  var freeField = box.querySelector('input[name="calendar_free"]');
  var unbookField = box.querySelector('input[name="calendar_unbook"]');
  var months = Array.prototype.slice.call(box.querySelectorAll(".cal-month"));
  var wide = window.matchMedia("(min-width: 1024px)");
  var first = 0;
  var words = { busy: "Busy", free: "Extra", usual: "" };
  var saved = { busy: busyField.value, free: freeField.value };

  function shown() { return wide.matches ? 2 : 1; }
  function show() {
    first = Math.max(0, Math.min(first, months.length - shown()));
    months.forEach(function (month, index) { month.classList.toggle("shown", index >= first && index < first + shown()); });
    box.querySelector(".cal-prev").disabled = first === 0;
    box.querySelector(".cal-next").disabled = first + shown() >= months.length;
  }
  box.querySelector(".cal-prev").addEventListener("click", function () { first -= 1; show(); });
  box.querySelector(".cal-next").addEventListener("click", function () { first += 1; show(); });
  wide.addEventListener("change", show);

  function mark() { var chosen = box.querySelector('input[name="calendar_mark"]:checked'); return chosen ? chosen.value : "busy"; }
  function days() { return Array.prototype.slice.call(box.querySelectorAll(".cal-day")); }

  // Mark one day
  function paint(button, state) {
    if (button.disabled) return;
    button.classList.remove("busy", "free", "usual");
    button.classList.add(state);
    button.dataset.state = state;
    button.querySelector(".cal-state").textContent = state === "usual" && button.classList.contains("on-trip") ? (button.dataset.tripShort || "Trip") : words[state];
    var label = button.getAttribute("aria-label").split(", ");
    label[1] = state === "usual" ? "as usual" : state;      // the state for screen readers, lower case
    button.setAttribute("aria-label", label.join(", "));
  }
  // Show the lines of the booked trips a busy day falls in, hide the others, and list them in the hidden field
  function unbooks(reveal) {
    var trips = [];
    days().forEach(function (button) {
      if (button.dataset.booked && button.dataset.state === "busy" && trips.indexOf(button.dataset.booked) === -1) trips.push(button.dataset.booked);
    });
    Array.prototype.forEach.call(box.querySelectorAll(".cal-unbook"), function (line) {
      var hidden = trips.indexOf(line.dataset.trip) === -1;
      var appears = line.hidden && !hidden;
      line.hidden = hidden;
      // bring a line that appears under the unsaved-changes bar into view
      if (appears && reveal) {
        var bar = document.querySelector(".save-bar");
        // where the bar's top will be once it slides in (forms.js), fixed at the foot of the window
        var limit = window.innerHeight - (bar ? bar.offsetHeight + (parseFloat(getComputedStyle(bar).bottom) || 0) : 0);
        var below = line.getBoundingClientRect().bottom + 12 - limit;
        if (below > 0) window.scrollBy({ top: below, behavior: "smooth" });
      }
    });
    if (unbookField) unbookField.value = trips.join(",");
  }
  function store() {
    var busy = [], free = [];
    days().forEach(function (button) {
      if (button.dataset.state === "busy") busy.push(button.dataset.day);
      if (button.dataset.state === "free") free.push(button.dataset.day);
    });
    busyField.value = busy.join(",");
    freeField.value = free.join(",");
    unbooks(true);
    busyField.dispatchEvent(new Event("change", { bubbles: true }));
  }
  function load(values) {
    var busy = values.busy ? values.busy.split(",") : [], free = values.free ? values.free.split(",") : [];
    days().forEach(function (button) {
      var day = button.dataset.day;
      paint(button, busy.indexOf(day) !== -1 ? "busy" : free.indexOf(day) !== -1 ? "free" : "usual");
    });
    busyField.value = values.busy;
    freeField.value = values.free;
    unbooks();
  }

  // Tap and drag (pointer events). drag: {start (the first day), state (the mark the run takes), was ({day: state} before
  // the drag, so a day the run passed and left goes back), last (the day under the pointer), id (the pointer)}
  var drag = null;
  function dayAt(x, y) {
    var under = document.elementFromPoint(x, y);
    var button = under && under.closest ? under.closest(".cal-day") : null;
    return button && box.contains(button) && !button.disabled ? button : null;
  }
  function spread(end) {
    var a = drag.start.dataset.day, b = end.dataset.day;
    if (a > b) { var swap = a; a = b; b = swap; }
    days().forEach(function (button) {
      var day = button.dataset.day;
      if (button.disabled) return;
      var state = day >= a && day <= b ? drag.state : drag.was[day];
      if (button.dataset.state !== state) paint(button, state);
    });
  }
  box.addEventListener("pointerdown", function (event) {
    var button = event.target.closest(".cal-day");
    if (!button || button.disabled || (event.pointerType === "mouse" && event.button !== 0)) return;
    var was = {};
    days().forEach(function (day) { was[day.dataset.day] = day.dataset.state; });
    // a tap with the mark the day already has takes it off; a run takes the first day's new state
    drag = { start: button, state: button.dataset.state === mark() ? "usual" : mark(), was: was, last: button, id: event.pointerId };
    paint(button, drag.state);
    if (button.hasPointerCapture && button.hasPointerCapture(event.pointerId)) button.releasePointerCapture(event.pointerId);
    event.preventDefault();          // no text selection while dragging with a mouse
  });
  box.addEventListener("pointermove", function (event) {
    if (drag === null || event.pointerId !== drag.id) return;
    var button = dayAt(event.clientX, event.clientY);
    if (button && button !== drag.last) { drag.last = button; spread(button); }
  });
  function end(event) {
    if (drag === null || event.pointerId !== drag.id) return;
    drag = null;
    store();
  }
  document.addEventListener("pointerup", end);
  document.addEventListener("pointercancel", end);
  box.addEventListener("click", function (event) {
    var button = event.target.closest(".cal-day");
    if (!button || button.disabled || event.detail !== 0) return;      // a pointer's click: pointerdown already marked it
    paint(button, button.dataset.state === mark() ? "usual" : mark());   // the keyboard: one day
    store();
  });
  // Discard (on the unsaved-changes bar) puts the marks back as saved; forms.js leaves hidden fields alone
  if (form && form.discard) {
    var discard = form.discard;
    form.discard = function () { discard.apply(form, arguments); load(saved); };
  }
  unbooks();
  show();
})();
