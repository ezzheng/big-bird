// The maps.
// MapLibre GL JS (self-hosted in static/maplibre/) with OpenFreeMap tiles (free, no key, no account;
// attribution shown): "positron" in light mode, "dark" in dark mode. The maps are the only part of the
// site that needs the internet: without it the reserved box says so and every page still works (the
// pickers are lists; home and an alert's place can be typed as latitude and longitude).
//   drawMap(id, data, options)   the route map of This week and Today:
//       data {"home": [lat, lon], "start": {"name", "at"} (optional), "outings": [[{"label", "name", "at"}, ...], ...],
//             "hotspots": [[name, lat, lon], ...] (optional: Today, a click on one chooses "You are at")}
//       and links the page's numbered stop rows to their pins (linkStops); where you are is a "You" pin
//   pickHome(...)                My setup: click to set the home, drag to adjust, "Use my location"
//   pickPoint(...)               an alert away from a hotspot (click where the bird was), and Today's
//                                "Somewhere else" (click where you are)

var ROUND = 100;   // homes and points are rounded to 2 decimals (about 1 km) before anything else sees them

// The tile style for the current theme
function styleUrl() {
  return "https://tiles.openfreemap.org/styles/" + (isDark() ? "dark" : "positron");
}

// [lat, lon] (how the data is written) to [lon, lat] (how MapLibre wants it)
function lonLat(at) { return [at[1], at[0]]; }

// A numbered ink marker (the same numbers as the stop lists)
function pin(label, kind, title) {
  var element = document.createElement("div");
  element.className = "pin " + (kind || "");
  element.title = title;
  var text = document.createElement("span");
  text.textContent = label;
  element.appendChild(text);
  return element;
}

// Where you are: a link-blue map pin (a teardrop with a white dot), drawn as SVG; the marker's anchor is its bottom, so
// the tip is on the place
function herePin(title) {
  var element = document.createElement("div");
  element.className = "here-pin";
  element.title = title;
  element.innerHTML = '<svg width="28" height="36" viewBox="0 0 28 36" aria-hidden="true">' +
    '<path d="M14 35C14 35 27 22 27 14A13 13 0 0 0 1 14C1 22 14 35 14 35Z"/><circle cx="14" cy="14" r="5"/></svg>';
  return element;
}

// Say in the reserved box that there is no map (offline, or the tiles can't be reached)
function noMap(box) {
  if (box.querySelector(".offline")) return;
  var message = document.createElement("p");
  message.className = "offline";
  message.textContent = box.dataset.offline || "Map unavailable offline.";
  box.appendChild(message);
}

// A new map in the box, or null without MapLibre or the internet (the box then says so)
function newMap(id, center, zoom) {
  var box = document.getElementById(id);
  if (!box || box.getAttribute("data-drawn")) return null;
  box.setAttribute("data-drawn", "yes");
  if (typeof maplibregl === "undefined" || !navigator.onLine) { noMap(box); return null; }
  var map = new maplibregl.Map({ container: id, style: styleUrl(), center: center, zoom: zoom || 9,
                                 attributionControl: { compact: true }, cooperativeGestures: true });
  box.bigbirdMap = map;                    // the box's map, for the page's tests (a freed map is taken off)
  // the map's credit (OpenFreeMap, OpenMapTiles, OpenStreetMap): a small "i" in its corner that opens it,
  // as OpenStreetMap's attribution guidelines allow; closed from the start (the page's footer names them too)
  function closeCredit() {
    var credit = box.querySelector(".maplibregl-ctrl-attrib");
    if (credit) { credit.classList.remove("maplibregl-compact-show"); credit.removeAttribute("open"); }
  }
  // "unavailable" only when the style itself cannot be had (offline); a single missing tile is not that,
  // and once the map has drawn, the message goes
  var drawn = false;
  map.on("error", function () { if (!drawn && !map.isStyleLoaded()) noMap(box); });
  map.on("load", function () {
    drawn = true;
    closeCredit();
    var message = box.querySelector(".offline");
    if (message) message.remove();
  });
  map.addControl(new maplibregl.NavigationControl({ showCompass: false }), "top-right");
  // the theme switch: a new style in place; the map keeps its size and view
  // (diff: false loads the new style whole, so "style.load" fires and the routes and dots, our own layers,
  // are drawn again in the theme's ink; a diffed style drops them without that event)
  document.addEventListener("bigbird-theme", function () { if (!map.released) map.setStyle(styleUrl(), { diff: false }); });
  // a box shown after being hidden (the alert form's place) needs its size measured again
  document.addEventListener("bigbird-shown", function () { if (!map.released) map.resize(); });
  return map;
}

