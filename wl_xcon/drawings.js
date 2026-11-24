// The setting drawings' library (the setting drawings design of 2026-11-20, sections 5.2 and
// 5.7; its plan's Call 6): pure functions under one global, WLX_DRAWINGS, prepended to the
// page's one script. It holds no page state, asks the network for nothing and writes no markup
// as text: every node is made by createElementNS or createElement, and every word is set as
// textContent. ASCII only, so Safari reads it as written. No color is written here: every
// drawing color is a CSS token of the page (web._CSS), named by class.
var WLX_DRAWINGS = (function () {
  "use strict";
  var SVG = "http://www.w3.org/2000/svg";
  // The description's version this library draws (drawings.DRAWINGS_VERSION, held equal by
  // tests/test_drawings_js.py); a description of another says the drawings need a newer console.
  var VERSION = 1;
  // Display choices (the design's section 7, "lane, padding and pane sizes"), not task numbers:
  // a label inside its segment keeps this much room on each side (section 5.7, rule 2), and one
  // in a lane clears every placed label by this much (rule 3), in one of this many lanes above,
  // then as many below.
  var SPARE = 4;
  var CLEAR = 6;
  var LANES = 3;
  // The most decimals a number shows of its own (web._OWN_PLACES).
  var OWN_PLACES = 6;
  var kinds = {};
  var generation = 0;

  // --- The number formatter: a port of web._figure, _step, _places and _hundred --------------

  // A decimal digit string plus one (a carry runs left): "0999" is "1000".
  function plusOne(digits) {
    var out = digits.split("");
    for (var at = out.length - 1; at >= 0; at -= 1) {
      if (out[at] === "9") { out[at] = "0"; } else { out[at] = String(Number(out[at]) + 1); return out.join(""); }
    }
    return "1" + out.join("");
  }
  // Python's f"{x:.{places}f}": the exact binary value, rounded half to even at `places`.
  // toFixed(100) writes the exact value for any number a setting holds (at most 100 decimals),
  // and its own rounding past that cannot reach a tie at `places`.
  function fixed(x, places) {
    var negative = x < 0 || (x === 0 && 1 / x < 0);
    var size = Math.abs(x);
    if (size >= 1e21 || places > 100) { return x.toFixed(Math.min(places, 100)); }
    var whole = size.toFixed(100);
    var dot = whole.indexOf(".");
    var digits = whole.slice(0, dot) + whole.slice(dot + 1, dot + 1 + places);
    var rest = whole.slice(dot + 1 + places);
    var first = rest.charAt(0);
    var up = first > "5" || (first === "5" && (/[1-9]/.test(rest.slice(1)) ||
      Number(digits.charAt(digits.length - 1)) % 2 === 1));
    if (up) { digits = plusOne(digits); }
    var cut = digits.length - places;
    var said = places > 0 ? digits.slice(0, cut) + "." + digits.slice(cut) : digits;
    return (negative ? "-" : "") + said;
  }
  // web._places: the decimals a step shows, 0.05 two, 0.1 one, 1 and 10 none.
  function places(step) {
    var number = Number(step);
    if (!isFinite(number)) { return 0; }
    var found = /^-?(\d+)(?:\.(\d+))?(?:e([+-]\d+))?$/.exec(String(number));
    if (!found) { return 0; }
    var tail = found[2] || "";
    var digits = found[1] + tail;
    var exponent = (found[3] ? Number(found[3]) : 0) - tail.length;
    while (digits.length > 1 && digits.charAt(digits.length - 1) === "0") {
      digits = digits.slice(0, -1);
      exponent += 1;
    }
    return Math.max(0, -exponent);
  }
  // web._hundred: a fraction as its percent, a float's noise taken off at twelve digits (-0 stays
  // -0, as Python's float("-0") does).
  function hundred(value) {
    var times = value * 100;
    var shown = Number(times.toPrecision(12));
    return shown === 0 && 1 / times < 0 ? -0 : shown;
  }
  // web._step and web._shown_step: one press of a box's - or +, x100 for a percent.
  function step(row) { return row.whole ? 1 : Number(row.step); }
  function shownStep(row) { return row.percent ? hundred(step(row)) : step(row); }
  // web._figure: a number as its box shows it. `row` is the drawing-values row of the setting
  // ({whole, percent, step, ...}); "unset" for none; a word as written.
  function figure(value, row) {
    if (value === null || value === undefined) { return "unset"; }
    if (typeof value === "boolean") { return value ? "True" : "False"; }
    if (typeof value !== "number") { return String(value); }
    if (!isFinite(value)) { return isNaN(value) ? "nan" : value > 0 ? "inf" : "-inf"; }
    var number = row && row.percent ? hundred(value) : value;
    var own = fixed(number, OWN_PLACES).replace(/0+$/, "").split(".")[1] || "";
    return fixed(number, Math.max(places(shownStep(row || {})), own.length));
  }

  // --- Placement (section 5.7, rules 2-4) ---------------------------------------------------

  function boxAt(x, y, w, h) { return { x0: x, y0: y, x1: x + w, y1: y + h }; }
  function within(box, bounds) {
    return box.x0 >= bounds.x0 && box.x1 <= bounds.x1 && box.y0 >= bounds.y0 && box.y1 <= bounds.y1;
  }
  function meets(a, b, gap) {
    return a.x0 < b.x1 + gap && b.x0 < a.x1 + gap && a.y0 < b.y1 + gap && b.y0 < a.y1 + gap;
  }
  function clearOf(box, placed, gap) {
    return placed.every(function (other) { return !meets(box, other, gap); });
  }
  function clamp(value, low, high) { return Math.max(low, Math.min(high, value)); }
  // The first lane, of three above then three below the label's room (or its anchor), where a
  // box `w` by `h` centered on the anchor stays inside `bounds` and clears every placed box.
  function inLane(w, h, anchor, room, bounds, placed) {
    var top = room ? room.y0 : anchor.y;
    var bottom = room ? room.y1 : anchor.y;
    var x = clamp(anchor.x - w / 2, bounds.x0, bounds.x1 - w);
    for (var lane = 1; lane <= 2 * LANES; lane += 1) {
      var upper = lane <= LANES;
      var k = upper ? lane - 1 : lane - LANES - 1;
      var y = upper ? top - CLEAR - h - k * (h + CLEAR) : bottom + CLEAR + k * (h + CLEAR);
      var box = boxAt(x, y, w, h);
      if (within(box, bounds) && clearOf(box, placed, CLEAR)) {
        var endX = clamp(anchor.x, box.x0, box.x1);
        return { box: box, lane: lane,
                 leader: [anchor.x, anchor.y, endX, upper ? box.y1 : box.y0] };
      }
    }
    return null;
  }
  // **Where each label goes** (section 5.7): `labels` [{text, w, h, anchor: {x, y}, inside:
  // {x0, x1, y0, y1} | null, marker: {w, h} (optional)}], in the order placed, each `w` by `h`
  // as measured; `bounds` the drawing's room. Each answer is {x, y, lane, leader, marker}: (x, y)
  // the top left of its box; `lane` 0 inside its room (rule 2, SPARE to spare on every side),
  // 1-3 the lanes above and 4-6 below (rule 3, on a leader [x1, y1, x2, y2] from the anchor to
  // the box's edge); else `marker` n, numbered from 1 (rule 4: the marker's own box, `marker`'s
  // size, goes where the label would, its words go in the key), and `lane` null where even it
  // fits nowhere, at the anchor. Nothing is ever made smaller.
  function place(labels, bounds) {
    var placed = [];
    var markers = 0;
    return labels.map(function (label) {
      var w = label.w;
      var h = label.h;
      var anchor = label.anchor;
      var room = label.inside || null;
      if (room && w + 2 * SPARE <= room.x1 - room.x0 && h + 2 * SPARE <= room.y1 - room.y0) {
        var inner = boxAt((room.x0 + room.x1 - w) / 2, (room.y0 + room.y1 - h) / 2, w, h);
        if (within(inner, bounds) && clearOf(inner, placed, 0)) {
          placed.push(inner);
          return { x: inner.x0, y: inner.y0, lane: 0, leader: null, marker: null };
        }
      }
      var found = inLane(w, h, anchor, room, bounds, placed);
      if (found) {
        placed.push(found.box);
        return { x: found.box.x0, y: found.box.y0, lane: found.lane, leader: found.leader, marker: null };
      }
      markers += 1;
      var size = label.marker || { w: h, h: h };
      var spot = inLane(size.w, size.h, anchor, room, bounds, placed);
      if (spot) {
        placed.push(spot.box);
        return { x: spot.box.x0, y: spot.box.y0, lane: spot.lane, leader: spot.leader, marker: markers };
      }
      var x = clamp(anchor.x - size.w / 2, bounds.x0, bounds.x1 - size.w);
      var y = clamp(anchor.y - size.h / 2, bounds.y0, bounds.y1 - size.h);
      placed.push(boxAt(x, y, size.w, size.h));
      return { x: x, y: y, lane: null, leader: null, marker: markers };
    });
  }

  // --- Drawing ------------------------------------------------------------------------------

  function svgNode(tag, attrs) {
    var node = document.createElementNS(SVG, tag);
    Object.keys(attrs || {}).forEach(function (name) { node.setAttribute(name, String(attrs[name])); });
    return node;
  }
  function htmlNode(tag, cls, words) {
    var node = document.createElement(tag);
    if (cls) { node.className = cls; }
    if (words !== undefined) { node.textContent = words; }
    return node;
  }
  // Text is measured in the page's own fonts, in an SVG laid out but never seen, inside the
  // pane so the page's CSS for drawing text applies to it; kept per font load.
  var measured = {};
  var measuredFor = null;
  function measurer(pane) {
    var found = pane.querySelector(":scope > svg.measure");
    if (!found) {
      found = svgNode("svg", { "class": "measure", width: 0, height: 0, "aria-hidden": "true" });
      pane.appendChild(found);
    }
    return found;
  }
  function measureIn(pane, words, cls) {
    var key = (cls || "") + "|" + words;
    if (Object.prototype.hasOwnProperty.call(measured, key)) { return measured[key]; }
    var node = svgNode("text", { "class": cls || "", x: 0, y: 0 });
    node.textContent = words;
    var holder = measurer(pane);
    holder.appendChild(node);
    var box = node.getBBox();
    holder.removeChild(node);
    var size = { w: box.width, h: box.height, ascent: -box.y };
    if (box.width > 0 || words === "") { measured[key] = size; }
    return size;
  }

  // **A kind's drawer**: `draw(ctx) -> {height, caption?, key?: [{swatch, words} | {marker,
  // words}], reads?}`, drawing into `ctx.svg` at `ctx.width`. Registered once per kind (the
  // design's section 5.2 list, drawings.KINDS); a kind with none is drawn empty, its caption only.
  function register(kind, drawer) {
    kinds[kind] = drawer;
    generation += 1;
  }
  function registered() { return generation; }

  function contextFor(pane, svg, request, kind) {
    var ctx = {
      svg: svg, width: request.width, kind: kind, desc: request.desc, merged: request.merged,
      inForce: request.inForce, rows: request.rows || {}, drafted: request.drafted,
      opened: request.opened,
      focus: request.focus, words: request.words, place: place, figure: figure,
      key: []
    };
    // {w, h, ascent} of `words` in class `cls`, as the page's fonts set it.
    ctx.measure = function (words, cls) { return measureIn(pane, String(words), cls); };
    // A text whose box's top left is (x, y), in class `cls`; returned.
    ctx.text = function (x, y, words, cls) {
      var size = ctx.measure(words, cls);
      var node = svgNode("text", { "class": cls || "", x: x, y: y + size.ascent });
      node.textContent = String(words);
      svg.appendChild(node);
      return node;
    };
    // Any other SVG element, in class `cls`, appended; returned.
    ctx.shape = function (tag, attrs, cls) {
      var made = svgNode(tag, attrs);
      if (cls) { made.setAttribute("class", cls); }
      svg.appendChild(made);
      return made;
    };
    // **Labels placed and drawn** (section 5.7): `items` [{words, cls, anchor, inside}] in the
    // order placed, inside `bounds`; each label drawn where `place` puts it, its leader a
    // `line.leader` and both marked `data-label` for the polish test; a marker's number drawn in
    // its place and its words added to the key. Returns the placements.
    ctx.labels = function (items, bounds) {
      var sized = items.map(function (item) {
        var size = ctx.measure(item.words, item.cls);
        return { text: item.words, w: size.w, h: size.h, anchor: item.anchor,
                 inside: item.inside || null };
      });
      var count = svg.querySelectorAll("text[data-label]").length;
      var marks = sized.map(function (label, at) {
        return ctx.measure(String(at + 1), "marker");
      });
      sized.forEach(function (label, at) { label.marker = { w: marks[at].w, h: marks[at].h }; });
      var spots = place(sized, bounds);
      spots.forEach(function (spot, at) {
        var tag = String(count + at);
        var item = items[at];
        var words = spot.marker === null ? item.words : String(spot.marker);
        var made = ctx.text(spot.x, spot.y, words, spot.marker === null ? item.cls : "marker");
        made.setAttribute("data-label", tag);
        if (spot.leader) {
          var line = ctx.shape("line", { x1: spot.leader[0], y1: spot.leader[1], x2: spot.leader[2],
                                         y2: spot.leader[3] }, "leader");
          line.setAttribute("data-label", tag);
        }
        if (spot.marker !== null) { ctx.key.push({ marker: spot.marker, words: item.words }); }
      });
      return spots;
    };
    return ctx;
  }
  function keyLine(items) {
    var line = htmlNode("span", "key");
    items.forEach(function (item) {
      var one = htmlNode("span", "ki");
      if (item.marker !== undefined && item.marker !== null) {
        one.appendChild(htmlNode("b", "mk", String(item.marker)));
      } else {
        var swatch = htmlNode("span", "sw " + (item.swatch || ""));
        if (item.color) { swatch.style.background = item.color; }
        one.appendChild(swatch);
      }
      one.appendChild(document.createTextNode(item.words));
      line.appendChild(one);
    });
    return line;
  }
  // Whether the opened setting is drawn each trial: in its draft where its box's draft says, else
  // in force (drawings-values' `drawn`).
  function drawnNow(request) {
    var drawn = request.merged && request.merged.drawn;
    return Boolean(drawn && drawn[request.opened]);
  }
  // **The pane drawn** for `request` {desc, merged, inForce, rows, drafted: [names],
  // refusedDrafts: {name: words}, opened, focus, words, width, fonts}: one `figure.drawing[data-kind]` per kind
  // the opened setting lists (`distribution` only while it is drawn each trial), each an SVG at
  // `width` px (never a scaled viewBox) and a figcaption (its caption, "your edit, not sent"
  // while a draft stands, and one key line); `p.nodrawing` where the setting has none, or the
  // description is of another version; a draft that cannot send said above them. Nothing at
  // width 0. The old drawing stays until the new one is made.
  function draw(pane, request) {
    if (!pane || !(request.width > 0)) { return; }
    if (measuredFor !== request.fonts) {
      measured = {};
      measuredFor = request.fonts;
    }
    var words = request.words || {};
    var made = [];
    var refused = request.refusedDrafts || {};
    var labels = request.desc && request.desc.labels ? request.desc.labels : {};
    Object.keys(refused).forEach(function (name) {
      made.push(htmlNode("p", "cannot", (labels[name] || name) + ": " + refused[name] + " \u00b7 " +
        words.held));
    });
    var desc = request.desc;
    var entry = null;
    var shown = [];
    if (desc && desc.version !== VERSION) {
      made.push(htmlNode("p", "nodrawing", words.newer));
    } else {
      entry = desc && desc.drawings ? desc.drawings[request.opened] : null;
      shown = (entry || []).filter(function (kind) {
        return kind !== "distribution" || drawnNow(request);
      });
      if (!shown.length) { made.push(htmlNode("p", "nodrawing", words.none)); }
    }
    var drafted = (request.drafted || []).length > 0;
    shown.forEach(function (kind) {
      var holder = htmlNode("figure", "drawing");
      holder.setAttribute("data-kind", kind);
      var svg = svgNode("svg", { width: Math.floor(request.width), height: 0, role: "img" });
      var ctx = contextFor(pane, svg, request, kind);
      var drawer = kinds[kind];
      var drew = drawer ? (drawer(ctx) || {}) : {};
      svg.setAttribute("height", Math.max(0, Math.ceil(Number(drew.height) || 0)));
      var caption = htmlNode("figcaption");
      var captions = words.captions || {};
      caption.appendChild(htmlNode("span", "cap", drew.caption || captions[kind] || kind));
      var reads = drew.reads;
      var stands = reads ? reads.some(function (name) {
        return (request.drafted || []).indexOf(name) !== -1;
      }) : drafted;
      if (stands) { caption.appendChild(htmlNode("span", "ns", words.not_sent)); }
      var key = (drew.key || []).concat(ctx.key);
      if (key.length) { caption.appendChild(keyLine(key)); }
      holder.appendChild(svg);
      holder.appendChild(caption);
      made.push(holder);
    });
    made.push(measurer(pane));
    pane.replaceChildren.apply(pane, made);
  }

  return {
    VERSION: VERSION, SPARE: SPARE, CLEAR: CLEAR, LANES: LANES,
    register: register, registered: registered, draw: draw, place: place, figure: figure
  };
})();