// Free a map and its box (Year's weeks). A browser keeps only about 16 WebGL maps alive at once and drops the oldest,
// which then show their pins on a blank box. So a map off the screen is freed and drawn again when its week comes back
// into view. The page's listeners check map.released, so a freed map is never touched.
function releaseMap(map, id) {
  if (!map || map.released) return;
  map.released = true;
  map.remove();
  var box = document.getElementById(id);
  if (box) { box.removeAttribute("data-drawn"); delete box.bigbirdMap; box.querySelectorAll(".offline").forEach(function (m) { m.remove(); }); }
}

// The route lines: home (or where the birder is) -> the stops -> home; outing 2 dashed. They are map layers, so they are
// added again whenever the style changes (light / dark).
function addRoutes(map, data) {
  var ink = getComputedStyle(document.documentElement).getPropertyValue("--ink").trim();
  // a trip's map (the trip page): its legs in order, each a straight line, a flight dashed and a drive solid
  if (data.legs) {
    data.legs.forEach(function (leg, number) {
      var id = "leg" + number;
      if (map.getSource(id)) return;
      map.addSource(id, { type: "geojson", data: { type: "Feature", geometry: { type: "LineString",
        coordinates: [lonLat(leg.from), lonLat(leg.to)] } } });
      var paint = { "line-color": ink, "line-width": 2, "line-opacity": 0.75 };
      if (leg.mode === "plane") paint["line-dasharray"] = [3, 2.5];
      map.addLayer({ id: id, type: "line", source: id, paint: paint });
    });
    return;
  }
  data.outings.forEach(function (stops, number) {
    var start = data.start ? data.start.at : data.home;
    var points = [lonLat(start)].concat(stops.map(function (stop) { return lonLat(stop.at); })).concat([lonLat(data.home)]);
    var id = "route" + number;
    if (map.getSource(id)) return;
    map.addSource(id, { type: "geojson", data: { type: "Feature", geometry: { type: "LineString", coordinates: points } } });
    var paint = { "line-color": ink, "line-width": 2, "line-opacity": 0.75 };
    if (number === 1) paint["line-dasharray"] = [3, 2.5];
    map.addLayer({ id: id, type: "line", source: id, paint: paint });
  });
}

// Pins that would overlap on screen become one, labelled "1.1 · 2.2" (recomputed after every zoom or move): each pin is
// kept or folded into an earlier one less than 28 px away. The start pin (H, or S where the birder sleeps) is never
// folded: it sits above the stop pins, and when one is under it, it moves a pin's height up (else down, left or right) to
// where no pin is, so both show
function mergeOverlapping(map, stopPins, startMarker) {
  var kept = [];
  stopPins.forEach(function (entry) {
    var point = map.project(entry.marker.getLngLat());
    var into = null;
    kept.forEach(function (other) {
      if (into === null && Math.abs(other.point.x - point.x) < 28 && Math.abs(other.point.y - point.y) < 28) into = other;
    });
    if (into === null) {
      kept.push({ entry: entry, point: point, labels: [entry.label] });
      entry.marker.getElement().style.visibility = "visible";
      entry.shownBy = entry;
    } else {
      into.labels.push(entry.label);
      entry.marker.getElement().style.visibility = "hidden";
      entry.shownBy = into.entry;   // its row lights the pin it is folded into
    }
  });
  kept.forEach(function (group) { group.entry.text.textContent = group.labels.join(" · "); });
  if (!startMarker) return;
  var start = map.project(startMarker.getLngLat());
  var size = startMarker.getElement().offsetWidth || 30;
  function covered(dx, dy) {          // a shown stop pin (its own width: "2.1 · 2.6" is wide) under the start pin moved by dx, dy
    return kept.some(function (group) {
      var width = group.entry.marker.getElement().offsetWidth || 30;
      return Math.abs(group.point.x - start.x - dx) < (width + size) / 2 + 2 && Math.abs(group.point.y - start.y - dy) < size + 2;
    });
  }
  var moves = [[0, 0], [0, -size - 4], [0, size + 4], [-size - 4, 0], [size + 4, 0], [-size, -size], [size, -size]];
  var move = moves.filter(function (m) { return !covered(m[0], m[1]); })[0] || moves[1];
  startMarker.setOffset(move);
  // A moved start pin keeps its link to the route: a short line in the routes' ink from the pin back to its true place,
  // where the route lines meet, behind the pin
  var element = startMarker.getElement();
  var lead = element.querySelector(".pin-lead");
  if (!lead) { lead = document.createElement("i"); lead.className = "pin-lead"; lead.setAttribute("aria-hidden", "true"); element.insertBefore(lead, element.firstChild); }
  var length = Math.sqrt(move[0] * move[0] + move[1] * move[1]);
  lead.hidden = length === 0;
  lead.style.width = length + "px";
  lead.style.transform = "rotate(" + Math.atan2(-move[1], -move[0]) + "rad)";
}

// Link the stop rows to their pins (parts.html numbered_stops: each row's data-stop is its pin's label). Pointing at a
// row, or focusing it with the keyboard, lights the row and its pin; pointing at a pin lights its row. A click or tap on
// a row also moves the map to the pin (zoomed in to at least 12), and scrolls the map into view when it is off screen.
function linkStops(map, box, stopPins) {
  var byLabel = {};
  stopPins.forEach(function (entry) { byLabel[entry.label] = entry; });
  var rows = Array.prototype.slice.call(document.querySelectorAll("[data-stop]")).filter(function (row) {
    return byLabel[row.dataset.stop] !== undefined;
  });
  var still = window.matchMedia("(prefers-reduced-motion: reduce)").matches;
  function light(label, on) {
    if (map.released) return;
    rows.forEach(function (row) { if (row.dataset.stop === label) row.classList.toggle("lit", on); });
    var element = (byLabel[label].shownBy || byLabel[label]).marker.getElement();
    element.classList.toggle("lit", on);
    element.style.zIndex = on ? "2" : "";   // above the other pins
  }
  rows.forEach(function (row) {
    var label = row.dataset.stop;
    row.classList.add("linked");
    row.tabIndex = 0;
    row.addEventListener("mouseenter", function () { light(label, true); });
    row.addEventListener("mouseleave", function () { light(label, false); });
    row.addEventListener("focus", function () { light(label, true); });
    row.addEventListener("blur", function () { light(label, false); });
    row.addEventListener("click", function () {
      if (map.released) return;
      rows.forEach(function (other) { light(other.dataset.stop, false); });
      light(label, true);
      map.easeTo({ center: byLabel[label].marker.getLngLat(), zoom: Math.max(map.getZoom(), 12), duration: still ? 0 : 400 });
      var where = box.getBoundingClientRect();
      if (where.bottom < 0 || where.top > window.innerHeight) box.scrollIntoView({ block: "center", behavior: still ? "auto" : "smooth" });
    });
    row.addEventListener("keydown", function (event) {
      if (event.key === "Enter" || event.key === " ") { event.preventDefault(); row.click(); }
    });
  });
  stopPins.forEach(function (entry) {
    var element = entry.marker.getElement();
    element.addEventListener("mouseenter", function () { light(entry.label, true); });
    element.addEventListener("mouseleave", function () { light(entry.label, false); });
  });
}

// The hotspots as small dots (link blue, with a white ring so they read on land and water in both themes); a click on
// one chooses it in the radio list named `inputName`
function addHotspotDots(map, hotspots, inputName) {
  var link = getComputedStyle(document.documentElement).getPropertyValue("--link").trim();
  if (map.getSource("hotspots")) return;
  map.addSource("hotspots", { type: "geojson", data: { type: "FeatureCollection", features: hotspots.map(function (spot) {
    return { type: "Feature", properties: { name: spot[0] }, geometry: { type: "Point", coordinates: [spot[2], spot[1]] } };
  }) } });
  map.addLayer({ id: "hotspots", type: "circle", source: "hotspots",
                 paint: { "circle-radius": 5, "circle-color": link, "circle-stroke-color": "#FFFFFF", "circle-stroke-width": 1.5 } });
}

// Draw a route map in the box with this id (once)
function drawMap(id, data, options) {
  options = options || {};
  var map = newMap(id, lonLat(data.home), 9);
  if (map === null) return null;
  var bounds = new maplibregl.LngLatBounds(lonLat(data.home), lonLat(data.home));
  // a trip day's map starts where the birder sleeps (data.home_pin: its label and title), not at home
  var homePin = data.home_pin || { label: "H", title: "Home" };
  var startMarker = new maplibregl.Marker({ element: pin(homePin.label, "home", homePin.title) }).setLngLat(lonLat(data.home)).addTo(map);
  startMarker.getElement().style.zIndex = "1";     // above the stop pins (a lit one, 2, and You are at, 3, go above it)
  // where you are: a link-blue map pin, its tip on the place, above the stop pins; before Update it
  // moves to the place chosen in "You are at", so the birder sees the choice on the map
  var here = null;
  function showHere(at, name) {
    if (here === null) {
      here = new maplibregl.Marker({ element: herePin("You are at " + name), anchor: "bottom" }).setLngLat(lonLat(at)).addTo(map);
      here.getElement().style.zIndex = "3";
    }
    here.setLngLat(lonLat(at));
    here.getElement().title = "You are at " + name;
  }
  if (data.start) {
    showHere(data.start.at, data.start.name);
    bounds.extend(lonLat(data.start.at));
  }
  // The pin follows the form, including Discard: after several taps and then Discard it lands on the saved place, the
  // one the fields hold after they are put back. No choice and no saved place removes a pin the taps added.
  function syncHere() {
    if (map.released) return;
    var atPlace = document.querySelector('input[name="at_where"][value="place"]');
    if (options.point && atPlace && atPlace.checked) {
      var latitude = parseFloat(document.getElementById(options.point[0]).value);
      var longitude = parseFloat(document.getElementById(options.point[1]).value);
      if (!isNaN(latitude) && !isNaN(longitude)) { showHere([latitude, longitude], options.pointName); return; }
    }
    if (data.hotspots && options.pickHotspots) {
      var chosen = document.querySelector('input[name="' + options.pickHotspots + '"]:checked');
      if (chosen) {
        data.hotspots.forEach(function (spot) {
          if (spot[0] !== chosen.value) return;
          var at = [spot[1], spot[2]];
          // the saved place keeps the name the page opened with ("—" rather than eBird's "--")
          var name = data.start && at[0] === data.start.at[0] && at[1] === data.start.at[1] ? data.start.name : spot[0];
          showHere(at, name);
        });
        return;
      }
    }
    if (data.start) { showHere(data.start.at, data.start.name); return; }
    if (here) { here.remove(); here = null; }
  }
  document.addEventListener("change", function (event) {
    var target = event.target;
    if (target.name === options.pickHotspots || target.name === "at_where" ||
        (options.point && options.point.indexOf(target.id) >= 0)) syncHere();
  });
  var stopPins = [];
  data.outings.forEach(function (stops) {
    stops.forEach(function (stop) {
      var element = pin(stop.label, "", stop.label + " " + stop.name);
      var marker = new maplibregl.Marker({ element: element }).setLngLat(lonLat(stop.at)).addTo(map);
      stopPins.push({ marker: marker, label: stop.label, text: element.querySelector("span") });
      bounds.extend(lonLat(stop.at));
    });
  });
  map.fitBounds(bounds, { padding: { top: 48, bottom: 48, left: 48, right: 56 }, duration: 0, maxZoom: 13 });
  // The hotspot dots show once the birder starts choosing a hotspot (shown at once, they crowd the map): a tap, a click
  // or keyboard focus in "You are at" (its radios, the hotspot list or its filter), while "At a hotspot" is chosen and
  // the form is on the page or "Update today" is open. Choosing "Somewhere else" hides them, and closing "Update today"
  // hides them until "You are at" is used again.
  var panel = document.getElementById("today-change");
  var atChoice = document.querySelector('input[name="at_where"]');
  var youAreAt = atChoice ? atChoice.closest("fieldset") : null;
  var choosing = false;
  function showDots() {
    var atHotspot = document.querySelector('input[name="at_where"][value="hotspot"]');
    // "closing": place.js keeps the section open until the animation ends, so the dots would flicker
    // back on while it closes; the class is set before open changes
    var shown = !panel || (panel.open && !panel.classList.contains("closing"));
    if (!shown) choosing = false;
    var visible = choosing && shown && (!atHotspot || atHotspot.checked);
    if (map.released) return;
    if (map.getLayer("hotspots")) map.setLayoutProperty("hotspots", "visibility", visible ? "visible" : "none");
  }
  function startChoosing() { if (!choosing) { choosing = true; showDots(); } }
  if (youAreAt) ["pointerdown", "focusin"].forEach(function (kind) { youAreAt.addEventListener(kind, startChoosing); });
  if (panel) panel.addEventListener("toggle", showDots);
  document.addEventListener("change", function (event) { if (event.target.name === "at_where") showDots(); });
  map.on("style.load", function () {
    if (data.hotspots && options.pickHotspots) addHotspotDots(map, data.hotspots, options.pickHotspots);
    addRoutes(map, data);
    showDots();
  });
  map.on("moveend", function () { mergeOverlapping(map, stopPins, startMarker); });
  mergeOverlapping(map, stopPins, startMarker);
  linkStops(map, document.getElementById(id), stopPins);
  if (data.hotspots && options.pickHotspots) {
    map.on("click", "hotspots", function (event) {
      var name = event.features[0].properties.name;
      var radio = document.querySelector('input[name="' + options.pickHotspots + '"][value="' + CSS.escape(name) + '"]');
      if (!radio) return;
      var panel = radio.closest("details");
      if (panel) panel.open = true;
      var atHotspot = radio.form.querySelector('input[name="at_where"][value="hotspot"]');   // a dot is a hotspot
      if (atHotspot && !atHotspot.checked) { atHotspot.checked = true; atHotspot.dispatchEvent(new Event("change", { bubbles: true })); }
      radio.checked = true;
      radio.dispatchEvent(new Event("change", { bubbles: true }));
      radio.closest(".pick").scrollIntoView({ block: "nearest" });
    });
    map.on("mouseenter", "hotspots", function () { map.getCanvas().style.cursor = "pointer"; });
    map.on("mouseleave", "hotspots", function () { map.getCanvas().style.cursor = ""; });
  }
  return map;
}

// Round a coordinate to 2 decimals (about 1 km)
function rounded(value) { return Math.round(value * ROUND) / ROUND; }

// Choose a point on a map into two fields: a click sets it, the marker can be dragged.
//   kind: "home" (a square H) or "" (a plain ink dot); returns the map, or null without one
function pointPicker(id, latId, lonId, start, hasPoint, kind, zoom) {
  var latitude = document.getElementById(latId), longitude = document.getElementById(lonId);
  var map = newMap(id, lonLat(start), zoom);
  if (map === null) return null;
  var marker = null;
  // the saved place, kept across taps: assigning the value must not become the place Discard returns to
  var savedLatitude = latitude.defaultValue, savedLongitude = longitude.defaultValue;
  function place(at) {
    if (marker === null) {
      marker = new maplibregl.Marker({ element: pin(kind === "home" ? "H" : "•", kind, ""), draggable: true }).setLngLat(lonLat(at)).addTo(map);
      marker.on("dragend", function () { var spot = marker.getLngLat(); put([rounded(spot.lat), rounded(spot.lng)]); });
    } else {
      marker.setLngLat(lonLat(at));
    }
    marker.getElement().dataset.at = latitude.value + "," + longitude.value;
  }
  // The pin follows the fields. Discard writes the saved coordinates back and fires change, and empty fields (no saved
  // place) remove the pin. The map follows too as the birder types: a point off the map's view brings the view to it; a
  // tap on the map is always in view, so the view never jumps after one
  function followFields(event) {
    var latText = latitude.value.trim(), lonText = longitude.value.trim();
    var at = [Number(latText), Number(lonText)];
    var usable = latText !== "" && lonText !== "" && isFinite(at[0]) && isFinite(at[1]) && Math.abs(at[0]) <= 90 && Math.abs(at[1]) <= 180;
    if (!usable) {
      if (event && event.type === "input") return;        // half typed: the pin waits for a whole point
      if (marker) { marker.remove(); marker = null; }
      return;
    }
    place(at);
    if (!map.getBounds().contains(lonLat(at))) map.jumpTo({ center: lonLat(at), zoom: Math.max(map.getZoom(), 9) });
  }
  function put(at, quietly) {
    latitude.value = at[0];
    longitude.value = at[1];
    latitude.defaultValue = savedLatitude;
    longitude.defaultValue = savedLongitude;
    place(at);
    if (!quietly) latitude.dispatchEvent(new Event("change", { bubbles: true }));   // an edit: "Unsaved changes"
  }
  var typing = null;      // while typing, the pin and the view wait for a pause (half a second), not every key ("4", "42", "42.3")
  function typed(event) { clearTimeout(typing); typing = setTimeout(function () { followFields(event); }, 500); }
  [latitude, longitude].forEach(function (field) {
    field.addEventListener("change", function (event) { clearTimeout(typing); followFields(event); });
    field.addEventListener("input", typed);
  });
  if (hasPoint) put(start, true);
  map.on("click", function (event) { put([rounded(event.lngLat.lat), rounded(event.lngLat.lng)]); });
  map.put = put;
  return map;
}

// My Setup's home: the map, and "Use my location". The browser asks only on a secure page (https, or this computer's own
// address). The place is rounded to about 1 km here, before the map asks for any tiles around it. The hint says what is
// happening, including a refusal, so a tap never looks ignored.
function pickHome(id, latId, lonId, current, fallback, buttonId, stateId) {
  var has = current[0] !== null && current[1] !== null;
  var map = pointPicker(id, latId, lonId, has ? current : fallback, has, "home", has ? 11 : 9);
  var button = document.getElementById(buttonId);
  var state = document.getElementById(stateId);
  if (!button) return;
  var waiting = false;
  function say(text) { if (state && text) state.textContent = text; }
  function writePoint(at) {
    if (map !== null) { map.put(at); map.jumpTo({ center: lonLat(at), zoom: 11 }); return; }
    var latitude = document.getElementById(latId), longitude = document.getElementById(lonId);
    latitude.value = at[0];
    longitude.value = at[1];
    latitude.dispatchEvent(new Event("change", { bubbles: true }));
  }
  button.addEventListener("click", function () {
    if (waiting) return;
    // a phone on plain http (the Wi-Fi address) is refused at once, with no prompt
    if (!navigator.geolocation || !window.isSecureContext) { say(button.dataset.insecure); return; }
    waiting = true;
    button.setAttribute("aria-busy", "true");
    say(button.dataset.finding);
    navigator.geolocation.getCurrentPosition(function (position) {
      waiting = false;
      button.removeAttribute("aria-busy");
      writePoint([rounded(position.coords.latitude), rounded(position.coords.longitude)]);
      say(button.dataset.set);
    }, function (error) {
      waiting = false;
      button.removeAttribute("aria-busy");
      var code = error ? error.code : 0;
      if (code === 1) say(button.dataset.denied);
      else if (code === 3) say(button.dataset.timeout);
      else say(button.dataset.unavailable);
    }, { enableHighAccuracy: false, timeout: 20000, maximumAge: 300000 });
  });
}

// An alert's place away from a hotspot
function pickPoint(id, latId, lonId, start, hasPoint) {
  pointPicker(id, latId, lonId, start, hasPoint, "", 11);
}
