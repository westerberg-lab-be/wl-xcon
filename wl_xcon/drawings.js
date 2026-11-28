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
  // 2 since the drawings' try-out revision: an array's place and the target's own fraction.
  var VERSION = 2;
  // Display choices (the design's section 7, "lane, padding and pane sizes"), not task numbers:
  // a label inside its segment keeps this much room on each side (section 5.7, rule 2), and one
  // in a lane clears every placed label by this much (rule 3), in one of this many lanes above,
  // then as many below.
  var SPARE = 4;
  var CLEAR = 6;
  var LANES = 3;
  // Where leaders are kept off labels (place's `apart`), how far a leader passes from a label.
  var LEAD_GAP = 2;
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
  // Whether the segment `line` [x1, y1, x2, y2] passes through `box` grown by `gap` on every side
  // (Liang and Barsky's clip: the part of the segment inside the box is not empty).
  function crosses(line, box, gap) {
    var dx = line[2] - line[0];
    var dy = line[3] - line[1];
    var p = [-dx, dx, -dy, dy];
    var q = [line[0] - (box.x0 - gap), box.x1 + gap - line[0], line[1] - (box.y0 - gap),
             box.y1 + gap - line[1]];
    var enter = 0;
    var leave = 1;
    for (var at = 0; at < 4; at += 1) {
      if (p[at] === 0) {
        if (q[at] < 0) { return false; }
      } else {
        var r = q[at] / p[at];
        if (p[at] < 0) { if (r > leave) { return false; } enter = Math.max(enter, r); }
        else { if (r < enter) { return false; } leave = Math.min(leave, r); }
      }
    }
    return enter < leave - 1e-9;
  }
  // Whether `box` may go where `placed` boxes and `leaders` already are: clear of each box by
  // `gap`, and, where leaders are kept apart (`apart`), crossed by no placed leader and its own
  // leader `own` (or none) through no placed box.
  function free(box, own, placed, leaders, gap, apart) {
    if (!clearOf(box, placed, gap)) { return false; }
    if (!apart) { return true; }
    if (leaders.some(function (line) { return crosses(line, box, LEAD_GAP); })) { return false; }
    return !own || placed.every(function (other) { return !crosses(own, other, LEAD_GAP); });
  }
  // The first lane, of three above then three below the label's room (or its anchor), where a
  // box `w` by `h` centered on the anchor stays inside `bounds` and is `free` of what is placed;
  // where leaders are kept apart, a box may also end at the anchor or start at it, so labels
  // crowded together stand beside each other's leaders rather than across them.
  function inLane(w, h, anchor, room, bounds, placed, leaders, apart, high) {
    var top = room ? room.y0 : anchor.y;
    var bottom = room ? room.y1 : anchor.y;
    var xs = [clamp(anchor.x - w / 2, bounds.x0, bounds.x1 - w)];
    if (apart) {
      xs.push(clamp(anchor.x - w, bounds.x0, bounds.x1 - w), clamp(anchor.x, bounds.x0, bounds.x1 - w));
    }
    var order = [];
    for (var each = 1; each <= 2 * LANES; each += 1) { order.push(each); }
    if (high) { order = order.slice(0, LANES).reverse().concat(order.slice(LANES)); }
    for (var tried = 0; tried < order.length; tried += 1) {
      var lane = order[tried];
      var upper = lane <= LANES;
      var k = upper ? lane - 1 : lane - LANES - 1;
      var y = upper ? top - CLEAR - h - k * (h + CLEAR) : bottom + CLEAR + k * (h + CLEAR);
      for (var at = 0; at < xs.length; at += 1) {
        var box = boxAt(xs[at], y, w, h);
        var endX = clamp(anchor.x, box.x0, box.x1);
        var leader = [anchor.x, anchor.y, endX, upper ? box.y1 : box.y0];
        if (within(box, bounds) && free(box, leader, placed, leaders, CLEAR, apart)) {
          return { box: box, lane: lane, leader: leader };
        }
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
  // fits nowhere, at the anchor. Nothing is ever made smaller. `options` (optional): `apart`,
  // true to keep leaders off labels -- no label's box is crossed by another's leader, and no
  // leader passes through a label (a figure dense with leaders, the timeline's) -- a label in a
  // lane then standing centered on its anchor, else ending at it, else starting at it, and a
  // label marked `high` trying the highest lane above first.
  function place(labels, bounds, options) {
    var apart = Boolean(options && options.apart);
    var placed = [];
    var leaders = [];
    var markers = 0;
    return labels.map(function (label) {
      var w = label.w;
      var h = label.h;
      var anchor = label.anchor;
      var room = label.inside || null;
      if (room && w + 2 * SPARE <= room.x1 - room.x0 && h + 2 * SPARE <= room.y1 - room.y0) {
        var inner = boxAt((room.x0 + room.x1 - w) / 2, (room.y0 + room.y1 - h) / 2, w, h);
        if (within(inner, bounds) && free(inner, null, placed, leaders, 0, apart)) {
          placed.push(inner);
          return { x: inner.x0, y: inner.y0, lane: 0, leader: null, marker: null };
        }
      }
      var found = inLane(w, h, anchor, room, bounds, placed, leaders, apart, apart && label.high);
      if (found) {
        placed.push(found.box);
        leaders.push(found.leader);
        return { x: found.box.x0, y: found.box.y0, lane: found.lane, leader: found.leader, marker: null };
      }
      markers += 1;
      var size = label.marker || { w: h, h: h };
      var spot = inLane(size.w, size.h, anchor, room, bounds, placed, leaders, apart, apart && label.high);
      if (spot) {
        placed.push(spot.box);
        leaders.push(spot.leader);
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
  // words}], reads?, asks?}`, drawing into `ctx.svg` at `ctx.width`. Registered once per kind (the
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
      focus: request.focus, members: request.members || [], words: request.words, place: place,
      figure: figure,
      answers: request.answers || {}, key: []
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
    // **Labels placed and drawn** (section 5.7): `items` [{words, cls, anchor, inside, attrs}] in
    // the order placed, inside `bounds`, by `place`'s `options`; each label drawn where `place`
    // puts it, its leader a `line.leader` and both marked `data-label` for the polish test, and
    // its text given `attrs` (a kind's own data attributes); a marker's number drawn in its place
    // and its words added to the key. Returns the placements.
    ctx.labels = function (items, bounds, options) {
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
      var spots = place(sized, bounds, options);
      spots.forEach(function (spot, at) {
        var tag = String(count + at);
        var item = items[at];
        var words = spot.marker === null ? item.words : String(spot.marker);
        var made = ctx.text(spot.x, spot.y, words, spot.marker === null ? item.cls : "marker");
        made.setAttribute("data-label", tag);
        Object.keys(item.attrs || {}).forEach(function (name) { made.setAttribute(name, item.attrs[name]); });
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
  // **A drawing's key line**: one `span.ki` per item. A key item of a sentence's length (`wrap`)
  // wraps within the pane; any other stays whole. An item that stays with Explanations off (`keep`,
  // the drawings' try-out revision's Ruling 7: what the colors are, the value in force, a label the
  // picture moved to its key, a warning) is `ki-keep`; the page's CSS hides every other.
  function keyLine(items) {
    var line = htmlNode("span", "key");
    items.forEach(function (item) {
      var keep = item.keep || (item.marker !== undefined && item.marker !== null);
      var one = htmlNode("span", (item.wrap ? "ki ki-long" : "ki") + (keep ? " ki-keep" : ""));
      if (item.marker !== undefined && item.marker !== null) {
        one.appendChild(htmlNode("b", "mk", String(item.marker)));
      } else if (!item.plain) {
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
  // width 0. The old drawing stays until the new one is made. **Returns what the kinds would
  // have `wlx serve` asked** ({asks: [query]}: a look's swatch, `GET /look-preview`), which the
  // page asks, this library asking the network for nothing; their answers come back as
  // `request.answers` ({query: answer}).
  function draw(pane, request) {
    var asks = [];
    if (!pane || !(request.width > 0)) { return { asks: asks }; }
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
      (drew.asks || []).forEach(function (query) { if (asks.indexOf(query) === -1) { asks.push(query); } });
      svg.setAttribute("height", Math.max(0, Math.ceil(Number(drew.height) || 0)));
      var caption = htmlNode("figcaption");
      var captions = words.captions || {};
      caption.appendChild(htmlNode("span", "cap", drew.caption || captions[kind] || kind));
      var reads = drew.reads;
      // The drafts this figure draws (the settings it reads that a sendable draft stands for, or
      // every draft where it says nothing of what it reads), for the tests: `data-drafted`.
      var standing = (request.drafted || []).filter(function (name) {
        return !reads || reads.indexOf(name) !== -1;
      });
      var stands = reads ? standing.length > 0 : drafted;
      if (standing.length) { holder.setAttribute("data-drafted", standing.join(" ")); }
      if (stands) { caption.appendChild(htmlNode("span", "ns", words.not_sent)); }
      var key = (drew.key || []).concat(ctx.key);
      if (key.length) { caption.appendChild(keyLine(key)); }
      holder.appendChild(svg);
      holder.appendChild(caption);
      made.push(holder);
    });
    made.push(measurer(pane));
    pane.replaceChildren.apply(pane, made);
    wordsArea(pane, request);
    return { asks: asks };
  }

  // --- The declared distribution: a port of variation.profile, _build and _hazards -----------

  // variation.PROFILE_BINS, variation._UNCUT and task.NONAGING_DECAY, held equal to Python's by
  // tests/test_drawings_js.py.
  var PROFILE_BINS = 20;
  var UNCUT = 4.0;
  var NONAGING_DECAY = 3;
  var SQRT2 = Math.sqrt(2.0);
  var SQRT_PI = Math.sqrt(Math.PI);
  // Python's math.erf, closely enough that the profile holds to Python's (the parity test): its
  // Maclaurin series near 0, else 1 less erfc by its continued fraction (modified Lentz), where
  // the series would cancel.
  function erf(x) {
    if (isNaN(x)) { return NaN; }
    var size = Math.abs(x);
    if (size < 2.5) {
      var square = x * x;
      var term = x;
      var sum = x;
      for (var n = 1; n < 200; n += 1) {
        term *= -square / n;
        var add = term / (2 * n + 1);
        sum += add;
        if (Math.abs(add) <= 1e-17 * Math.abs(sum)) { break; }
      }
      return 2 / SQRT_PI * sum;
    }
    var tiny = 1e-300;
    var f = size;
    var c = size;
    var d = 0;
    for (var k = 1; k < 500; k += 1) {
      var a = k / 2;
      d = size + a * d;
      d = d === 0 ? tiny : 1 / d;
      c = size + a / c;
      if (c === 0) { c = tiny; }
      var delta = c * d;
      f *= delta;
      if (Math.abs(delta - 1) < 1e-16) { break; }
    }
    var tail = Math.exp(-size * size) / SQRT_PI / f;
    return x < 0 ? tail - 1 : 1 - tail;
  }
  // statistics.NormalDist(mu, sigma).cdf(x), as Python writes it.
  function normalCdf(x, mu, sigma) {
    return 0.5 * (1.0 + erf((x - mu) / (sigma * SQRT2)));
  }
  // variation._hazards: each bin's hazard as a multiple of the first with any chance's.
  function hazards(density) {
    var left = 0.0;
    var rates = [];
    for (var at = density.length - 1; at >= 0; at -= 1) {
      left += density[at];
      rates.push(left > 0 ? density[at] / left : 0.0);
    }
    rates.reverse();
    var base = 0.0;
    for (var first = 0; first < rates.length; first += 1) {
      if (rates[first] > 0) { base = rates[first]; break; }
    }
    return rates.map(function (rate) { return base ? rate / base : 0.0; });
  }
  function noBars() { return { edges: [], density: [], hazard: [] }; }
  // A number Python's arithmetic would have raised on (a division by zero, an overflow): the
  // profile is then no bars, as variation.profile catches it.
  function sure(value) {
    if (!isFinite(value)) { throw new RangeError("not a number Python gives"); }
    return value;
  }
  // variation._build: `numbers` a range's ends and its decay, a normal's cut, mean and spread, or
  // a finite set's values and weights.
  function build(kind, numbers, bins) {
    if (kind === "listed") {
      var values = numbers[0];
      var weights = numbers[1];
      var share = new Map();
      for (var at = 0; at < Math.min(values.length, weights.length); at += 1) {
        if (weights[at] > 0) { share.set(values[at], (share.has(values[at]) ? share.get(values[at]) : 0.0) + weights[at]); }
      }
      var total = 0.0;
      share.forEach(function (weight) { total += weight; });
      if (!share.size || !(total > 0)) { return noBars(); }
      var edges = Array.from(share.keys()).sort(function (a, b) { return a - b; });
      var density = edges.map(function (value) { return share.get(value) / total; });
      return { edges: edges, density: density, hazard: hazards(density) };
    }
    var low = numbers[0];
    var high = numbers[1];
    if (!(high > low)) { return { edges: [low], density: [1.0], hazard: [1.0] }; }
    var cuts = [];
    var ranged = [];
    for (var place = 0; place < bins; place += 1) { ranged.push(low + (high - low) * place / bins); }
    ranged.push(high);
    var cdf;
    if (kind === "non_aging") {
      var scale = numbers[2];
      var span = high - low;
      if (scale === 0) { throw new RangeError("a decay of 0"); }
      var whole = sure(Math.expm1(-span / scale));
      if (whole === 0) { throw new RangeError("a division by zero"); }
      cdf = function (point) { return sure(Math.expm1(sure(-(point - low) / scale))) / whole; };
    } else if (kind === "normal") {
      var mean = numbers[2];
      var sd = numbers[3];
      if (!(sd > 0)) { throw new RangeError("a spread of 0 or less"); }
      var below = normalCdf(low, mean, sd);
      var held = normalCdf(high, mean, sd) - below;
      if (held === 0) { throw new RangeError("a division by zero"); }
      cdf = function (point) { return (normalCdf(point, mean, sd) - below) / held; };
    } else {
      cdf = function (point) { return (point - low) / (high - low); };
    }
    ranged.forEach(function (point) { cuts.push(cdf(point)); });
    var bars = [];
    for (var bin = 0; bin < bins; bin += 1) { bars.push(Math.max(cuts[bin + 1] - cuts[bin], 0.0)); }
    var sum = 0.0;
    bars.forEach(function (one) { sum += one; });
    var shares = sum > 0 ? bars.map(function (one) { return one / sum; }) : bars;
    return { edges: ranged, density: shares, hazard: hazards(shares) };
  }
  function finiteNumber(value) { return typeof value === "number" && isFinite(value); }
  // **A draw's histogram and its hazard** (variation.profile, ported): `shape` as a card's drawn
  // side holds it ({shape, numbers, values, weights}, variation.shaped) -- a non-aging wait's
  // shortest and longest, its decay derived as NonAging.between derives it; a uniform's ends; a
  // normal's mean, spread and cut, an end it lacks UNCUT spreads from its mean; a list's values or
  // a weighted set's -- in `bins` bins (PROFILE_BINS). {edges, density, hazard}; no bars for
  // anything else, or where Python's arithmetic fails.
  function profile(shape, bins) {
    var count = bins === undefined ? PROFILE_BINS : bins;
    if (!shape || typeof shape !== "object") { return noBars(); }
    var numbers = shape.numbers || {};
    try {
      if (shape.shape === "list" || shape.shape === "weights") {
        var values = shape.values || [];
        var weights = shape.shape === "weights" ? (shape.weights || []) :
          values.map(function () { return 1.0; });
        return build("listed", [values, weights], count);
      }
      if (shape.shape === "non_aging") {
        var shortest = numbers.shortest;
        var longest = numbers.longest;
        var mean = shortest + (longest - shortest) / NONAGING_DECAY;
        return build("non_aging", [shortest, longest, mean - shortest], count);
      }
      if (shape.shape === "normal") {
        var centre = numbers.mean;
        var sd = numbers.sd;
        var low = finiteNumber(numbers.low) ? numbers.low : centre - UNCUT * sd;
        var high = finiteNumber(numbers.high) ? numbers.high : centre + UNCUT * sd;
        return build("normal", [low, high, centre, sd], count);
      }
      if (shape.shape === "uniform") { return build("uniform", [numbers.low, numbers.high], count); }
    } catch (e) {
      return noBars();
    }
    return noBars();
  }
  // **The least and the most a draw gives** [least, most] (variation.bounds_of and values_of): a
  // range's ends, a normal's cut (an end it lacks UNCUT spreads from its mean, as its profile
  // draws it), a list's or a weighted set's least and greatest value drawn (a weight of 0 never
  // is); null for a shape of no numbers.
  function ends(shape) {
    if (!shape || typeof shape !== "object") { return null; }
    var numbers = shape.numbers || {};
    var pair = null;
    if (shape.shape === "non_aging") { pair = [numbers.shortest, numbers.longest]; }
    else if (shape.shape === "uniform") { pair = [numbers.low, numbers.high]; }
    else if (shape.shape === "normal") {
      pair = [finiteNumber(numbers.low) ? numbers.low : numbers.mean - UNCUT * numbers.sd,
              finiteNumber(numbers.high) ? numbers.high : numbers.mean + UNCUT * numbers.sd];
    } else if (shape.shape === "list" || shape.shape === "weights") {
      var values = shape.values || [];
      var weights = shape.weights || [];
      var drawn = values.filter(function (value, at) {
        return finiteNumber(value) && (shape.shape === "list" || weights[at] > 0);
      });
      if (drawn.length) { pair = [Math.min.apply(null, drawn), Math.max.apply(null, drawn)]; }
    }
    if (!pair || !finiteNumber(pair[0]) || !finiteNumber(pair[1])) { return null; }
    return [Math.min(pair[0], pair[1]), Math.max(pair[0], pair[1])];
  }

  // --- Kinds 1 and 2: the trial timeline, its variants, and the declared distribution --------

  // Display choices (the design's section 7: "lane, padding and pane sizes", "the axis-break
  // threshold and the hatching"), never a number a task needs: the bar's height; a timeout's
  // blank's and a grace's strip's; a mark's tick above the bar; the axis's gap under it and its
  // ticks; a row's gap; what is drawn to scale -- a limit or a timeout while the axis it needs is
  // at most FAR times the trial's own, past that behind an axis break, BREAK px wide, with STUB px
  // of what lies beyond it; and the hatching's pitch.
  var BAR_H = 18;
  // Every drawing's side margin: nothing it writes stands flush with its sides, where it would read
  // as cut at the pane's edge.
  var INSET = CLEAR;
  var BLANK_H = 10;
  var STRIP_H = 8;
  var TICK = 5;
  var AXIS_GAP = 3;
  var AXIS_TICK = 3;
  var ROW_GAP = 5;
  var FAR = 1.5;
  var BREAK = 12;
  var STUB = 18;
  var HATCH = 5;
  // The axis's steps, in seconds, the first whose numbers clear each other being used.
  var STEPS = [0.05, 0.1, 0.2, 0.25, 0.5, 1, 2, 5, 10, 15, 30, 60, 120, 300, 600, 1800, 3600];
  var patterns = 0;
  var DOT = " \u00b7 ";

  function own(map, name) { return Boolean(map) && Object.prototype.hasOwnProperty.call(map, name); }
  // A setting's words: its label (the description's `labels`), else its name.
  function labelOf(ctx, name) {
    var labels = ctx.desc && ctx.desc.labels ? ctx.desc.labels : {};
    return own(labels, name) ? labels[name] : String(name);
  }
  function unitOf(ctx, name) {
    var row = typeof name === "string" ? ctx.rows[name] : null;
    return row && row.unit ? " " + row.unit : "";
  }
  function said(ctx, value, name) {
    var row = typeof name === "string" ? ctx.rows[name] : null;
    return figure(value, row || { step: 0.01 }) + unitOf(ctx, name);
  }
  // A reference's number in `made` ({values, shapes, drawn}): a literal as itself, a setting's
  // finite value, else null.
  function numberIn(ref, made) {
    if (typeof ref === "number") { return isFinite(ref) ? ref : null; }
    if (typeof ref !== "string" || !made || !own(made.values, ref)) { return null; }
    var value = made.values[ref];
    return finiteNumber(value) ? value : null;
  }
  // How long a timed state takes in `made`: {least, most, drawn}, a drawn setting from its draw's
  // ends, else its value; null where it holds no number.
  function spanIn(ref, made) {
    if (typeof ref === "string" && made && made.drawn && made.drawn[ref]) {
      var pair = ends(made.shapes ? made.shapes[ref] : null);
      if (pair) { return { least: Math.max(0, pair[0]), most: Math.max(0, pair[1]), drawn: true }; }
    }
    var value = numberIn(ref, made);
    return value === null ? null : { least: Math.max(0, value), most: Math.max(0, value), drawn: false };
  }
  // The words of a span: "1.00 s", "0.75 - 1.25 s", "up to 2.00 s".
  function spanWords(ctx, span, ref, upTo) {
    var row = typeof ref === "string" ? ctx.rows[ref] : null;
    var shown = span.drawn && span.most > span.least ?
      figure(span.least, row || { step: 0.01 }) + "\u2013" + figure(span.most, row || { step: 0.01 }) +
        unitOf(ctx, ref) :
      said(ctx, span.most, ref);
    return upTo ? ctx.words.timeline.up_to + " " + shown : shown;
  }
  // Every setting a timeline reads: each state's time and limit, each branch's timeout.
  function readsOf(line) {
    var names = [];
    var add = function (name) { if (typeof name === "string" && names.indexOf(name) === -1) { names.push(name); } };
    (line.path || []).forEach(function (step) {
      if (step.time) { add(step.time.setting); add(step.time.limit); }
    });
    (line.branches || []).forEach(function (branch) { add(branch.then); });
    return names;
  }
  // **Which trial a kind draws** (the design's Q2: one correct trial; the catch trial for the
  // catch settings and shares only): `timeline` the trial no special plays that reads the
  // setting focused (else the first such), `timeline-catch` the focused share's own catch trial,
  // else the first catch trial that reads it, else the first catch trial. A catch trial is a
  // special's whose trial ends otherwise than the normal one does. Names in sorted order, as the
  // description arrives.
  function chooseLine(ctx, catchOnly) {
    var lines = ctx.desc && ctx.desc.timelines ? ctx.desc.timelines : {};
    var names = Object.keys(lines).sort();
    var specials = ctx.desc && ctx.desc.specials ? ctx.desc.specials : [];
    var played = {};
    specials.forEach(function (special) { played[special.structure] = special; });
    var normal = names.filter(function (name) { return !played[name]; });
    var want = ctx.focus || ctx.opened;
    var reading = function (name) { return readsOf(lines[name]).indexOf(want) !== -1; };
    if (!catchOnly) {
      var pool = normal.concat(names.filter(function (name) { return played[name]; }));
      var found = pool.filter(reading)[0] || normal[0] || names[0];
      return found === undefined ? null : found;
    }
    var outcome = normal.length ? lines[normal[0]].outcome : null;
    var catches = [];
    specials.forEach(function (special) {
      var name = special.structure;
      if (own(lines, name) && lines[name].outcome !== outcome && catches.indexOf(name) === -1) { catches.push(name); }
    });
    var focused = specials.filter(function (special) { return special.share === want; })[0];
    if (focused && catches.indexOf(focused.structure) !== -1) { return focused.structure; }
    return catches.filter(reading)[0] || catches[0] || null;
  }

  // The hatching of an "up to" wait, quiet or opened: one `pattern` per drawing, its id unique on
  // the page; its ground and lines in the page's tokens.
  function hatchFor(ctx, opened) {
    patterns += 1;
    var id = "wlx-hatch-" + patterns;
    var defs = ctx.svg.querySelector(":scope > defs") || ctx.svg.insertBefore(svgNode("defs"), ctx.svg.firstChild);
    var pattern = svgNode("pattern", { id: id, width: HATCH, height: HATCH, patternUnits: "userSpaceOnUse",
                                       patternTransform: "rotate(45)" });
    pattern.appendChild(svgNode("rect", { "class": "hatch-ground" + (opened ? " open" : ""), x: 0, y: 0,
                                          width: HATCH, height: HATCH }));
    pattern.appendChild(svgNode("line", { "class": "hatch" + (opened ? " open" : ""), x1: 0, y1: 0, x2: 0,
                                          y2: HATCH }));
    defs.appendChild(pattern);
    return "url(#" + id + ")";
  }
  // The axis's step: the first of STEPS whose numbers, "12" or "0.25", clear each other.
  function axisStep(ctx, scale, most) {
    for (var at = 0; at < STEPS.length; at += 1) {
      var step = STEPS[at];
      var widest = ctx.measure(figure(Math.floor(most / step) * step, { step: step }) + " " +
                               ctx.words.timeline.seconds, "num").w;
      if (step * scale >= widest + 2 * CLEAR) { return step; }
    }
    return STEPS[STEPS.length - 1];
  }
  // An axis break: two short slants at `x`, `half` above and below `y`.
  function breakAt(ctx, x, y, half) {
    [0, 4].forEach(function (off) {
      ctx.shape("line", { x1: x + off - 2, y1: y + half, x2: x + off + 2, y2: y - half }, "break");
    });
  }

  // **The trial timeline** (the design's section 5.2, item 1; the PI: "the timing ones show a
  // timeline for a trial and indicate where the parameter selected affects"): one trial of the
  // description's `timelines`, as a bar in seconds, one segment per path state named by its
  // setting's label. A fixed wait is solid; an "up to" wait hatched; a drawn wait solid to its
  // least and lighter to its most. The setting focused is teal -- its segment, its tick, its
  // limit or its timeout's blank -- labeled with its value, and under a draft the value in force
  // a quiet dashed outline. A zero-length state is a tick, labeled in an upper lane with every
  // mark struck there ("array on . go cue"); a state's marks are ticks above its end. Errors drop
  // below, each "<outcome> -> timeout <figure> s". A limit is a tick past its hold, and what lies
  // far past the trial (FAR) stands behind an axis break. `mode` "allowance" draws the graces'
  // strip under the holds instead of the errors.
  function drawTimeline(ctx, catchOnly, mode) {
    var words = ctx.words.timeline;
    var name = chooseLine(ctx, catchOnly);
    var line = name === null ? null : ctx.desc.timelines[name];
    if (!line) { return { height: 0 }; }
    var reads = readsOf(line);
    var tolerances = mode === "allowance" ? line.tolerances || {} : {};
    Object.keys(tolerances).sort().forEach(function (kind) {
      if (typeof tolerances[kind] === "string" && reads.indexOf(tolerances[kind]) === -1) { reads.push(tolerances[kind]); }
    });
    var want = ctx.focus && reads.indexOf(ctx.focus) !== -1 ? ctx.focus : ctx.opened;
    var drafted = (ctx.drafted || []).indexOf(want) !== -1;
    var made = ctx.merged;
    var W = ctx.width;
    var L = INSET;
    var R = W - INSET;
    var key = [];

    // The states, in seconds from the trial's start; a state that holds no number is drawn a
    // tenth of the trial long, its words alone.
    var known = 0;
    var steps = (line.path || []).map(function (step) {
      var time = step.time || {};
      var span = spanIn(time.setting, made);
      if (span) { known += span.most; }
      return { state: step.state, kind: time.kind, setting: time.setting, limit: time.limit,
               marks: step.marks || [], span: span };
    });
    var t = 0;
    steps.forEach(function (step) {
      step.start = t;
      step.most = step.span ? step.span.most : (known > 0 ? known / 10 : 1);
      step.least = step.span ? step.span.least : step.most;
      step.zero = step.span !== null && step.most === 0;
      t += step.most;
      step.end = t;
    });
    var trial = t > 0 ? t : 1;

    // What lies past the trial: the focused limit's tick (or the focused hold's), the timeout's
    // blank where the timeout is focused. Drawn to scale while the axis they need is at most FAR
    // times the trial; past that, behind an axis break.
    var limits = [];
    steps.forEach(function (step) {
      if (step.limit === null || step.limit === undefined) { return; }
      if (step.limit !== want && step.setting !== want) { return; }
      var value = numberIn(step.limit, made);
      if (value === null) { return; }
      limits.push({ step: step, ref: step.limit, at: step.start + Math.max(0, value), value: value,
                    open: step.limit === want,
                    was: numberIn(step.limit, ctx.inForce) });
    });
    var errors = mode === "allowance" ? [] : errorsOf(ctx, line, steps, made);
    var blankRef = null;
    errors.forEach(function (error) { if (error.then === want) { blankRef = error.then; } });
    var blank = blankRef === null ? null : Math.max(0, numberIn(blankRef, made) || 0);
    var extents = limits.map(function (limit) { return limit.at; });
    if (blank !== null) { extents.push(blank); }
    var axis = trial;
    extents.forEach(function (end) { if (end <= FAR * trial) { axis = Math.max(axis, end); } });
    var far = extents.some(function (end) { return end > axis; });
    var farLimit = limits.some(function (limit) { return limit.at > axis; });
    var plotEnd = far ? R - BREAK - STUB : R;
    var scale = (plotEnd - L) / axis;
    var x = function (seconds) { return L + Math.min(seconds, axis) * scale; };
    var farX = R - 1;
    var placeAt = function (seconds) { return seconds > axis ? farX : x(seconds); };
    errors.forEach(function (error) {
      error.xs = error.steps.map(function (step) { return (x(step.start) + x(step.end)) / 2; });
    });

    // The labels above the bar: each end where marks are struck, and the words of each.
    var probe = ctx.measure("Mg", "");
    var lineH = probe.h;
    var edges = [];
    var edgeAt = function (seconds) {
      for (var at = 0; at < edges.length; at += 1) {
        if (Math.abs(edges[at].t - seconds) <= 1e-9 * Math.max(1, trial)) { return edges[at]; }
      }
      var edge = { t: seconds, marks: [], zero: [] };
      edges.push(edge);
      return edge;
    };
    steps.forEach(function (step) {
      var edge = edgeAt(step.end);
      step.marks.forEach(function (mark) { if (edge.marks.indexOf(mark) === -1) { edge.marks.push(mark); } });
      if (step.zero) { edge.zero.push(step); }
    });
    var nameOf = function (step) {
      return typeof step.setting === "string" ? labelOf(ctx, step.setting) : String(step.state);
    };
    var focusWords = function (step) {
      if (!step.span) { return nameOf(step) + (typeof step.setting === "string" ? " " + figure(null) : ""); }
      return nameOf(step) + " " + spanWords(ctx, step.span, step.setting, step.kind === "up_to");
    };
    var focused = steps.filter(function (step) { return step.setting === want; })[0];
    var digit = ctx.measure("9", "marker");
    // Every label above the bar, in the order placed: the focused limit's, the focused state's
    // (inside its room, the row over its segment, where it fits), each zero-length state's marks,
    // every other state's name -- or, for a name `chipped` (one that fits nowhere above), a
    // number in a lane where even a digit cannot stand inside its segment -- then the marks at
    // the focused state's ends.
    var upper = function (barTop, chipped, order) {
      var room = function (step) {
        return { x0: x(step.start), x1: x(step.end), y0: barTop - TICK - 1 - (lineH + 2 * SPARE), y1: barTop - TICK - 1 };
      };
      var middle = function (step) { return { x: (x(step.start) + x(step.end)) / 2, y: barTop }; };
      var list = [];
      limits.forEach(function (limit) {
        if (limit.open) {
          list.push({ role: "limit", words: labelOf(ctx, limit.ref) + " " + said(ctx, limit.value, limit.ref), cls: "strong",
                      anchor: { x: placeAt(limit.at), y: barTop - TICK }, attrs: { "data-limit": limit.ref } });
        }
      });
      if (focused && !focused.zero) {
        list.push({ role: "focus", words: focusWords(focused), cls: "strong", anchor: middle(focused),
                    inside: room(focused), attrs: { "data-state": focused.state, "data-open": "true" } });
      }
      edges.forEach(function (edge) {
        if (!edge.zero.length) { return; }
        var open = edge.zero.some(function (step) { return step.setting === want; });
        var marks = edge.marks.length ? edge.marks.join(DOT) : edge.zero.map(nameOf).join(DOT);
        var struck = open ? edge.zero.filter(function (step) { return step.setting === want; }).map(focusWords)[0] +
          DOT + marks : marks;
        list.push({ role: "zero", words: struck, cls: open ? "strong" : "ink", anchor: { x: x(edge.t), y: barTop - TICK },
                    attrs: { "data-state": edge.zero.map(function (step) { return step.state; }).join(" "),
                             "data-zero": "true" } });
      });
      steps.forEach(function (step) {
        if (step === focused || step.zero) { return; }
        if (!chipped[step.state]) {
          list.push({ role: "name", step: step, words: nameOf(step), cls: "", anchor: middle(step), inside: room(step),
                      attrs: { "data-state": step.state } });
        } else if (x(step.end) - x(step.start) < digit.w + 2) {
          list.push({ role: "chip", step: step, words: "9", cls: "marker", anchor: middle(step), attrs: { "data-state": step.state } });
        }
      });
      edges.forEach(function (edge) {
        if (edge.zero.length || !edge.marks.length || !focused || focused.zero) { return; }
        if (Math.abs(edge.t - focused.start) > 1e-9 * trial && Math.abs(edge.t - focused.end) > 1e-9 * trial) { return; }
        list.push({ role: "marks", words: edge.marks.join(DOT), cls: "", anchor: { x: x(edge.t), y: barTop - TICK },
                    attrs: { "data-marks": "true" } });
      });
      var rank = function (item) { return order.indexOf(item.role === "chip" ? "name" : item.role); };
      list.forEach(function (item, at) { item.at = at; item.high = item.role === "zero" && order.high; });
      list.sort(function (a, b) { return rank(a) - rank(b) || a.at - b.at; });
      return list;
    };
    var options = { apart: true };
    var sizedOf = function (list) {
      return list.map(function (item) {
        var size = ctx.measure(item.words, item.cls);
        return { text: item.words, w: size.w, h: size.h, anchor: item.anchor, inside: item.inside || null,
                 marker: { w: digit.w, h: digit.h }, high: item.high };
      });
    };
    // For each order tried, which names fit nowhere above (each becomes a number in its segment),
    // then where everything goes at a bar standing far down; kept, the order that numbers or
    // leaves out the fewest words, the focused and zero-length ones counting most, then the
    // lowest; then the drawing moved up to its highest label.
    var BASE = 1000;
    var reach = { x0: L, x1: R, y0: BASE - 12 * (lineH + CLEAR), y1: BASE - 1 };
    var orders = [["limit", "focus", "name", "zero", "marks"], ["limit", "focus", "zero", "name", "marks"],
                  ["limit", "focus", "zero", "name", "marks"], ["limit", "focus", "marks", "zero", "name"],
                  ["limit", "focus", "marks", "zero", "name"]];
    orders[1].high = true;
    orders[4].high = true;
    var best = null;
    orders.forEach(function (order) {
      var chipped = {};
      var trying = upper(BASE, chipped, order);
      place(sizedOf(trying), reach, options).forEach(function (spot, at) {
        if (trying[at].role === "name" && spot.marker !== null) { chipped[trying[at].step.state] = true; }
      });
      var laid = upper(BASE, chipped, order);
      var top = BASE - TICK;
      var cost = Object.keys(chipped).length;
      place(sizedOf(laid), reach, options).forEach(function (spot, at) {
        if (spot.lane !== null) { top = Math.min(top, spot.y); }
        if (spot.marker !== null) { cost += laid[at].role === "name" || laid[at].role === "chip" ? 1 : 10; }
      });
      if (!best || cost < best.cost || (cost === best.cost && top > best.top)) {
        best = { cost: cost, top: top, chipped: chipped, order: order };
      }
    });
    var chipped = best.chipped;
    var barTop = BASE - best.top + 1;
    var barBottom = barTop + BAR_H;
    var items = upper(barTop, chipped, best.order);
    var spots = place(sizedOf(items), { x0: L, x1: R, y0: 0, y1: barTop - 1 }, options);
    // The numbers, left to right: every label drawn as a marker, every name in its segment.
    var numbered = [];
    spots.forEach(function (spot, at) {
      if ((spot.marker !== null || items[at].role === "chip") && spot.lane !== null) {
        numbered.push({ x: items[at].anchor.x, item: items[at], spot: spot });
      }
    });
    steps.forEach(function (step) {
      if (chipped[step.state] && x(step.end) - x(step.start) >= digit.w + 2) {
        numbered.push({ x: (x(step.start) + x(step.end)) / 2, step: step });
      }
    });
    numbered.sort(function (a, b) { return a.x - b.x; });
    var counted = ctx.key.filter(function (one) { return one.marker !== undefined; }).length;
    numbered.forEach(function (one, at) { one.number = counted + at + 1; });
    var labelled = 0;
    var drawLabel = function (words, cls, spot, attrs) {
      var tag = "t" + labelled;
      labelled += 1;
      var made = ctx.text(spot.x, spot.y, words, cls);
      made.setAttribute("data-label", tag);
      Object.keys(attrs || {}).forEach(function (name) { made.setAttribute(name, attrs[name]); });
      if (spot.leader) {
        var lead = ctx.shape("line", { x1: spot.leader[0], y1: spot.leader[1], x2: spot.leader[2], y2: spot.leader[3] }, "leader");
        lead.setAttribute("data-label", tag);
      }
    };
    spots.forEach(function (spot, at) {
      var item = items[at];
      var number = numbered.filter(function (one) { return one.item === item; })[0];
      if (number) { drawLabel(String(number.number), "marker", spot, item.attrs); }
      else if (spot.marker === null && item.role !== "chip") { drawLabel(item.words, item.cls, spot, item.attrs); }
      else {
        key.push({ swatch: item.role === "zero" || item.role === "marks" ? "tick" : "", keep: true,
                   words: item.role === "chip" ? nameOf(item.step) : item.words });
      }
    });
    numbered.forEach(function (one) {
      var words = one.step ? nameOf(one.step) : (one.item.role === "chip" ? nameOf(one.item.step) : one.item.words);
      ctx.key.push({ marker: one.number, words: words });
    });

    // The bar: each state's segment, the focused one teal; a zero-length state a tick through it.
    var anyHatch = false;
    var anyDrawn = false;
    steps.forEach(function (step) {
      if (step.zero) { return; }
      var open = step.setting === want;
      var x0 = x(step.start);
      var x1 = x(step.end);
      var attrs = { x: x0, y: barTop, width: Math.max(0, x1 - x0), height: BAR_H, "data-state": step.state };
      if (step.kind === "up_to") {
        anyHatch = true;
        var hatched = ctx.shape("rect", attrs, "seg hatched" + (open ? " open" : ""));
        hatched.style.fill = hatchFor(ctx, open);
      } else if (step.span && step.span.drawn && step.most > step.least) {
        anyDrawn = true;
        var split = x(step.start + step.least);
        ctx.shape("rect", { x: x0, y: barTop, width: Math.max(0, split - x0), height: BAR_H, "data-state": step.state,
                            "data-part": "least" }, "seg" + (open ? " open" : ""));
        ctx.shape("rect", { x: split, y: barTop, width: Math.max(0, x1 - split), height: BAR_H, "data-state": step.state,
                            "data-part": "rest" }, "seg rest" + (open ? " open" : ""));
      } else {
        ctx.shape("rect", attrs, "seg" + (open ? " open" : ""));
      }
      if (open && drafted) {
        ctx.shape("rect", { x: x0, y: barTop - 1, width: Math.max(0, x1 - x0), height: BAR_H + 2 }, "draft");
      }
    });
    edges.forEach(function (edge) {
      var at = x(edge.t);
      if (edge.zero.length) {
        var open = edge.zero.some(function (step) { return step.setting === want; });
        ctx.shape("line", { x1: at, y1: barTop - TICK, x2: at, y2: barBottom, "data-state":
                            edge.zero.map(function (step) { return step.state; }).join(" ") },
                  "tick zero" + (open ? " open" : ""));
      } else if (edge.marks.length) {
        ctx.shape("line", { x1: at, y1: barTop - TICK, x2: at, y2: barTop }, "tick");
      }
    });
    // A name that fits nowhere above: its number inside its segment, on a chip of the quiet fill.
    numbered.forEach(function (one) {
      if (!one.step) { return; }
      var size = ctx.measure(String(one.number), "marker");
      ctx.shape("rect", { x: one.x - size.w / 2 - 2, y: barTop + 1, width: size.w + 4, height: BAR_H - 2 }, "fill");
      var made = ctx.text(one.x - size.w / 2, barTop + (BAR_H - size.h) / 2, String(one.number), "marker");
      made.setAttribute("data-state", one.step.state);
    });
    // The value in force under a draft of the focused state: a quiet dashed outline.
    steps.forEach(function (step) {
      if (step.setting !== want || !drafted) { return; }
      var was = spanIn(step.setting, ctx.inForce);
      if (!was) { return; }
      var from = x(step.start);
      var to = x(step.start + was.most);
      if (to - from < 0.5) {
        ctx.shape("line", { x1: from, y1: barTop - TICK, x2: from, y2: barBottom, "data-force": step.state }, "force");
      } else {
        ctx.shape("rect", { x: from, y: barTop, width: to - from, height: BAR_H, "data-force": step.state }, "force");
      }
      key.push({ swatch: "force", keep: true, words: words.in_force + " " + spanWords(ctx, was, step.setting, step.kind === "up_to") });
    });
    // Each limit: a tick past its hold, through the bar's height and above it.
    limits.forEach(function (limit) {
      var at = placeAt(limit.at);
      ctx.shape("line", { x1: at, y1: barTop - TICK, x2: at, y2: barBottom, "data-limit": limit.ref,
                          "data-far": limit.at > axis ? "true" : "false" }, "limit" + (limit.open ? " open" : ""));
      if (!limit.open) { key.push({ swatch: "limit", keep: true, words: labelOf(ctx, limit.ref) + " " + said(ctx, limit.value, limit.ref) }); }
      if (limit.open && drafted && limit.was !== null) {
        var was = placeAt(limit.step.start + Math.max(0, limit.was));
        ctx.shape("line", { x1: was, y1: barTop - TICK, x2: was, y2: barBottom, "data-force": limit.ref }, "force");
        key.push({ swatch: "force", keep: true, words: words.in_force + " " + said(ctx, limit.was, limit.ref) });
      }
    });

    // The axis, in seconds, under the bar: a hairline, a tick each step, each number where it
    // clears the last; broken where something lies far past the trial.
    var axisY = barBottom + AXIS_GAP;
    var step = axisStep(ctx, scale, axis);
    var drops = [];
    errors.forEach(function (error) { drops = drops.concat(error.xs); });
    ctx.shape("line", { x1: L, y1: axisY, x2: far ? plotEnd : R, y2: axisY }, "hair axis");
    if (farLimit) {
      breakAt(ctx, plotEnd + BREAK / 2 - 2, axisY, 4);
      ctx.shape("line", { x1: plotEnd + BREAK, y1: axisY, x2: R, y2: axisY }, "hair axis");
    }
    var numberTop = axisY + AXIS_TICK + 1;
    var numberBottom = axisY + AXIS_TICK;
    var clears = function (box, last) {
      return box.x0 >= L && box.x1 <= R && (!last || box.x0 >= last.x1 + CLEAR) &&
        !drops.some(function (dropX) { return dropX >= box.x0 - 3 && dropX <= box.x1 + 3; });
    };
    var numbers = [];
    for (var n = 0; n * step <= axis + 1e-9; n += 1) {
      var tx = x(n * step);
      ctx.shape("line", { x1: tx, y1: axisY, x2: tx, y2: axisY + AXIS_TICK }, "hair");
      var text = figure(n * step, { step: step });
      var size = ctx.measure(text, "num");
      var left = clamp(tx - size.w / 2, L, R - size.w);
      var box = boxAt(left, numberTop, size.w, size.h);
      if (clears(box, numbers[numbers.length - 1])) { numbers.push({ text: text, x: tx, x0: box.x0, x1: box.x1 }); }
    }
    // The unit on the last number shown, where it still clears; on none where it cannot.
    var lastShown = numbers[numbers.length - 1];
    if (lastShown) {
      var unit = lastShown.text + " " + words.seconds;
      var wide = ctx.measure(unit, "num");
      var at = clamp(lastShown.x - wide.w / 2, L, R - wide.w);
      if (clears(boxAt(at, numberTop, wide.w, wide.h), numbers[numbers.length - 2])) {
        numbers[numbers.length - 1] = { text: unit, x: lastShown.x, x0: at, x1: at + wide.w };
      }
    }
    numbers.forEach(function (one) {
      ctx.text(one.x0, numberTop, one.text, "num axisnum");
      numberBottom = numberTop + ctx.measure(one.text, "num").h;
    });
    var bottom = Math.max(numberBottom, numberTop + lineH);

    if (mode === "allowance") {
      bottom = drawAllowance(ctx, steps, tolerances, want, x, bottom + ROW_GAP, made, key);
    } else {
      bottom = drawErrors(ctx, errors, barBottom, bottom + ROW_GAP, want);
      if (blank !== null) {
        bottom = drawBlank(ctx, blankRef, blank, x, axis, plotEnd, R, bottom + ROW_GAP, drafted, key);
      }
    }
    var struck = edges.filter(function (edge) { return edge.marks.length; })
      .sort(function (a, b) { return a.t - b.t; });
    if (struck.length) {
      key.push({ swatch: "tick", words: words.marks });
      struck.forEach(function (edge, at) {
        key.push({ plain: true, words: edge.marks.join(DOT) + (at < struck.length - 1 ? ";" : "") });
      });
    }
    if (anyHatch) { key.unshift({ swatch: "hatch", words: words.hatched }); }
    if (anyDrawn) { key.unshift({ swatch: "rest", words: words.drawn }); }
    return { height: bottom + 2, caption: mode === "allowance" ? undefined : line.title, key: key, reads: reads };
  }

  // **The errors of a trial**: each branch to a timeout off a state that lasts (a zero-length
  // state lasts no frame, so nothing leaves it), its outcomes joined by state and timeout, then
  // errors of the same words from several states one error with a drop from each.
  function errorsOf(ctx, line, steps, made) {
    var found = [];
    (line.branches || []).forEach(function (branch) {
      if (branch.then === null || branch.then === undefined) { return; }
      var step = steps.filter(function (one) { return one.state === branch.from; })[0];
      if (!step || step.zero) { return; }
      var group = found.filter(function (one) { return one.step === step && one.then === branch.then; })[0];
      if (!group) {
        group = { step: step, then: branch.then, outcomes: [] };
        found.push(group);
      }
      if (group.outcomes.indexOf(branch.outcome) === -1) { group.outcomes.push(branch.outcome); }
    });
    var errors = [];
    found.forEach(function (group) {
      var value = numberIn(group.then, made);
      var words = group.outcomes.join(DOT) + " \u2192 " + ctx.words.timeline.timeout + " " +
        (value === null ? figure(null) : said(ctx, value, group.then));
      var same = errors.filter(function (one) { return one.words === words; })[0];
      if (same) { same.steps.push(group.step); }
      else { errors.push({ steps: [group.step], then: group.then, words: words, xs: [] }); }
    });
    return errors;
  }
  // The errors drawn: each a drop from the bar to its words, from the middle of each state it
  // leaves; the rows in the order the drops stand, the words at the left with an elbow to the
  // drops, or a lone drop ending on them; where a drop would pass through another's words, every
  // error is numbered at its drops and its words a row, numbered.
  function drawErrors(ctx, errors, barBottom, top, want) {
    if (!errors.length) { return top - ROW_GAP; }
    var W = ctx.width - INSET;
    var most = function (error) { return Math.max.apply(null, error.xs); };
    var least = function (error) { return Math.min.apply(null, error.xs); };
    errors.sort(function (a, b) { return most(a) - most(b); });
    var rows = errors.map(function (error, at) {
      var size = ctx.measure(error.words, "");
      return { error: error, w: size.w, h: size.h, y: top + at * (size.h + ROW_GAP),
               states: error.steps.map(function (step) { return step.state; }).join(" ") };
    });
    var fits = rows.every(function (row, at) {
      if (INSET + row.w > W) { return false; }
      if (row.error.xs.length > 1 && least(row.error) <= INSET + row.w - 1) { return false; }
      var reach = Math.max(INSET + row.w, most(row.error));
      return rows.slice(at + 1).every(function (deeper) { return least(deeper.error) > reach + CLEAR; });
    });
    var open = errors.some(function (error) { return error.then === want; });
    var cls = "drop" + (open ? " open" : "");
    if (fits) {
      rows.forEach(function (row) {
        var made = ctx.text(INSET, row.y, row.error.words, open ? "ink" : "");
        made.setAttribute("data-error", row.states);
        var middle = row.y + row.h / 2;
        var far = most(row.error);
        if (least(row.error) > INSET + row.w - 1) {
          var d = row.error.xs.map(function (dropX) { return "M " + dropX + " " + barBottom + " V " + middle; }).join(" ");
          ctx.shape("path", { d: d + " M " + far + " " + middle + " H " + Math.min(far, INSET + row.w + 3),
                              "data-error": row.states }, cls);
        } else {
          var on = ctx.shape("line", { x1: far, y1: barBottom, x2: far, y2: row.y, "data-error": row.states },
                             cls + " leader");
          on.setAttribute("data-label", "error-" + row.states);
          made.setAttribute("data-label", "error-" + row.states);
        }
      });
      return rows[rows.length - 1].y + rows[rows.length - 1].h;
    }
    var counted = ctx.key.filter(function (item) { return item.marker !== undefined; }).length;
    var digit = ctx.measure("9", "marker");
    var numbersY = top;
    rows.forEach(function (row, at) {
      var number = String(counted + at + 1);
      var size = ctx.measure(number, "marker");
      row.error.xs.forEach(function (dropX) {
        ctx.shape("line", { x1: dropX, y1: barBottom, x2: dropX, y2: numbersY, "data-error": row.states }, cls);
        ctx.text(clamp(dropX - size.w / 2, INSET, W - size.w), numbersY + 1, number, "marker");
      });
    });
    var y = numbersY + digit.h + ROW_GAP;
    rows.forEach(function (row, at) {
      var listed = String(counted + at + 1) + "  " + row.error.words;
      var size = ctx.measure(listed, "");
      var made = ctx.text(INSET, y, listed, open ? "ink" : "");
      made.setAttribute("data-error", row.states);
      y += size.h + ROW_GAP;
    });
    return y - ROW_GAP;
  }
  // The timeout's blank, where the timeout is focused: every error's blank together, one teal bar
  // its length from the axis's start, broken where it runs far past the trial; its words above it.
  function drawBlank(ctx, ref, seconds, x, axis, plotEnd, R, top, drafted, key) {
    var words = labelOf(ctx, ref) + " " + said(ctx, seconds, ref);
    var size = ctx.measure(words, "strong");
    var label = ctx.text(INSET, top, words, "strong");
    label.setAttribute("data-blank", ref);
    var y = top + size.h + 3;
    var tall = BLANK_H;
    if (seconds > axis) {
      ctx.shape("rect", { x: INSET, y: y, width: Math.max(0, plotEnd - INSET), height: tall, "data-blank": ref }, "seg open");
      breakAt(ctx, plotEnd + BREAK / 2 - 2, y + tall / 2, tall / 2 + 3);
      ctx.shape("rect", { x: plotEnd + BREAK, y: y, width: Math.max(0, R - plotEnd - BREAK), height: tall,
                          "data-blank": ref }, "seg open");
    } else {
      ctx.shape("rect", { x: INSET, y: y, width: Math.max(0, x(seconds) - INSET), height: tall, "data-blank": ref }, "seg open");
    }
    if (drafted) {
      var was = numberIn(ref, ctx.inForce);
      if (was !== null) {
        var to = was > axis ? R : x(was);
        ctx.shape("rect", { x: INSET, y: y, width: Math.max(0, to - INSET), height: tall, "data-force": ref }, "force");
        key.push({ swatch: "force", keep: true, words: ctx.words.timeline.in_force + " " + said(ctx, was, ref) });
      }
    }
    return y + tall;
  }
  // **The allowance strip** (the design's section 5.2, item 1's variant for the graces): under
  // every hold, for each grace, the gap a lost eye may last without ending the hold -- its length
  // to scale, centered in the hold and kept inside the drawing, a tick where it is 0 -- the grace
  // focused teal, each row named by its setting with its value.
  function drawAllowance(ctx, steps, tolerances, want, x, top, made, key) {
    var holds = steps.filter(function (step) { return step.kind === "hold" && !step.zero; });
    var y = top;
    Object.keys(tolerances).sort().forEach(function (kind) {
      var ref = tolerances[kind];
      var value = numberIn(ref, made);
      var open = ref === want;
      var words = labelOf(ctx, ref) + " " + (value === null ? figure(null) : said(ctx, value, ref));
      var size = ctx.measure(words, open ? "strong" : "");
      var label = ctx.text(INSET, y, words, open ? "strong" : "");
      label.setAttribute("data-grace", ref);
      var rowY = y + size.h + 4;
      holds.forEach(function (step) {
        var x0 = x(step.start);
        var x1 = x(step.end);
        ctx.shape("rect", { x: x0, y: rowY, width: Math.max(0, x1 - x0), height: STRIP_H, "data-state": step.state }, "seg");
        if (value === null) { return; }
        var length = Math.max(0, value) * (x(1) - x(0));
        var centre = (x0 + x1) / 2;
        if (length < 1) {
          ctx.shape("line", { x1: centre, y1: rowY - 2, x2: centre, y2: rowY + STRIP_H + 2, "data-grace": ref,
                              "data-state": step.state }, "tick" + (open ? " open" : ""));
        } else {
          ctx.shape("rect", { x: clamp(centre - length / 2, x(0), Math.max(x(0), ctx.width - INSET - length)), y: rowY,
                              width: Math.min(length, ctx.width - INSET - x(0)), height: STRIP_H, "data-grace": ref,
                              "data-state": step.state }, "gap" + (open ? " open" : ""));
        }
      });
      if (open && (ctx.drafted || []).indexOf(ref) !== -1) {
        var was = numberIn(ref, ctx.inForce);
        if (was !== null) { key.push({ swatch: "force", keep: true, words: ctx.words.timeline.in_force + " " + said(ctx, was, ref) }); }
      }
      y = rowY + STRIP_H + 2 + ROW_GAP;
    });
    return y - ROW_GAP;
  }

  // **The declared distribution** (the design's section 5.2, item 2): the setting's draw, from the
  // draft, as web._profile draws it -- bars for the density, each bin's share of the draws, scaled
  // to the tallest; a line for the hazard against a dashed line at 1, flat -- at the drawing's own
  // width, its ends in the setting's own figures, captioned "the declared distribution, not a
  // measurement". Shown only on the drawn side (`draw`).
  function drawDistribution(ctx) {
    var words = ctx.words.timeline;
    var name = ctx.opened;
    var shape = ctx.merged.shapes ? ctx.merged.shapes[name] : null;
    var shown = profile(shape);
    if (!shown.density.length) { return { height: 0, reads: [name] }; }
    var W = ctx.width;
    var L = INSET;
    var R = W - INSET;
    var count = shown.density.length;
    var discrete = shown.edges.length === count;
    var slot = (R - L) / count;
    var width = discrete ? slot * 0.6 : Math.max(1, slot - (slot > 4 ? 1 : 0));
    var tallest = Math.max.apply(null, shown.density) || 1.0;
    var ceiling = Math.max(Math.max.apply(null, shown.hazard), 1.0) || 1.0;
    var title = ctx.measure(words.share, "");
    var y = 0;
    ctx.text(L, y, words.share, "");
    var topA = y + title.h + 3;
    var baseA = topA + 40;
    var at = function (place) { return L + slot * (place + 0.5); };
    shown.density.forEach(function (share, place) {
      var tall = (baseA - topA) * share / tallest;
      ctx.shape("rect", { x: at(place) - width / 2, y: baseA - tall, width: width, height: tall }, "dbar");
    });
    ctx.shape("line", { x1: L, y1: baseA, x2: R, y2: baseA }, "hair");
    var second = ctx.measure(words.hazard, "");
    var titleB = baseA + 8;
    ctx.text(L, titleB, words.hazard, "");
    var topB = titleB + second.h + 3;
    var baseB = topB + 40;
    var flat = baseB - (baseB - topB) / ceiling;
    ctx.shape("line", { x1: L, y1: flat, x2: R, y2: flat }, "flat");
    var flatSize = ctx.measure(words.flat, "");
    var rises = shown.hazard.map(function (rate, place) {
      return [at(place), baseB - (baseB - topB) * rate / ceiling];
    });
    var points = rises.map(function (point) { return point[0].toFixed(2) + "," + point[1].toFixed(2); }).join(" ");
    // "flat" beside its line where the hazard's line and the panel's words leave room: right
    // above, right below, left above, left below; else not written (the line is the key's).
    var heading = boxAt(L, titleB, second.w, second.h);
    var spots = [[R - flatSize.w, flat - 2 - flatSize.h], [R - flatSize.w, flat + 2],
                 [L, flat - 2 - flatSize.h], [L, flat + 2]];
    var spot = spots.filter(function (one) {
      var box = boxAt(one[0], one[1], flatSize.w, flatSize.h);
      if (box.y0 < titleB || box.y1 > baseB + 1 || meets(box, heading, 2)) { return false; }
      for (var seg = 1; seg < rises.length; seg += 1) {
        if (crosses([rises[seg - 1][0], rises[seg - 1][1], rises[seg][0], rises[seg][1]], box, 2)) { return false; }
      }
      return true;
    })[0];
    if (spot) { ctx.text(spot[0], spot[1], words.flat, ""); }
    ctx.shape("polyline", { points: points }, "haz");
    ctx.shape("line", { x1: L, y1: baseB, x2: R, y2: baseB }, "hair");
    var row = ctx.rows[name];
    var first = figure(shown.edges[0], row) + unitOf(ctx, name);
    var lastEdge = shown.edges[shown.edges.length - 1];
    var endsY = baseB + 3;
    var firstSize = ctx.measure(first, "num");
    ctx.text(L, endsY, first, "num");
    if (count > 1 || !discrete) {
      var last = figure(lastEdge, row) + unitOf(ctx, name);
      var lastSize = ctx.measure(last, "num");
      if (R - lastSize.w >= L + firstSize.w + CLEAR) { ctx.text(R - lastSize.w, endsY, last, "num"); }
    }
    var key = [];
    if ((ctx.drafted || []).indexOf(name) !== -1) {
      var was = ctx.inForce.drawn && ctx.inForce.drawn[name] ? ends(ctx.inForce.shapes[name]) : null;
      var value = numberIn(name, ctx.inForce);
      var inForce = was ? spanWords(ctx, { least: was[0], most: was[1], drawn: true }, name, false) :
        value === null ? null : said(ctx, value, name);
      if (inForce !== null) { key.push({ swatch: "force", keep: true, words: words.in_force + " " + inForce }); }
    }
    return { height: endsY + firstSize.h + 2, caption: ctx.words.said, key: key, reads: [name] };
  }

  // --- The screen to scale and the fixation close-up (section 5.2, items 3 and 4) -----------
  //
  // **No average pixels per degree** (the PI, 2026-10-19): every position is D tan per axis
  // (cmOf, demoscreen.cm_of), every disc, window and ring a true-angle circle of its own size
  // about its own place (circle, demoscreen._circle, at onCircleDeg's places,
  // geometry.on_circle_deg), each size forward-calculated at its own place; the only scale is
  // centimeters to pixels, one for the whole panel. Each port is held to Python on a grid in both
  // engines (tests/test_drawings_js.py).

  // demoscreen.CIRCLE_POINTS, held equal by tests/test_drawings_js.py.
  var CIRCLE_POINTS = 64;
  // math.radians' and math.degrees' own factors, so each port rounds as Python does.
  var RAD = Math.PI / 180;
  var DEG = 180 / Math.PI;
  // Display choices, not task numbers: a square's or a cross's side drawn as this many true-angle
  // steps; the most objects an array is drawn with (a draft past a setting's highest still draws,
  // within this); a close-up's gap between its looks and its ground's padding and room for the
  // scale bar; how far a dimension's label is looked for along it, and how far it keeps from
  // every line drawn.
  var EDGE_STEPS = 8;
  var MOST_OBJECTS = 360;
  var LOOK_GAP = 12;
  var GROUND_PAD = 10;
  var BAR_ROOM = 14;
  var LABEL_REACH = 240;
  var LABEL_CLEAR = 4;
  // The drawings' try-out revision's: the most layouts of "Array layouts" drawn (the key says how
  // many more), how far a ring's position number stands out from its disc or its window, and the
  // further step a crowded ring's every other number is set out by.
  var MOST_LAYOUTS = 36;
  var NUMBER_GAP = 3;
  var NUMBER_STEP = 14;
  var HEX = /^#[0-9a-fA-F]{6}$/;

  // **A position in per-axis degrees, as centimeters on `vp`'s panel** from its eye's
  // straight-ahead point, +y up: D tan per axis (demoscreen.cm_of).
  function cmOf(vp, x, y) {
    var d = vp.distance_cm;
    return [d * Math.tan(x * RAD), d * Math.tan(y * RAD)];
  }
  // **cmOf read back**: centimeters from `vp`'s straight-ahead point as per-axis degrees, atan of
  // each over D (demoscreen.degrees_of).
  function degreesOf(vp, xCm, yCm) {
    var d = vp.distance_cm;
    return [Math.atan(xCm / d) * DEG, Math.atan(yCm / d) * DEG];
  }
  // **The position `radius` degrees of true visual angle from (x, y)**, `angle` degrees
  // counter-clockwise from its local rightward axis (geometry.on_circle_deg, line for line): the
  // center's direction, its local rightward and upward axes, the point on the sphere, then
  // per-axis degrees.
  function onCircleDeg(x, y, radius, angle) {
    var ax = x * RAD;
    var ay = y * RAD;
    var cx = Math.sin(ax) * Math.cos(ay);
    var cy = Math.cos(ax) * Math.sin(ay);
    var cz = Math.cos(ax) * Math.cos(ay);
    var norm = Math.sqrt(cx * cx + cy * cy + cz * cz);
    cx = cx / norm; cy = cy / norm; cz = cz / norm;
    var ex = 1.0 - cx * cx;
    var ey = -cx * cy;
    var ez = -cx * cz;
    norm = Math.sqrt(ex * ex + ey * ey + ez * ez);
    ex = ex / norm; ey = ey / norm; ez = ez / norm;
    var ux = cy * ez - cz * ey;
    var uy = cz * ex - cx * ez;
    var uz = cx * ey - cy * ex;
    var r = radius * RAD;
    var t = angle * RAD;
    var along = Math.cos(r);
    var across = Math.sin(r);
    var vx = along * cx + across * (Math.cos(t) * ex + Math.sin(t) * ux);
    var vy = along * cy + across * (Math.cos(t) * ey + Math.sin(t) * uy);
    var vz = along * cz + across * (Math.cos(t) * ez + Math.sin(t) * uz);
    return [Math.atan2(vx, vz) * DEG, Math.atan2(vy, vz) * DEG];
  }
  // **A true circle of `radius` degrees about (x, y)**, its CIRCLE_POINTS points in centimeters on
  // `vp`'s panel (demoscreen._circle); a point 90 degrees or more off the eye's axis meets no
  // panel ahead and is left out.
  function circle(vp, x, y, radius) {
    var points = [];
    for (var k = 0; k < CIRCLE_POINTS; k += 1) {
      var at = onCircleDeg(x, y, radius, 360.0 * k / CIRCLE_POINTS);
      if (Math.abs(at[0]) < 90.0 && Math.abs(at[1]) < 90.0) { points.push(cmOf(vp, at[0], at[1])); }
    }
    return points;
  }
  // A point (u, v) degrees of true angle in the frame a shape is drawn in about (x, y)
  // (viewport.local_true_angle, azimuthal-equidistant): `hypot(u, v)` from it, toward atan2(v, u).
  function localAt(x, y, u, v) {
    var r = Math.sqrt(u * u + v * v);
    return r === 0 ? [x, y] : onCircleDeg(x, y, r, Math.atan2(v, u) * DEG);
  }
  // A position's true eccentricity from straight ahead, degrees (geometry.polar_of_deg's first).
  function eccentricity(x, y) {
    var ax = x * RAD;
    var ay = y * RAD;
    var ux = Math.sin(ax) * Math.cos(ay);
    var uy = Math.cos(ax) * Math.sin(ay);
    var uz = Math.cos(ax) * Math.cos(ay);
    return Math.atan2(Math.hypot(ux, uy), uz) * DEG;
  }

  // A pair of references' numbers in `made` (a position the description gives), else null.
  function pairIn(at, made) {
    if (!at || at.length !== 2) { return null; }
    var x = numberIn(at[0], made);
    var y = numberIn(at[1], made);
    return x === null || y === null ? null : [x, y];
  }
  // **A size at the place it is drawn** (task.size_at): a number as itself; a size scaled by
  // eccentricity (a `scaled` draw, its factor) that factor times the place's true eccentricity.
  function sizeAt(ref, made, at) {
    var shape = typeof ref === "string" && made && made.shapes ? made.shapes[ref] : null;
    if (shape && shape.shape === "scaled" && shape.numbers && finiteNumber(shape.numbers.factor)) {
      return shape.numbers.factor * eccentricity(at[0], at[1]);
    }
    return numberIn(ref, made);
  }
  // Whether `vp`'s eye sees what is shown to `eye`.
  function seenBy(vp, eye) { return vp.eye === "both" || !eye || eye === "both" || eye === vp.eye; }
  // The stereoscope's vergence offset for an eye's half, a rig number the screen carries
  // (drawings._screen's `vergence_half_deg`, the whole-build review's M3), never one stimulus's
  // relation; 0 in direct view and where the screen holds none.
  function vergenceOf(ctx, eye) {
    var screen = ctx.desc && ctx.desc.screen ? ctx.desc.screen : {};
    if ((eye !== "left" && eye !== "right") || !finiteNumber(screen.vergence_half_deg)) { return 0; }
    return screen.vergence_half_deg;
  }
  // **Where `vp`'s eye sees a direction x** (screen._eyes): the left eye's image at x - d/2 + v,
  // the right's at x + d/2 - v, d the disparity, v the vergence offset; x itself in direct view.
  function eyeX(ctx, vp, x, disparity, made) {
    if (vp.eye !== "left" && vp.eye !== "right") { return x; }
    var d = numberIn(disparity, made) || 0;
    var v = vergenceOf(ctx, vp.eye);
    return vp.eye === "left" ? x - d / 2 + v : x + d / 2 - v;
  }
  // The choice a look setting holds in `made`: its words among its row's choices (the box's), else
  // its first.
  function choiceAt(ctx, made, name, count) {
    var row = ctx.rows[name];
    var listed = row && row.choices ? row.choices : [];
    var at = made && typeof made.values[name] === "string" ? listed.indexOf(made.values[name]) : -1;
    return at >= 0 && at < count ? at : 0;
  }
  // **A look as a shape** (the description's `looks`): a look setting's choice held in `made`, or
  // a shape written in the task; null for none.
  function shapeOf(ctx, made, ref) {
    if (ref && typeof ref === "object" && typeof ref.shape === "string") { return ref; }
    var looks = ctx.desc && ctx.desc.looks ? ctx.desc.looks : {};
    var choices = typeof ref === "string" && own(looks, ref) ? looks[ref] : null;
    if (!choices || !choices.length) { return null; }
    var shape = choices[choiceAt(ctx, made, ref, choices.length)];
    return shape && typeof shape.shape === "string" ? shape : null;
  }
  // The size settings a shape reads.
  function sizesOf(shape) {
    return shape ? [shape.size, shape.outer, shape.inner, shape.thickness].filter(function (ref) {
      return ref !== undefined && ref !== null;
    }) : [];
  }
  // A rectangle of half sides `hu` by `hv` degrees about (x, y) in the shape's own frame, its sides
  // in EDGE_STEPS true-angle steps each, in centimeters.
  function rectLoop(vp, x, y, hu, hv) {
    var corners = [[hu, hv], [-hu, hv], [-hu, -hv], [hu, -hv]];
    var points = [];
    for (var side = 0; side < 4; side += 1) {
      var a = corners[side];
      var b = corners[(side + 1) % 4];
      for (var k = 0; k < EDGE_STEPS; k += 1) {
        var f = k / EDGE_STEPS;
        var at = localAt(x, y, a[0] + f * (b[0] - a[0]), a[1] + f * (b[1] - a[1]));
        if (Math.abs(at[0]) < 90.0 && Math.abs(at[1]) < 90.0) { points.push(cmOf(vp, at[0], at[1])); }
      }
    }
    return points;
  }
  // **A look's outline, as true-angle loops about (x, y)** in centimeters: a disc a circle of half
  // its size; a ring its outer and inner circles (filled even-odd); a square its four sides; a
  // cross its two bars. Null for a shape it cannot outline or a size it holds no number for.
  function lookLoops(vp, x, y, shape, made) {
    var at = [x, y];
    var half = function (ref) { var size = sizeAt(ref, made, at); return size === null ? null : Math.abs(size) / 2; };
    if (shape.shape === "disc") {
      var r = half(shape.size);
      return r === null ? null : [circle(vp, x, y, r)];
    }
    if (shape.shape === "ring") {
      var outer = half(shape.outer);
      var inner = half(shape.inner);
      if (outer === null) { return null; }
      return inner === null || inner === 0 ? [circle(vp, x, y, outer)] : [circle(vp, x, y, outer), circle(vp, x, y, inner)];
    }
    if (shape.shape === "square") {
      var side = half(shape.size);
      return side === null ? null : [rectLoop(vp, x, y, side, side)];
    }
    if (shape.shape === "cross") {
      var arm = half(shape.size);
      var bar = half(shape.thickness);
      return arm === null || bar === null ? null : [rectLoop(vp, x, y, arm, bar), rectLoop(vp, x, y, bar, arm)];
    }
    return null;
  }
  // The words of a value, as its box writes it: a drawn direction its range, a number its figure
  // and unit, a word as written.
  function valueWords(ctx, made, name, span) {
    if (span) {
      var row = ctx.rows[name] || { step: 0.01 };
      return figure(span[0], row) + "\u2013" + figure(span[1], row) + unitOf(ctx, name);
    }
    var value = made && own(made.values, name) ? made.values[name] : null;
    if (finiteNumber(value)) { return said(ctx, value, name); }
    return typeof value === "string" ? value : null;
  }

  // **A direction as a person or a file sees it, from 0 to 360** (geometry.shown_direction): the
  // direction mod 360 as Python's float mod gives it, 0 where that is 360 (or -0).
  function shownDirection(degrees) {
    var turned = degrees % 360;
    if (turned < 0) { turned += 360; }
    return turned === 360 || turned === 0 ? 0 : turned;
  }
  // **An array's layouts as `made` gives them** (the drawings' try-out revision, "Array layouts"):
  // the ring turns its trials take and the band a range draws over. A fixed turn is [itself]; a
  // drawn list's or weighted list's values each a layout (a weight of 0 is never drawn), each as
  // geometry.shown_direction gives it, so a turn listed twice, or at both 0 and 360, is one
  // layout, in the list's order; a range's band its ends (the whole circle where its draw gives
  // none), its discs at its least. `typed`: a value a draft types over a draw in force, what
  // Apply would send, one layout.
  function layoutsOf(array, made, typed) {
    var ref = array ? array.phase : null;
    var shape = typeof ref === "string" && made && made.shapes ? made.shapes[ref] || null : null;
    var drawn = typeof ref === "string" && Boolean(made && made.drawn && made.drawn[ref]) &&
      !(typed && !(shape && shape.by === "draft"));
    if (drawn) {
      if (shape && (shape.shape === "list" || shape.shape === "weights")) {
        var turns = [];
        var weights = shape.weights || [];
        (shape.values || []).forEach(function (value, at) {
          if (!finiteNumber(value) || (shape.shape === "weights" && !(weights[at] > 0))) { return; }
          var turn = shownDirection(value);
          if (turns.indexOf(turn) === -1) { turns.push(turn); }
        });
        if (turns.length) { return { turns: turns, band: null }; }
      }
      var pair = ends(shape);
      var band = pair ? [pair[0], pair[1]] : [0, 360];
      return { turns: [band[0]], band: band };
    }
    var phase = numberIn(ref, made);
    return { turns: [phase === null ? 0 : phase], band: null };
  }
  // **Where an array's target may stand as `made` gives it** (the drawings' try-out revision,
  // "Target position"; task.Array.place, task.place_index): at "any" any of its `n` places; at
  // "chosen" its position setting's (`target`) whole position where the ring has it, and any
  // place where it does not (`past`, the position kept), the rig's fall-back
  // (check.PLACE_PAST_RING); an array with no place, or its place or position unset, its target's
  // index as place_index reads it, 0 past the ring.
  function placesOf(array, made, n) {
    var place = array ? array.place : null;
    var said = place && typeof place === "object" ? place.literal :
      typeof place === "string" && made && own(made.values, place) ? made.values[place] : null;
    var position = array ? numberIn(array.target, made) : null;
    var index = position === null ? null : (position < 0 ? Math.ceil(position) : Math.floor(position)) + 0;
    var inside = index !== null && index >= 0 && index < n;
    if (said === "any") { return { any: true, index: null, past: false }; }
    if (said === "chosen" && position !== null && !inside) {
      return { any: true, index: null, past: true, position: position };
    }
    return { any: false, index: inside ? index : 0, past: false };
  }
  // **An array as `made` lays it**: its count, ring, size, its layouts (layoutsOf: each turn its
  // first disc stands at, and the band a range draws over), where its target may be (placesOf),
  // each layout's places on its true circle (task.Array.positions), cyclopean, each marked where
  // the target may stand there; `places` the first layout's. Null where it holds no number for
  // its count or its ring. A direction a draft types is that one direction, what Apply would send.
  function arrayIn(ctx, stim, made, typed) {
    var a = stim.array;
    var n = numberIn(a.n, made);
    var radius = numberIn(a.radius, made);
    var at = pairIn(stim.at, made);
    if (n === null || radius === null || !at) { return null; }
    n = Math.min(Math.floor(n), MOST_OBJECTS);
    if (!(n >= 1)) { return null; }
    var shown = layoutsOf(a, made, typed);
    var where = placesOf(a, made, n);
    var layouts = shown.turns.slice(0, MOST_LAYOUTS).map(function (phase, k) {
      var places = [];
      for (var i = 0; i < n; i += 1) {
        var angle = phase + 360.0 * i / n;
        var spot = onCircleDeg(at[0], at[1], radius, angle);
        places.push({ index: i, layout: k, angle: angle, at: spot, size: sizeAt(a.size, made, spot),
                      target: where.any || i === where.index });
      }
      return { turn: phase, places: places };
    });
    return { n: n, radius: radius, at: at, phase: shown.turns[0], band: shown.band, turns: shown.turns,
             more: shown.turns.length - layouts.length, target: where.any ? 0 : where.index, place: where,
             layouts: layouts, places: layouts[0].places };
  }
  // **The widest gap between an array's objects**, from its target counter-clockwise, the first
  // of the widest where several are as wide: the angle at its middle and the object it starts at.
  function widestGap(laid) {
    if (laid.n === 1) { return { mid: laid.places[0].angle + 180, from: 0 }; }
    var best = null;
    for (var k = 0; k < laid.n; k += 1) {
      var from = laid.places[(laid.target + k) % laid.n];
      var to = laid.places[(laid.target + k + 1) % laid.n];
      var gap = ((to.angle - from.angle) % 360 + 360) % 360;
      if (best === null || gap > best.gap + 1e-9) { best = { gap: gap, mid: from.angle + gap / 2, from: from.index }; }
    }
    return best;
  }

  // **One eye's screen as `made` sets it, in centimeters** from the eye's straight-ahead point:
  // each array's ring, its band or its one direction, each object a true-angle circle of its own
  // size at its own place, each object window of its own radius about it; each other stimulus's
  // look (its look at the go where a setting of that look is opened); each hand-written window.
  // Each item names what it is, the settings that set it (`marks`, which light it when opened)
  // and its center and radius in degrees, as this eye sees it. And the opened setting's dimension.
  function sceneOf(ctx, vp, made, want, typed) {
    var screen = ctx.desc.screen;
    var items = [];
    var arrays = {};
    var disparities = {};
    var dim = null;
    var gapOf = null;
    var ring = null;
    (screen.stimuli || []).forEach(function (stim) {
      disparities[stim.name] = stim.disparity;
      if (!seenBy(vp, stim.eye)) { return; }
      var at = pairIn(stim.at, made);
      if (!at) { return; }
      var x = eyeX(ctx, vp, at[0], stim.disparity, made);
      var y = at[1];
      if (stim.array) {
        var a = stim.array;
        var laid = arrayIn(ctx, stim, made, typed && want === a.phase);
        if (!laid) { return; }
        arrays[stim.name] = laid;
        var gap = widestGap(laid);
        if (gapOf === null) { gapOf = gap.mid; }
        items.push({ what: "ring", marks: [a.radius], loops: [circle(vp, x, y, laid.radius)], x: x, y: y, r: laid.radius });
        var reach = laid.places.reduce(function (most, place) { return Math.max(most, place.size === null ? 0 : place.size / 2); }, 0);
        if (laid.band) {
          var least = laid.band[0];
          var most = laid.band[1];
          var whole = most - least >= 360;
          var steps = Math.max(2, Math.ceil(Math.min(360, Math.abs(most - least)) / (360 / CIRCLE_POINTS)));
          var outerR = laid.radius + reach;
          var innerR = Math.max(0, laid.radius - reach);
          var outer = [];
          var inner = [];
          for (var k = 0; k <= steps; k += 1) {
            var turn = least + (whole ? 360 : most - least) * k / steps;
            var o = onCircleDeg(x, y, outerR, turn);
            var w = onCircleDeg(x, y, innerR, turn);
            outer.push(cmOf(vp, o[0], o[1]));
            inner.push(cmOf(vp, w[0], w[1]));
          }
          items.push({ what: "band", marks: [a.phase], band: laid.band,
                       loops: whole ? [outer, inner] : [outer.concat(inner.reverse())] });
        } else {
          // Each layout's first disc's direction (its turn).
          laid.layouts.forEach(function (layout) {
            var aim = layout.places[0];
            var tip = onCircleDeg(x, y, laid.radius + reach, aim.angle);
            items.push({ what: "direction", layout: layout.places[0].layout, marks: [a.phase], angle: aim.angle,
                         line: [cmOf(vp, x, y), cmOf(vp, tip[0], tip[1])] });
          });
        }
        // Every layout's discs, each a true-angle circle of its own, each marked where the target
        // may stand there; the first layout's in ink, the others quiet (drawScreen).
        laid.layouts.forEach(function (layout) {
          layout.places.forEach(function (place) {
            var px = eyeX(ctx, vp, place.at[0], stim.disparity, made);
            place.eye = [px, place.at[1]];
            if (place.size === null) { return; }
            items.push({ what: "disc", index: place.index, layout: place.layout, target: place.target,
                         marks: [a.size, a.n, a.phase],
                         loops: [circle(vp, px, place.at[1], Math.abs(place.size) / 2)],
                         x: px, y: place.at[1], r: Math.abs(place.size) / 2 });
          });
        });
        if (!ring) { ring = { laid: laid, x: x, y: y, array: a }; }
        if (dim === null && (want === a.radius || want === a.n || want === a.phase || want === a.size)) {
          var mid = onCircleDeg(x, y, laid.radius, gap.mid);
          if (want === a.radius) { dim = { line: [[x, y], mid] }; }
          else if (want === a.n) { dim = { anchor: mid }; }
          else if (want === a.phase) {
            var turned = laid.band ? (laid.band[0] + laid.band[1]) / 2 : laid.places[0].angle;
            dim = { anchor: onCircleDeg(x, y, laid.radius / 2, turned) };
          } else {
            var side = laid.places[gap.from];
            if (side.size !== null) {
              dim = { line: [onCircleDeg(side.eye[0], side.eye[1], Math.abs(side.size) / 2, side.angle - 90),
                             onCircleDeg(side.eye[0], side.eye[1], Math.abs(side.size) / 2, side.angle + 90)] };
            }
          }
        }
      } else {
        var looks = stim.looks;
        if (typeof stim.act_looks === "string" || (stim.act_looks && stim.act_looks.shape)) {
          var later = shapeOf(ctx, made, stim.act_looks);
          if (want === stim.act_looks || sizesOf(later).indexOf(want) !== -1) { looks = stim.act_looks; }
        }
        var shape = shapeOf(ctx, made, looks);
        var loops = shape ? lookLoops(vp, x, y, shape, made) : null;
        if (!loops) { return; }
        var marks = [looks].concat(sizesOf(shape));
        var half = sizeAt(shape.size !== undefined ? shape.size : shape.outer, made, at);
        items.push({ what: "look", name: stim.name, shape: shape.shape, marks: marks, loops: loops,
                     x: x, y: y, r: half === null ? 0 : Math.abs(half) / 2 });
        if (dim === null && marks.indexOf(want) !== -1) {
          var opened = sizesOf(shape).indexOf(want) !== -1 ? sizeAt(want, made, at) : half;
          var across = opened === null ? 0 : Math.abs(opened) / 2;
          dim = { line: [localAt(x, y, -across, 0), localAt(x, y, across, 0)], look: shape.shape, shape: shape };
        }
      }
    });
    (screen.windows || []).forEach(function (window_) {
      if (!seenBy(vp, window_.eye)) { return; }
      if (window_.of) {
        var laid = arrays[window_.of];
        if (!laid) { return; }
        laid.places.forEach(function (place) {
          var r = numberIn(window_.radius, made);
          if (r === null) {
            var scale = numberIn(window_.scale, made);
            r = scale === null || place.size === null ? null : scale * place.size / 2.0;
          }
          if (r === null || !place.eye) { return; }
          items.push({ what: "disc-window", index: place.index, marks: [window_.radius, window_.scale],
                       loops: [circle(vp, place.eye[0], place.eye[1], Math.abs(r))],
                       x: place.eye[0], y: place.eye[1], r: Math.abs(r) });
          if (dim === null && (want === window_.scale || want === window_.radius) && place.index === widestGap(laid).from) {
            dim = { line: [place.eye, onCircleDeg(place.eye[0], place.eye[1], Math.abs(r), place.angle + 90)] };
          }
        });
        return;
      }
      var at = pairIn(window_.at, made);
      var radius = numberIn(window_.radius, made);
      if (!at || radius === null) { return; }
      // A window both eyes are scored in is drawn about each eye's image of what it is on; one
      // seen by one eye is drawn where the rig scores that eye, its center the vergence offset
      // away and no disparity (gaze.py; the whole-build review's M2).
      var oneEyed = window_.eye === "left" || window_.eye === "right";
      var shown = !oneEyed && typeof window_.on === "string" && own(disparities, window_.on) ? disparities[window_.on] : 0;
      var x = eyeX(ctx, vp, at[0], shown, made);
      items.push({ what: "window", name: window_.name, marks: [window_.radius],
                   loops: [circle(vp, x, at[1], Math.abs(radius))], x: x, y: at[1], r: Math.abs(radius) });
      if (dim === null && want === window_.radius) {
        dim = { line: [[x, at[1]], onCircleDeg(x, at[1], Math.abs(radius), gapOf === null ? 45 : gapOf)] };
      }
    });
    return { items: items, dim: dim, ring: ring };
  }
  // Every setting the screen reads, for "your edit, not sent".
  function screenReads(ctx) {
    var names = [];
    var add = function (ref) { if (typeof ref === "string" && names.indexOf(ref) === -1) { names.push(ref); } };
    var screen = ctx.desc.screen;
    var looks = ctx.desc.looks || {};
    (screen.stimuli || []).forEach(function (stim) {
      add(stim.disparity);
      (stim.at || []).forEach(add);
      if (stim.array) {
        [stim.array.n, stim.array.radius, stim.array.size, stim.array.phase, stim.array.target,
         stim.array.place].forEach(add);
      }
      [stim.looks, stim.act_looks].forEach(function (ref) {
        add(ref);
        (typeof ref === "string" && own(looks, ref) ? looks[ref] : []).forEach(function (shape) { sizesOf(shape).forEach(add); });
      });
    });
    (screen.windows || []).forEach(function (window_) { add(window_.radius); add(window_.scale); });
    return names;
  }
  function pathOf(loops, to) {
    return loops.filter(function (loop) { return loop.length; }).map(function (loop) {
      return "M" + loop.map(function (p) { var at = to(p); return at[0] + "," + at[1]; }).join("L") + "Z";
    }).join("");
  }
  // How far a chosen place's halo stands out from its disc, in pixels (Task 8; a display choice).
  var HALO_GAP = 3.5;
  function pointsOf(loop, to) {
    return loop.map(function (p) { var at = to(p); return at[0] + "," + at[1]; }).join(" ");
  }
  // The lines a scene's items draw, in pixels: what a label must not cross.
  function segmentsOf(items, to) {
    var found = [];
    items.forEach(function (item) {
      (item.loops || []).forEach(function (loop) {
        for (var k = 0; k < loop.length; k += 1) {
          var a = to(loop[k]);
          var b = to(loop[(k + 1) % loop.length]);
          found.push([a[0], a[1], b[0], b[1]]);
        }
      });
      if (item.line) {
        var p = to(item.line[0]);
        var q = to(item.line[1]);
        found.push([p[0], p[1], q[0], q[1]]);
      }
    });
    return found;
  }
  // Whether any of `segments` passes through `box` grown by `gap` (a quick box test first).
  function struck(segments, box, gap) {
    return segments.some(function (seg) {
      if (Math.max(seg[0], seg[2]) < box.x0 - gap || Math.min(seg[0], seg[2]) > box.x1 + gap ||
          Math.max(seg[1], seg[3]) < box.y0 - gap || Math.min(seg[1], seg[3]) > box.y1 + gap) { return false; }
      return crosses(seg, box, gap);
    });
  }
  // **Where a dimension's label stands inside its eye's panel**: the nearest spot to `anchor`,
  // along the dimension (`along`, a unit vector) and to either side of it, whose box stays in
  // `room` and is crossed by nothing drawn; null where none is.
  function spotFor(w, h, anchor, along, room, segments) {
    var sideways = [0, h / 2 + 5, -(h / 2 + 5), h + 10, -(h + 10)];
    var normal = [-along[1], along[0]];
    for (var t = 0; t <= LABEL_REACH; t += 8) {
      var reaches = t === 0 ? [0] : [t, -t];
      for (var r = 0; r < reaches.length; r += 1) {
        for (var o = 0; o < sideways.length; o += 1) {
          var cx = anchor[0] + along[0] * reaches[r] + normal[0] * sideways[o];
          var cy = anchor[1] + along[1] * reaches[r] + normal[1] * sideways[o];
          var box = boxAt(cx - w / 2, cy - h / 2, w, h);
          if (within(box, room) && !struck(segments, box, LABEL_CLEAR)) { return box; }
        }
      }
    }
    return null;
  }
  function f1(value) { return finiteNumber(value) ? value.toFixed(1) : "?"; }

  // **The screen, to scale** (section 5.2, item 3): the panel in centimeters, each viewport side by
  // side as the panel holds it (both eyes through the stereoscope), one centimeters-to-pixels scale
  // for all of it at the drawing's own width; what lies outside the field (the stereoscope's mask)
  // and the light sensors' housings quiet; each ring, object, window and look by `sceneOf`, each a
  // true-angle circle of its own; a drawn direction a band around the ring, a fixed one a single
  // line. Objects neutral, in ink outlines. **Only the opened setting is lit and dimensioned**,
  // along the widest gap between the objects, its label in clear space beside its dimension (or
  // above the panel where none is), under a draft its value in force a quiet outline. Each eye a
  // `g.eye` carrying its scale and straight-ahead point for the tests.
  function drawScreen(ctx) {
    var screen = ctx.desc && ctx.desc.screen ? ctx.desc.screen : null;
    var vps = (screen && screen.viewports ? screen.viewports : []).filter(function (vp) {
      return finiteNumber(vp.width_cm) && vp.width_cm > 0 && finiteNumber(vp.height_cm) && vp.height_cm > 0 &&
        finiteNumber(vp.distance_cm) && vp.distance_cm > 0;
    });
    if (!vps.length) { return { height: 0 }; }
    var words = ctx.words.screen || {};
    var want = ctx.focus || ctx.opened;
    var drafted = ctx.drafted || [];
    var typed = drafted.indexOf(want) !== -1;
    // "Target position" opened (its place, its position, or the box that holds them): the places
    // the target may stand lit in every layout and the first layout's positions numbered; dashed
    // under a draft of either.
    var placeRefs = [];
    (screen.stimuli || []).forEach(function (stim) {
      if (stim.array && typeof stim.array.place === "string") {
        [stim.array.place, stim.array.target].forEach(function (ref) {
          if (typeof ref === "string" && placeRefs.indexOf(ref) === -1) { placeRefs.push(ref); }
        });
      }
    });
    var placeOpen = placeRefs.some(function (ref) {
      return want === ref || (want === ctx.opened && (ctx.members || []).indexOf(ref) !== -1);
    });
    if (placeOpen && placeRefs.some(function (ref) { return drafted.indexOf(ref) !== -1; })) { typed = true; }
    var total = vps.reduce(function (sum, vp) { return sum + vp.width_cm; }, 0);
    var tallest = vps.reduce(function (most, vp) { return Math.max(most, vp.height_cm); }, 0);
    var s = (ctx.width - 2 * INSET) / total;
    var panelH = tallest * s;
    var scenes = vps.map(function (vp) { return sceneOf(ctx, vp, ctx.merged, want, typed); });
    var before = typed ? vps.map(function (vp) { return sceneOf(ctx, vp, ctx.inForce, want, false); }) : null;
    var left = INSET;
    var eyes = vps.map(function (vp) {
      var ahead = vp.ahead_cm && vp.ahead_cm.length === 2 ? vp.ahead_cm : [0, 0];
      var eye = { vp: vp, left: left, ox: left + s * (vp.width_cm / 2 + ahead[0]), oy: s * (tallest / 2 - ahead[1]),
                  ahead: ahead };
      left += s * vp.width_cm;
      return eye;
    });
    var masked = false;
    var numberedAt = null;
    var numbered = false;
    var toPx = function (eye, top) {
      return function (p) { return [eye.ox + s * p[0], top + eye.oy - s * p[1]]; };
    };
    // The opened dimension's label: in clear space inside its eye's panel, else above the panel.
    var label = null;
    var dimAt = null;
    scenes.forEach(function (scene, at) { if (dimAt === null && scene.dim) { dimAt = at; } });
    if (dimAt !== null) {
      var dim = scenes[dimAt].dim;
      var vpd = vps[dimAt];
      var span = null;
      var listed = null;
      (screen.stimuli || []).forEach(function (stim) {
        if (stim.array && stim.array.phase === want) {
          var shown = layoutsOf(stim.array, ctx.merged, typed);
          if (shown.band) { span = shown.band; }
          else if (shown.turns.length > 1) {
            var row = ctx.rows[want] || { step: 0.01 };
            listed = shown.turns.map(function (turn) { return figure(turn, row); }).join(", ") + unitOf(ctx, want);
          }
        }
      });
      var value = dim.look && sizesOf(dim.shape).indexOf(want) === -1 ? dim.look :
        listed !== null ? listed : valueWords(ctx, ctx.merged, want, span);
      var words_ = value === null ? labelOf(ctx, want) : labelOf(ctx, want) + " " + value;
      var size = ctx.measure(words_, "strong");
      var to0 = toPx(eyes[dimAt], 0);
      var ends_ = dim.line ? dim.line.map(function (p) { return to0(cmOf(vpd, p[0], p[1])); }) : null;
      var anchor = ends_ ? [(ends_[0][0] + ends_[1][0]) / 2, (ends_[0][1] + ends_[1][1]) / 2] :
        to0(cmOf(vpd, dim.anchor[0], dim.anchor[1]));
      var along = [1, 0];
      if (ends_) {
        var dx = ends_[1][0] - ends_[0][0];
        var dy = ends_[1][1] - ends_[0][1];
        var length = Math.sqrt(dx * dx + dy * dy);
        if (length > 0) { along = [dx / length, dy / length]; }
      }
      var drawnThere = scenes[dimAt].items.concat(before ? before[dimAt].items : []);
      var segments = segmentsOf(drawnThere.concat(ends_ ? [{ line: dim.line.map(function (p) {
        return cmOf(vpd, p[0], p[1]); }) }] : []), to0);
      var room = { x0: Math.max(eyes[dimAt].left + 3, INSET), x1: Math.min(eyes[dimAt].left + s * vpd.width_cm - 3, ctx.width - INSET),
                   y0: s * (tallest - vpd.height_cm) / 2 + 3, y1: s * (tallest + vpd.height_cm) / 2 - 3 };
      anchor = [clamp(anchor[0], room.x0, room.x1), clamp(anchor[1], room.y0, room.y1)];
      label = { words: words_, size: size, anchor: anchor, ends: ends_,
                box: size.w <= room.x1 - room.x0 ? spotFor(size.w, size.h, anchor, along, room, segments) : null };
    }
    var band = label && !label.box ? label.size.h + 2 * SPARE : 0;
    var top = INSET + band;
    // The panel, each eye's group, its quiet parts, then what the scene draws.
    eyes.forEach(function (eye, at) {
      var vp = eye.vp;
      var to = toPx(eye, top);
      var group = ctx.shape("g", { "class": "eye", "data-eye": vp.eye, "data-px-per-cm": s, "data-ox": eye.ox,
                                   "data-oy": top + eye.oy, "data-distance-cm": vp.distance_cm });
      var add = function (tag, attrs, cls) {
        var made = svgNode(tag, attrs);
        if (cls) { made.setAttribute("class", cls); }
        group.appendChild(made);
        return made;
      };
      var x0 = -vp.width_cm / 2 - eye.ahead[0];
      var y1 = vp.height_cm / 2 - eye.ahead[1];
      var corner = to([x0, y1]);
      var panel = add("rect", { x: corner[0], y: corner[1], width: s * vp.width_cm, height: s * vp.height_cm,
                                "data-panel": "1" }, "sc-panel");
      var clip = "wlx-clip-" + (patterns += 1);
      var defs = add("defs", {});
      var held = svgNode("clipPath", { id: clip });
      held.appendChild(svgNode("rect", { x: panel.getAttribute("x"), y: panel.getAttribute("y"),
                                         width: panel.getAttribute("width"), height: panel.getAttribute("height") }));
      defs.appendChild(held);
      var inside = add("g", { "clip-path": "url(#" + clip + ")" });
      var put = function (tag, attrs, cls) {
        var made = svgNode(tag, attrs);
        if (cls) { made.setAttribute("class", cls); }
        inside.appendChild(made);
        return made;
      };
      var field = vp.field && vp.field.box_cm && vp.field.box_cm.length === 4 ? vp.field.box_cm : null;
      if (field && (field[0] > x0 || field[2] < x0 + vp.width_cm || field[1] > y1 - vp.height_cm || field[3] < y1)) {
        var outer = [[x0, y1], [x0 + vp.width_cm, y1], [x0 + vp.width_cm, y1 - vp.height_cm], [x0, y1 - vp.height_cm]];
        var hole = [[field[0], field[3]], [field[2], field[3]], [field[2], field[1]], [field[0], field[1]]];
        put("path", { d: pathOf([outer, hole], to), "data-mask": "field" }, "sc-mask");
        masked = true;
      }
      (vp.field && vp.field.housings_cm ? vp.field.housings_cm : []).forEach(function (box) {
        // A housing in the panel's own frame, about its center (drawings._field).
        var mid = [ctx.width / 2, top + panelH / 2];
        put("rect", { x: mid[0] + s * box[0], y: mid[1] - s * box[3], width: s * (box[2] - box[0]),
                      height: s * (box[3] - box[1]), "data-mask": "housing" }, "sc-mask sc-housing");
      });
      var lit = function (item) {
        return item.marks.indexOf(want) !== -1 || (placeOpen && item.what === "disc" && item.target === true);
      };
      var drawItem = function (item, cls, extra) {
        var attrs = { "data-what": item.what };
        if (item.index !== undefined) { attrs["data-index"] = item.index; }
        if (item.layout !== undefined) { attrs["data-layout"] = item.layout; }
        if (item.what === "disc" && item.target) { attrs["data-target"] = "1"; }
        if (item.r !== undefined) { attrs["data-x-deg"] = item.x; attrs["data-y-deg"] = item.y; attrs["data-r-deg"] = item.r; }
        Object.keys(extra || {}).forEach(function (key) { attrs[key] = extra[key]; });
        if (item.line) {
          var p = to(item.line[0]);
          var q = to(item.line[1]);
          attrs.x1 = p[0]; attrs.y1 = p[1]; attrs.x2 = q[0]; attrs.y2 = q[1];
          attrs["data-direction"] = item.angle;
          return put("line", attrs, cls);
        }
        if (item.what === "band" || item.loops.length !== 1) {
          attrs.d = pathOf(item.loops, to);
          if (item.band) { attrs["data-band"] = item.band.join(" "); }
          return put("path", attrs, cls);
        }
        attrs.points = pointsOf(item.loops[0], to);
        return put("polygon", attrs, cls);
      };
      var base = { ring: "sc-ring", band: "sc-band", direction: "sc-dir", disc: "sc-disc", "disc-window": "sc-win",
                   window: "sc-win", look: "sc-look" };
      var order = ["band", "ring", "direction", "window", "disc-window", "look", "disc"];
      // Each kind in its order; a later layout's under the first's, which stands on top.
      var sorted = scenes[at].items.slice().sort(function (a, b) {
        return order.indexOf(a.what) - order.indexOf(b.what) || (b.layout || 0) - (a.layout || 0);
      });
      sorted.forEach(function (item) {
        // A layout past the first is drawn in the quiet in-force outline until it is lit.
        var cls = item.layout > 0 && item.what === "disc" ? "force" : item.layout > 0 && item.what === "direction" ?
          "sc-dir sc-alt" : base[item.what];
        if (lit(item)) {
          cls = item.what === "band" ? "sc-band sc-open" : typed ? "draft" : base[item.what] + " sc-open";
        }
        drawItem(item, cls);
      });
      if (before) {
        before[at].items.filter(lit).forEach(function (item) {
          if (item.what !== "band") { drawItem(item, "force", { "data-force": "1" }); }
        });
      }
      // **A chosen place, heavier than the outlines over it** (the drawings' try-out revision's
      // Task 8): at a 1-degree disc a lit place's own dashes are small, and the in-force outlines
      // drawn over a draft lie on them, so where one position is chosen each layout's disc there
      // is ringed by a halo, its own true circle set out HALO_GAP px past its outline, drawn last,
      // dashed teal under a draft and solid in force. "Any" lights every disc and rings none.
      var laidHere = scenes[at].ring ? scenes[at].ring.laid : null;
      if (placeOpen && laidHere && laidHere.place && !laidHere.place.any) {
        scenes[at].items.filter(function (item) {
          return item.what === "disc" && item.target === true && item.loops.length === 1;
        }).forEach(function (item) {
          var px = item.loops[0].map(to);
          var cx = px.reduce(function (sum, p) { return sum + p[0]; }, 0) / px.length;
          var cy = px.reduce(function (sum, p) { return sum + p[1]; }, 0) / px.length;
          var out = px.map(function (p) {
            var d = Math.sqrt((p[0] - cx) * (p[0] - cx) + (p[1] - cy) * (p[1] - cy)) || 1;
            var k = (d + HALO_GAP) / d;
            return (cx + (p[0] - cx) * k) + "," + (cy + (p[1] - cy) * k);
          }).join(" ");
          var attrs = { points: out, "data-halo": "1", "data-index": item.index };
          if (item.layout !== undefined) { attrs["data-layout"] = item.layout; }
          put("polygon", attrs, (typed ? "draft" : "sc-open") + " sc-halo");
        });
      }
      if (placeOpen && numberedAt === null && scenes[at].ring) {
        numberedAt = at;
        numbered = numberRing(ctx, vp, to, scenes[at], { x0: Math.max(eye.left + 3, INSET),
          x1: Math.min(eye.left + s * vp.width_cm - 3, ctx.width - INSET),
          y0: top + s * (tallest - vp.height_cm) / 2 + 3, y1: top + s * (tallest + vp.height_cm) / 2 - 3 });
      }
      if (at === dimAt && label && label.ends) {
        var shift = function (p) { return [p[0], p[1] + top]; };
        var a = shift(label.ends[0]);
        var b = shift(label.ends[1]);
        put("line", { x1: a[0], y1: a[1], x2: b[0], y2: b[1], "data-dim": want }, "sc-dim");
      }
    });
    // The label, and its leader where it stands off its dimension.
    if (label) {
      var tag = String(ctx.svg.querySelectorAll("text[data-label]").length);
      var box = label.box ? boxAt(label.box.x0, label.box.y0 + top, label.size.w, label.size.h) :
        boxAt(clamp(label.anchor[0] - label.size.w / 2, INSET, ctx.width - INSET - label.size.w), INSET + SPARE,
              label.size.w, label.size.h);
      var anchorAt = [label.anchor[0], label.anchor[1] + top];
      var text = ctx.text(box.x0, box.y0, label.words, "strong");
      text.setAttribute("data-dim", want);
      text.setAttribute("data-label", tag);
      var endX = clamp(anchorAt[0], box.x0, box.x1);
      var endY = clamp(anchorAt[1], box.y0, box.y1);
      if (Math.abs(endX - anchorAt[0]) + Math.abs(endY - anchorAt[1]) > 3) {
        ctx.shape("line", { x1: anchorAt[0], y1: anchorAt[1], x2: endX, y2: endY, "data-label": tag }, "leader");
      }
    }
    // Under the panel: each eye named through the stereoscope, then the panel's size and distance.
    var y = top + panelH + 4;
    if (vps.length > 1) {
      var rowH = 0;
      eyes.forEach(function (eye) {
        var named_ = words[eye.vp.eye] || eye.vp.eye;
        var size_ = ctx.measure(named_, "");
        var x = clamp(eye.left + s * eye.vp.width_cm / 2 - size_.w / 2, INSET, ctx.width - INSET - size_.w);
        ctx.text(x, y, named_, "").setAttribute("data-eye-name", eye.vp.eye);
        rowH = Math.max(rowH, size_.h);
      });
      y += rowH + 2;
    }
    var first = vps[0];
    var sizeWords = (vps.length > 1 ? words.halves : words.panel) + " " + f1(first.width_cm) + " \u00d7 " +
      f1(first.height_cm) + " cm";
    var away = f1(first.distance_cm) + " " + words.away;
    var lines = ctx.measure(sizeWords + ", " + away, "").w <= ctx.width - 2 * INSET ? [sizeWords + ", " + away] : [sizeWords + ",", away];
    lines.forEach(function (line) {
      var size_ = ctx.measure(line, "");
      ctx.text(INSET, y, line, "").setAttribute("data-panel-size", "1");
      y += size_.h + 2;
    });
    var key = [{ swatch: "sc-win", words: words.windows }];
    var stims = (screen.stimuli || []).filter(function (stim) { return stim.array; });
    if (stims.length) {
      var shown = scenes[0].items.filter(function (item) { return item.what === "band"; }).length > 0;
      key.push(shown ? { swatch: "sc-band", words: words.band } : { swatch: "sc-dir", words: words.direction });
    }
    var rings = scenes.filter(function (scene) { return scene.ring; }).map(function (scene) { return scene.ring.laid; });
    if (rings.length && rings[0].layouts.length > 1) {
      key.push({ swatch: "force", words: words.layouts });
      if (rings[0].more > 0) { key.push({ plain: true, keep: true, words: words.more_layouts.replace("{k}", figure(rings[0].more)) }); }
    }
    if (placeOpen && rings.length) { key.push({ swatch: "sc-open", words: words.places }); }
    if (numbered) { key.push({ plain: true, words: words.numbered }); }
    if (rings.length && rings[0].place.past) {
      var placed = scenes.filter(function (scene) { return scene.ring; })[0].ring.array;
      key.push({ plain: true, wrap: true, keep: true, words: words.past_ring.replace("{p}", figure(rings[0].place.position,
        ctx.rows[placed.target] || { step: 1 })).replace("{n}", figure(rings[0].n, { whole: true }) + " " +
        (rings[0].n === 1 ? words.disc : words.discs)) });
    }
    if (vps.some(function (vp) { return vp.field && vp.field.housings_cm && vp.field.housings_cm.length; })) {
      key.push({ swatch: "sc-mask", words: words.housings });
    }
    if (masked) { key.push({ swatch: "sc-mask", words: words.mask }); }
    if (typed && placeOpen && rings.length) {
      var placedNow = scenes.filter(function (scene) { return scene.ring; })[0].ring.array;
      var then = placesOf(placedNow, ctx.inForce, rings[0].n);
      key.push({ swatch: "force", keep: true, words: ctx.words.timeline.in_force + " " +
        (then.any ? words.any : words.position + " " + figure(then.index, { whole: true })) });
    } else if (typed) {
      var was = valueWords(ctx, ctx.inForce, want, null);
      if (was !== null) { key.push({ swatch: "force", keep: true, words: ctx.words.timeline.in_force + " " + was }); }
    }
    return { height: y + 2, key: key, reads: screenReads(ctx) };
  }
  // **A ring's positions numbered, 0 to n - 1** (the drawings' try-out revision, "Target
  // position"; counted from the first disc, counterclockwise, as the record numbers
  // stimuli[].objects): each number of the first layout set out from its disc along the ring's
  // direction, past every disc and window of the ring, inside `room`, clear of every other number
  // and of every line drawn; where the ring is too crowded for that, every other number set out a
  // step further; then crossing lines if it must; and where even that leaves numbers touching,
  // every second, third ... position numbered from 0, so no number ever meets another. A number
  // the panel's room cannot hold (a disc at its edge, or past it) is left out. Returns whether
  // any number was drawn.
  function numberRing(ctx, vp, to, scene, room) {
    var ring = scene.ring;
    var reach = 0;
    scene.items.forEach(function (item) {
      if ((item.what === "disc" && item.layout === 0) || item.what === "disc-window") {
        reach = Math.max(reach, item.r || 0);
      }
    });
    var segments = segmentsOf(scene.items, to);
    var shown = ring.laid.places.filter(function (place) { return Boolean(place.eye); }).map(function (place) {
      var words = String(place.index);
      var size = ctx.measure(words, "num ink");
      var c = to(cmOf(vp, place.eye[0], place.eye[1]));
      var edge = onCircleDeg(place.eye[0], place.eye[1], reach, place.angle);
      var e = to(cmOf(vp, edge[0], edge[1]));
      var dx = Math.cos(place.angle * RAD);
      var dy = -Math.sin(place.angle * RAD);
      var out = Math.sqrt((e[0] - c[0]) * (e[0] - c[0]) + (e[1] - c[1]) * (e[1] - c[1]));
      return { place: place, words: words, size: size, c: c, out: out, dx: dx, dy: dy };
    });
    var lay = function (every, stagger, lines) {
      var boxes = [];
      var kept = [];
      for (var k = 0; k < shown.length; k += every) {
        var one = shown[k];
        var half = Math.abs(one.dx) * one.size.w / 2 + Math.abs(one.dy) * one.size.h / 2;
        var far = one.out + NUMBER_GAP + half + (stagger && (k / every) % 2 === 1 ? NUMBER_STEP : 0);
        var box = boxAt(one.c[0] + one.dx * far - one.size.w / 2, one.c[1] + one.dy * far - one.size.h / 2,
                        one.size.w, one.size.h);
        if (!within(box, room)) { continue; }
        if ((lines && struck(segments, box, 1)) || !clearOf(box, boxes, 2)) { return null; }
        boxes.push(box);
        kept.push(one);
      }
      return { boxes: boxes, kept: kept };
    };
    var laid = lay(1, false, true) || lay(1, true, true) || lay(1, true, false);
    for (var every = 2; !laid && every <= shown.length; every += 1) { laid = lay(every, true, false); }
    if (!laid || !laid.boxes.length) { return false; }
    laid.boxes.forEach(function (box, k) {
      var made = ctx.text(box.x0, box.y0, laid.kept[k].words, "num ink");
      made.setAttribute("data-position", laid.kept[k].place.index);
    });
    return true;
  }

  // The lines `words` fill at `width` in class `cls`: phrases joined by `joiner` while they fit,
  // a phrase too wide alone broken at its spaces.
  function linesOf(ctx, phrases, joiner, cls, width) {
    var lines = [];
    var line = "";
    var push = function (part, glue) {
      var tried = line === "" ? part : line + glue + part;
      if (line === "" || ctx.measure(tried, cls).w <= width) { line = tried; return; }
      lines.push(line + (glue === ", " ? "," : ""));
      line = part;
    };
    phrases.forEach(function (phrase) {
      if (ctx.measure(phrase, cls).w <= width) { push(phrase, joiner); return; }
      phrase.split(" ").forEach(function (word, at) { push(word, at === 0 ? joiner : " "); });
    });
    if (line !== "") { lines.push(line); }
    return lines;
  }
  // **A look's light, as the description names it**: its color setting's hue held in `made` (a
  // draft's, else the one in force), else its first; or a light written in the task.
  function lightOf(ctx, made, shape) {
    var ref = shape ? shape.color : null;
    if (ref && typeof ref === "object" && typeof ref.light === "string") { return { light: ref, setting: null }; }
    var looks = ctx.desc && ctx.desc.looks ? ctx.desc.looks : {};
    var lights = typeof ref === "string" && own(looks, ref) ? looks[ref] : null;
    if (!lights || !lights.length) { return null; }
    var hue = made && typeof made.values[ref] === "string" ? made.values[ref] : null;
    var found = lights.filter(function (light) { return light && light.light === hue; })[0] || lights[0];
    return found && typeof found.light === "string" ? { light: found, setting: ref } : null;
  }
  // **What `GET /look-preview` is asked of a light** (the plan's Call 12): its set, its hue, its
  // saturation and its macaque luminance (its fraction times its luminance), each in `made`; null
  // where one holds no number.
  function lookQuery(light, made) {
    var saturation = numberIn(light.saturation, made);
    var luminance = numberIn(light.luminance, made);
    var fraction = numberIn(light.fraction, made);
    if (saturation === null || luminance === null || fraction === null || typeof light.set !== "string") { return null; }
    return "set=" + encodeURIComponent(light.set) + "&color=" + encodeURIComponent(light.light) +
      "&saturation=" + encodeURIComponent(String(saturation)) + "&luminance=" + encodeURIComponent(String(fraction * luminance));
  }
  // A look's shape and sizes as its box says them: "ring 0.30 deg, hole 0.15 deg".
  function shapeWords(ctx, made, shape) {
    var named = function (ref) {
      var value = numberIn(ref, made);
      return value === null ? ctx.figure(null) : said(ctx, value, ref);
    };
    if (shape.shape === "ring") { return [shape.shape + " " + named(shape.outer), ctx.words.fixation.hole + " " + named(shape.inner)]; }
    if (shape.shape === "cross") { return [shape.shape + " " + named(shape.size), ctx.words.fixation.bar + " " + named(shape.thickness)]; }
    return [shape.shape + (shape.size !== undefined ? " " + named(shape.size) : "")];
  }
  // Every setting a close-up reads: each look setting, each of its shapes' sizes, each color
  // setting they name and each of its lights' levels.
  function fixationReads(ctx, stim) {
    var names = [];
    var add = function (ref) { if (typeof ref === "string" && names.indexOf(ref) === -1) { names.push(ref); } };
    var looks = ctx.desc.looks || {};
    [stim.looks, stim.act_looks].forEach(function (ref) {
      add(ref);
      var shapes = typeof ref === "string" && own(looks, ref) ? looks[ref] : ref && ref.shape ? [ref] : [];
      shapes.forEach(function (shape) {
        sizesOf(shape).forEach(add);
        add(shape.color);
        var lights = typeof shape.color === "string" && own(looks, shape.color) ? looks[shape.color] :
          shape.color && shape.color.light ? [shape.color] : [];
        lights.forEach(function (light) { if (light) { add(light.saturation); add(light.luminance); add(light.fraction); } });
      });
    });
    return names;
  }

  // **The fixation close-up** (section 5.2, item 4): the stimulus's looks -- as it is shown, and
  // as its change makes it -- side by side, each magnified at true angle: its outline the
  // true-angle loops at its own place in the first eye that sees it, every look at one
  // magnification, on the screen's own background, with a 1 degree scale bar at the look's place
  // (half a degree of true angle either side of it, D tan). Each look is filled with its color's
  // swatch as `wlx serve` answers for it (`GET /look-preview`; `asks` names each query, the page
  // asks, `ctx.answers` holds what it said); until then, outlined. The opened look is lit, under
  // a draft its value in force a quiet outline. Every colored drawing says COLOR_APPROXIMATE.
  function drawFixation(ctx) {
    var screen = ctx.desc && ctx.desc.screen ? ctx.desc.screen : null;
    var vps = screen && screen.viewports ? screen.viewports.filter(function (vp) {
      return finiteNumber(vp.distance_cm) && vp.distance_cm > 0; }) : [];
    if (!vps.length) { return { height: 0 }; }
    var words = ctx.words.fixation || {};
    var want = ctx.focus || ctx.opened;
    var typed = (ctx.drafted || []).indexOf(want) !== -1;
    var looked = (screen.stimuli || []).filter(function (stim) {
      return !stim.array && (shapeOf(ctx, ctx.merged, stim.looks) || shapeOf(ctx, ctx.merged, stim.act_looks));
    });
    var stim = looked.filter(function (one) { return fixationReads(ctx, one).indexOf(want) !== -1; })[0] || looked[0];
    if (!stim) { return { height: 0 }; }
    var vp = vps.filter(function (one) { return seenBy(one, stim.eye); })[0] || vps[0];
    var at = pairIn(stim.at, ctx.merged) || [0, 0];
    var x = eyeX(ctx, vp, at[0], stim.disparity, ctx.merged);
    var y = at[1];
    var center = cmOf(vp, x, y);
    var refs = [stim.looks, stim.act_looks].filter(function (ref) { return shapeOf(ctx, ctx.merged, ref); });
    var answers = ctx.answers || {};
    var asks = [];
    var panels = refs.map(function (ref) {
      var shape = shapeOf(ctx, ctx.merged, ref);
      var light = lightOf(ctx, ctx.merged, shape);
      var query = light ? lookQuery(light.light, ctx.merged) : null;
      if (query !== null && asks.indexOf(query) === -1) { asks.push(query); }
      var reads = [ref].concat(sizesOf(shape));
      if (light) { reads.push(light.setting, light.light.saturation, light.light.luminance, light.light.fraction); }
      var was = typed ? shapeOf(ctx, ctx.inForce, ref) : null;
      return { ref: ref, shape: shape, loops: lookLoops(vp, x, y, shape, ctx.merged) || [],
               was: was ? lookLoops(vp, x, y, was, ctx.inForce) || [] : null, light: light, query: query,
               answer: query !== null && own(answers, query) ? answers[query] : null,
               lit: reads.indexOf(want) !== -1 };
    });
    var reach = 0;
    panels.forEach(function (panel) {
      panel.loops.concat(panel.was || []).forEach(function (loop) {
        loop.forEach(function (p) { reach = Math.max(reach, Math.abs(p[0] - center[0]), Math.abs(p[1] - center[1])); });
      });
    });
    var west = onCircleDeg(x, y, 0.5, 180);
    var east = onCircleDeg(x, y, 0.5, 0);
    var barFrom = cmOf(vp, west[0], west[1]);
    var barTo = cmOf(vp, east[0], east[1]);
    var barHalf = Math.max(Math.abs(barFrom[0] - center[0]), Math.abs(barTo[0] - center[0]));
    var count = panels.length;
    var colW = (ctx.width - 2 * INSET - LOOK_GAP * (count - 1)) / count;
    var ground = clamp(Math.round(colW * 0.62), 76, 140);
    var byWidth = (colW - 2 * GROUND_PAD) / (2 * Math.max(reach, barHalf));
    var byHeight = reach > 0 ? (ground - 2 * GROUND_PAD - BAR_ROOM) / (2 * reach) : Infinity;
    var M = Math.min(byWidth, byHeight);
    if (!(M > 0 && isFinite(M))) { M = byWidth > 0 && isFinite(byWidth) ? byWidth : 1; }
    var titles = panels.map(function (panel) { return linesOf(ctx, [labelOf(ctx, panel.ref)], ", ", "ink", colW); });
    var lineH = ctx.measure("Ag", "ink").h;
    var titleRows = titles.reduce(function (most, lines) { return Math.max(most, lines.length); }, 0);
    var groundTop = INSET + titleRows * (lineH + 1) + 4;
    var background = typeof screen.background === "string" && HEX.test(screen.background) ? screen.background : null;
    var bottom = 0;
    var key = [];
    panels.forEach(function (panel, index) {
      var x0 = INSET + index * (colW + LOOK_GAP);
      var cx = x0 + colW / 2;
      var cy = groundTop + GROUND_PAD + (ground - 2 * GROUND_PAD - BAR_ROOM) / 2;
      var to = function (p) { return [cx + M * (p[0] - center[0]), cy - M * (p[1] - center[1])]; };
      var group = ctx.shape("g", { "class": "fx", "data-look": panel.ref, "data-px-per-cm": M, "data-cx": cx,
                                   "data-cy": cy, "data-x-deg": x, "data-y-deg": y, "data-shape": panel.shape.shape });
      var add = function (tag, attrs, cls) {
        var made = svgNode(tag, attrs);
        if (cls) { made.setAttribute("class", cls); }
        group.appendChild(made);
        return made;
      };
      titles[index].forEach(function (line, row) {
        var size = ctx.measure(line, "ink");
        ctx.text(cx - size.w / 2, INSET + row * (lineH + 1), line, "ink").setAttribute("data-title", panel.ref);
      });
      var rect = add("rect", { x: x0, y: groundTop, width: colW, height: ground }, "fx-ground");
      if (background) { rect.style.fill = background; }
      var srgb = panel.answer && typeof panel.answer.srgb === "string" && HEX.test(panel.answer.srgb) ? panel.answer.srgb : null;
      var cls = "fx-look" + (srgb ? "" : " fx-bare") + (panel.lit ? (typed ? " fx-draft" : " fx-open") : "");
      var look = add("path", { d: pathOf(panel.loops, to), "data-look": panel.ref }, cls);
      if (srgb) { look.style.fill = srgb; look.setAttribute("data-srgb", srgb.toLowerCase()); }
      if (panel.was && panel.lit) {
        add("path", { d: pathOf(panel.was, to), "data-force": "1" }, "force");
      }
      var barY = groundTop + ground - GROUND_PAD - 2;
      var a = to(barFrom);
      var b = to(barTo);
      add("line", { x1: a[0], y1: barY, x2: b[0], y2: barY, "data-bar": "1" }, "fx-bar");
      add("line", { x1: a[0], y1: barY - 3, x2: a[0], y2: barY + 3 }, "fx-bar");
      add("line", { x1: b[0], y1: barY - 3, x2: b[0], y2: barY + 3 }, "fx-bar");
      var y_ = groundTop + ground + 3;
      var degree = ctx.measure(words.degree, "num");
      ctx.text(clamp((a[0] + b[0]) / 2 - degree.w / 2, x0, x0 + colW - degree.w), y_, words.degree, "num")
        .setAttribute("data-bar-words", panel.ref);
      y_ += degree.h + 3;
      linesOf(ctx, shapeWords(ctx, ctx.merged, panel.shape), ", ", panel.lit ? "ink" : "", colW).forEach(function (line) {
        var size = ctx.measure(line, panel.lit ? "ink" : "");
        ctx.text(cx - size.w / 2, y_, line, panel.lit ? "ink" : "").setAttribute("data-says", panel.ref);
        y_ += size.h + 1;
      });
      bottom = Math.max(bottom, y_);
      if (panel.light) {
        var light = panel.light.light;
        var saturation = numberIn(light.saturation, ctx.merged);
        var luminance = numberIn(light.luminance, ctx.merged);
        var fraction = numberIn(light.fraction, ctx.merged);
        var satRow = typeof light.saturation === "string" ? ctx.rows[light.saturation] : null;
        var colorWords = light.light + ", " + (saturation === null ? ctx.figure(null) :
          satRow && satRow.percent ? figure(saturation, satRow) + "%" : figure(saturation, { step: 0.01 })) +
          " " + words.saturation + ", " + (luminance === null || fraction === null ? ctx.figure(null) :
          said(ctx, fraction * luminance, light.luminance));
        var item = { swatch: "fx-sw", words: labelOf(ctx, panel.ref) + ": " + colorWords, wrap: true, keep: true };
        if (srgb) { item.color = srgb; }
        else if (panel.answer) { item.words += " (" + panel.answer.said + ")"; }
        else if (panel.query !== null) { item.words += " (" + words.asking + ")"; }
        key.push(item);
      }
    });
    key.push({ plain: true, words: ctx.words.approximate, wrap: true, keep: true });
    if (typed) {
      var was = valueWords(ctx, ctx.inForce, want, null);
      if (was !== null) { key.push({ swatch: "force", keep: true, words: ctx.words.timeline.in_force + " " + was }); }
    }
    return { height: bottom + 2, key: key, reads: fixationReads(ctx, stim), asks: asks };
  }

  // --- Kinds 5 and 6: the color pairings and the brightness pair (section 5.2, items 5 and 6) ---

  // Display choices, not task numbers: each small array's ground (a square), its ring and its
  // largest disc as shares of that side, the room between arrays across and down and under a
  // ground before its caption; the brightness pair's ground and disc.
  var ARRAY_SIDE = 76;
  var ARRAY_RING = 0.34;
  var ARRAY_DISC = 0.09;
  var TILE_GAP = 12;
  var TILE_ROW_GAP = 10;
  var CAP_GAP = 4;
  var PAIR_GROUND = 64;
  var PAIR_DISC = 18;

  // Python's round(): to the nearest whole number, a half to the even one.
  function roundHalfEven(x) {
    var near = Math.round(x);
    return near - x === 0.5 && near % 2 !== 0 ? near - 1 : near;
  }
  // **A swatch from a hue's linear sRGB** (the plan's Task 10, held to photometry.srgb_hex by
  // tests/test_drawings_js.py): each weight times `scale`, clipped to [0, 1] (none, NaN, as 0),
  // encoded by the sRGB curve to 8 bits, as `srgb_hex` encodes; `clipped` where any weight left
  // [0, 1] before its clip. Null for no three weights.
  function srgbHex(linear, scale) {
    if (!linear || linear.length !== 3) { return null; }
    var hex = "#";
    var clipped = false;
    for (var at = 0; at < 3; at += 1) {
      var weight = Number(linear[at]) * Number(scale);
      if (!(weight >= 0 && weight <= 1)) { clipped = true; }
      weight = weight === weight ? Math.min(Math.max(weight, 0), 1) : 0;
      var level = weight <= 0.0031308 ? 12.92 * weight : 1.055 * Math.pow(weight, 1.0 / 2.4) - 0.055;
      var byte = Math.min(Math.max(roundHalfEven(level * 255.0), 0), 255);
      hex += (byte < 16 ? "0" : "") + byte.toString(16);
    }
    return { hex: hex, clipped: clipped };
  }
  // The pool's colors as the description gives them (drawings._colors), or null for no pool.
  function colorsOf(ctx) {
    var colors = ctx.desc && ctx.desc.colors ? ctx.desc.colors : null;
    return colors && colors.members && colors.members.length ? colors : null;
  }
  // The array the pool colors: the one whose look is a setting drawn as the pairings, else the
  // first array; null for none.
  function poolArray(ctx) {
    var drawn = ctx.desc.drawings || {};
    var arrays = (ctx.desc.screen && ctx.desc.screen.stimuli ? ctx.desc.screen.stimuli : [])
      .filter(function (stim) { return stim.array; }).map(function (stim) { return stim.array; });
    return arrays.filter(function (a) {
      return typeof a.looks === "string" && (drawn[a.looks] || []).indexOf("pairings") !== -1;
    })[0] || arrays[0] || null;
  }
  // Whether a pool's value holds the pairing numbered `bit` (task.Pool: its pairings' numbers
  // summed), by arithmetic, so no pool is bounded by 32 bits.
  function holds(value, bit) {
    return finiteNumber(value) && value >= 1 && Math.floor(value) === value && Math.floor(value / bit) % 2 === 1;
  }
  // The levels `made` sets: the set's own luminance, the lights' luminance (the set's where no
  // setting reads it), the target's fraction (`odd`) and the distractors' (each 1 where none
  // does); null where unknown.
  function levelsOf(colors, made) {
    var set = finiteNumber(colors.set_cd_m2) && colors.set_cd_m2 > 0 ? colors.set_cd_m2 : null;
    var given = function (ref, otherwise) {
      return ref === null || ref === undefined ? otherwise : numberIn(ref, made);
    };
    return { set: set, luminance: given(colors.luminance, set), odd: given(colors.odd_fraction, 1),
             fraction: given(colors.fraction, 1) };
  }
  // A hue's swatch at `luminance` cd/m2 times `fraction` (scaled as luminance / set x fraction);
  // null where a number or the hue's linear sRGB is unknown.
  function swatchAt(colors, hue, levels, fraction) {
    var linear = own(colors.linear, hue) ? colors.linear[hue] : null;
    if (!linear || levels.set === null || levels.luminance === null || fraction === null) { return null; }
    return srgbHex(linear, levels.luminance / levels.set * fraction);
  }
  // **Whether the set is past what an sRGB screen shows at the lights' luminance**: any hue at
  // full leaves [0, 1]. The rig then realizes every color of the set paler together (or refuses),
  // photometry.realize, so each swatch at that luminance is only near, and the key says so.
  function setClips(colors, levels) {
    return Object.keys(colors.linear || {}).some(function (hue) {
      var swatch = swatchAt(colors, hue, levels, 1);
      return Boolean(swatch && swatch.clipped);
    });
  }
  function clipWords(ctx, colors, levels) {
    return { plain: true, wrap: true, keep: true, words: ctx.words.pairings.clipped + " " +
      said(ctx, levels.luminance, colors.luminance) };
  }
  // A disc filled with its swatch (from data, the one color not a token), marked for the tests;
  // outlined where none is known or where it is the ground's own color; ringed teal where the
  // opened setting sets it, dashed under a draft.
  function poolDisc(parent, attrs, swatch, ground, lit, typed) {
    var cls = "pr-disc" + (swatch ? "" : " pr-bare") +
      (swatch && ground && swatch.hex === ground.toLowerCase() ? " pr-edge" : "") +
      (lit ? " pr-lit" + (typed ? " pr-dash" : "") : "");
    var disc = svgNode("circle", attrs);
    disc.setAttribute("class", cls);
    if (swatch) {
      disc.style.fill = swatch.hex;
      disc.setAttribute("data-srgb", swatch.hex);
      if (swatch.clipped) { disc.setAttribute("data-clipped", "1"); }
    }
    parent.appendChild(disc);
    return disc;
  }
  function groundOf(ctx) {
    var screen = ctx.desc.screen || {};
    return typeof screen.background === "string" && HEX.test(screen.background) ? screen.background : null;
  }
  // Which discs the opened setting lights: every one for the lights' luminance, the target for
  // its fraction, the distractors for theirs (section 5.3's "every color together; the
  // distractors only", and the drawings' try-out revision's twin).
  function litBy(ctx, colors) {
    var want = ctx.focus || ctx.opened;
    return { odd: want === colors.luminance || want === colors.odd_fraction,
             among: want === colors.luminance || want === colors.fraction,
             typed: (ctx.drafted || []).indexOf(want) !== -1 };
  }
  // A color setting's hue in `made` (a draft's or the value in force), null for none.
  function hueIn(made, name) {
    var value = made && made.values && typeof name === "string" ? made.values[name] : null;
    return typeof value === "string" ? value : null;
  }
  // **The arrays a color setting names** (section 5.3, "the pairing named"): opening the array's
  // odd look's setting (`array.looks`) names each array whose odd disc is its hue, opening its
  // distractors' (`array.among`) each array whose distractors are; the hue in the draft (`now`)
  // and, where a draft of it stands (`typed`), the hue in force (`was`); `held` where a person
  // holds it (`rows[name].held`, web._drawing_values), so it plays instead of the pool's on every
  // trial. Null for any other setting.
  function namedBy(ctx, array) {
    var want = ctx.focus || ctx.opened;
    var role = array && want === array.looks ? "odd" : array && want === array.among ? "among" : null;
    if (!role) { return null; }
    var typed = (ctx.drafted || []).indexOf(want) !== -1;
    var row = ctx.rows ? ctx.rows[want] : null;
    return { role: role, now: hueIn(ctx.merged, want), was: typed ? hueIn(ctx.inForce, want) : null,
             typed: typed, held: Boolean(row && row.held) };
  }
  // **The hues that play instead of the pool's** (the drawings' try-out revision, Ruling 8): a
  // look a person holds plays on every trial instead of the pairing's own (taskd's pairing step,
  // "a look a person holds, whose value plays instead"), so a hue drafted on a color's card, or
  // held, is drawn on every pooled array as it would play: `odd` and `among`, each that role's hue
  // in the draft where its setting is drafted or held, else null (the pairing's own hue plays).
  function playsInstead(ctx, array) {
    var role = function (name) {
      if (typeof name !== "string") { return null; }
      var row = ctx.rows ? ctx.rows[name] : null;
      var given = (ctx.drafted || []).indexOf(name) !== -1 || Boolean(row && row.held);
      return given ? hueIn(ctx.merged, name) : null;
    };
    return array ? { odd: role(array.looks), among: role(array.among) } : { odd: null, among: null };
  }
  function poolReads(colors, extra) {
    return [colors.pool, colors.luminance, colors.odd_fraction, colors.fraction].concat(extra || [])
      .filter(function (name) { return typeof name === "string"; });
  }

  // **The color pairings** (section 5.2, item 5): one small array per pairing the pool holds, in
  // the pool's order, captioned "<target> among <distractor>": `Number of discs` discs on a ring (a
  // sketch, not to scale: the screen drawing has the sizes), the target where it stands, at the
  // lights' luminance, the rest at its fraction, each swatch from the hue's linear sRGB
  // (srgbHex). A pairing the draft adds is framed teal and dashed, one it takes off is drawn in its
  // place framed by the quiet in-force outline, its caption struck through. With the target's or
  // the distractors' color opened, the arrays it names (namedBy) have those discs ringed teal and
  // their caption teal. **A hue drafted or held on either color's card is drawn as it would play**
  // (playsInstead; the drawings' try-out revision, Ruling 8): every array with that role's discs in
  // that hue, captioned as it plays (`data-odd` and `data-among` the hues drawn), and, where that
  // card is opened, every array named by it, those discs ringed teal, dashed under its draft; an
  // array the hue leaves with one color says so, its target disc in the in-force outline: by
  // brightness alone where the target's share and the distractors' differ (`one_color`, the
  // rig's `pairing-one-color` warning's words; the whole-build review's M2), else `no_target`.
  // Every array as wide as the widest caption, as many to a row as fit, the rows centered. Every
  // colored drawing says COLOR_APPROXIMATE.
  function drawPairings(ctx) {
    var colors = colorsOf(ctx);
    if (!colors) { return { height: 0 }; }
    var words = ctx.words.pairings || {};
    var now = numberIn(colors.pool, ctx.merged);
    var was = numberIn(colors.pool, ctx.inForce);
    var array = poolArray(ctx);
    var instead = playsInstead(ctx, array);
    var tiles = colors.members.map(function (member) {
      var inNow = holds(now, member[0]);
      var inWas = holds(was, member[0]);
      var odd = instead.odd !== null ? instead.odd : String(member[1]);
      var among = instead.among !== null ? instead.among : String(member[2]);
      return { bit: member[0], odd: odd, among: among, none: odd === among,
               state: inNow && inWas ? "kept" : inNow ? "added" : inWas ? "removed" : null };
    }).filter(function (tile) { return tile.state !== null; });
    var n = array ? numberIn(array.n, ctx.merged) : null;
    n = n === null ? 1 : clamp(Math.floor(n), 1, MOST_OBJECTS);
    // A sketch: the ring at the first layout (0 where a range draws it), the target at place 0
    // whatever "Target position" says (the screen drawing shows where it may stand).
    var layouts = array ? layoutsOf(array, ctx.merged, false) : null;
    var phase = layouts && !layouts.band ? layouts.turns[0] : 0;
    var target = 0;
    var levels = levelsOf(colors, ctx.merged);
    // One color and one brightness leave no target; one color alone, a target told by its
    // brightness only (the two shares unknown read as differing: never "no target" on doubt).
    var oneLevel = levels.odd !== null && levels.fraction !== null && levels.odd === levels.fraction;
    var ground = groundOf(ctx);
    var lit = litBy(ctx, colors);
    var named = namedBy(ctx, array);
    // The opened color plays instead of the pool's: it names every array, as it would play.
    var every = Boolean(named && named.now !== null && instead[named.role] !== null);
    var avail = ctx.width - 2 * INSET;
    var colW = Math.min(avail, tiles.reduce(function (most, tile) {
      tile.words = tile.none ? (oneLevel ? words.no_target : words.one_color) :
        tile.odd + " " + words.among + " " + tile.among;
      return Math.max(most, ctx.measure(tile.words, "ink").w);
    }, ARRAY_SIDE));
    var side = Math.min(ARRAY_SIDE, colW);
    var cols = Math.max(1, Math.min(tiles.length, Math.floor((avail + TILE_GAP) / (colW + TILE_GAP))));
    var left = INSET + Math.max(0, (avail - cols * colW - (cols - 1) * TILE_GAP) / 2);
    var lineH = ctx.measure("Ag", "ink").h;
    tiles.forEach(function (tile) { tile.lines = linesOf(ctx, [tile.words], " ", "ink", colW); });
    var R = side * ARRAY_RING;
    var r = n > 1 ? Math.min(side * ARRAY_DISC, R * Math.sin(Math.PI / n) * 0.8) : side * ARRAY_DISC;
    r = Math.max(r, 1.5);
    var top = INSET;
    var bottom = INSET;
    var clipped = false;
    for (var start = 0; start < tiles.length; start += cols) {
      var row = tiles.slice(start, start + cols);
      var rows = row.reduce(function (most, tile) { return Math.max(most, tile.lines.length); }, 1);
      row.forEach(function (tile, column) {
        var cx = left + column * (colW + TILE_GAP) + colW / 2;
        var gx = cx - side / 2;
        var group = ctx.shape("g", { "class": "pr-tile", "data-pairing": tile.bit, "data-odd": tile.odd,
                                     "data-among": tile.among, "data-state": tile.state });
        // Named by the opened color: every array where its hue plays instead of the pool's, else
        // each whose own hue it is.
        var hueOf = named ? (named.role === "odd" ? tile.odd : tile.among) : null;
        var tileNamed = named && (every || (named.now !== null && hueOf === named.now)) ? "now" : null;
        if (tileNamed) { group.setAttribute("data-named", tileNamed); }
        var rect = svgNode("rect", { x: gx, y: top, width: side, height: side, "class": "pr-ground" });
        if (ground) { rect.style.fill = ground; }
        group.appendChild(rect);
        if (tile.state !== "kept") {
          group.appendChild(svgNode("rect", { x: gx - 2, y: top - 2, width: side + 4, height: side + 4,
            "class": "pr-frame " + (tile.state === "added" ? "draft" : "force") }));
        }
        var odd = swatchAt(colors, tile.odd, levels, levels.odd);
        var among = swatchAt(colors, tile.among, levels, levels.fraction);
        clipped = clipped || Boolean(odd && odd.clipped) || Boolean(among && among.clipped);
        if (tile.none) { group.setAttribute("data-none", "1"); }
        for (var i = 0; i < n; i += 1) {
          var angle = (phase + 360.0 * i / n) * RAD;
          var role = i === target ? "odd" : "among";
          var mine = tileNamed !== null && role === named.role;
          // No target: where the target would stand, the in-force outline, never teal.
          var lost = tile.none && role === "odd";
          var ringed = poolDisc(group, { cx: cx + R * Math.cos(angle), cy: top + side / 2 - R * Math.sin(angle), r: r,
                                       "data-role": role }, role === "odd" ? odd : among, ground,
                              !lost && (lit[role] || mine), lit.typed);
          if (lost) { ringed.setAttribute("class", ringed.getAttribute("class") + " pr-was"); }
        }
        var cls = tileNamed === "now" ? "pr-cap pr-named" : tile.state === "removed" ? "pr-cap" : "ink pr-cap";
        tile.lines.forEach(function (line, at) {
          var size = ctx.measure(line, cls);
          var tx = cx - size.w / 2;
          var ty = top + side + CAP_GAP + at * (lineH + 1);
          var made = ctx.text(tx, ty, line, cls);
          made.setAttribute("data-caption", tile.bit);
          group.appendChild(made);
          if (tile.state === "removed") {
            var y = ty + size.ascent * 0.68;
            group.appendChild(svgNode("line", { x1: tx - 1, y1: y, x2: tx + size.w + 1, y2: y, "class": "pr-strike" }));
          }
        });
      });
      bottom = top + side + CAP_GAP + rows * (lineH + 1);
      top = bottom + TILE_ROW_GAP;
    }
    var key = [];
    var states = tiles.map(function (tile) { return tile.state; });
    if (states.indexOf("added") !== -1) { key.push({ swatch: "draft", words: words.added }); }
    if (states.indexOf("removed") !== -1) { key.push({ swatch: "force", words: words.removed }); }
    if (named && named.now !== null) {
      key.push({ plain: true, words: (named.role === "odd" ? words.named_odd : words.named_among) + " " + named.now });
    }
    if (named && named.was !== null && named.was !== named.now) {
      key.push({ swatch: "force", keep: true, words: ctx.words.timeline.in_force + ": " + named.was +
                 (named.held ? ", " + words.held : "") });
    } else if (named && named.held && named.now !== null) {
      key.push({ plain: true, keep: true, words: ctx.words.timeline.in_force + ": " + named.now + ", " + words.held });
    }
    if (clipped || setClips(colors, levels)) { key.push(clipWords(ctx, colors, levels)); }
    key.push({ plain: true, words: words.sketch });
    key.push({ plain: true, wrap: true, keep: true, words: ctx.words.approximate });
    var extra = array ? [array.n, array.phase, array.looks, array.among] : [];
    return { height: tiles.length ? bottom + 2 : 0, key: key, reads: poolReads(colors, extra) };
  }

  // **The brightness pair** (section 5.2, item 6): the target and a distractor of the first
  // pairing the pool holds (in the draft, else in force, else its first), **each in the hue that
  // plays** -- a hue drafted or held on either color's card in place of the pairing's own, as the
  // pairings drawing draws it (playsInstead; the whole-build review's M1) -- side by side on the
  // screen's ground at the draft's levels, each saying its cd/m2 (figure, by the lights'
  // luminance setting) and its share of the color brightness (the drawings' try-out revision:
  // "Target brightness" and "Distractor brightness", each a percent of "Color brightness"); under
  // a draft the levels in force in the key. Every colored drawing says COLOR_APPROXIMATE.
  function drawBrightness(ctx) {
    var colors = colorsOf(ctx);
    if (!colors) { return { height: 0 }; }
    var words = ctx.words.pairings || {};
    var now = numberIn(colors.pool, ctx.merged);
    var was = numberIn(colors.pool, ctx.inForce);
    var member = colors.members.filter(function (one) { return holds(now, one[0]); })[0] ||
      colors.members.filter(function (one) { return holds(was, one[0]); })[0] || colors.members[0];
    var array = poolArray(ctx);
    var instead = playsInstead(ctx, array);
    var levels = levelsOf(colors, ctx.merged);
    var ground = groundOf(ctx);
    var lit = litBy(ctx, colors);
    var levelOf = function (made, fraction) {
      var at = levelsOf(colors, made);
      return at.luminance === null || fraction === null ? null : at.luminance * fraction;
    };
    var shareWords = function (fraction, ref) {
      if (fraction === null) { return null; }
      var row = typeof ref === "string" ? ctx.rows[ref] : null;
      var shown = row ? figure(fraction, row) : figure(fraction * 100, { step: 1 }) + "%";
      return (row && row.percent ? shown + "%" : shown) + " " + words.of_full;
    };
    var discs = [
      { role: "odd", hue: instead.odd !== null ? instead.odd : String(member[1]), fraction: levels.odd,
        ref: colors.odd_fraction, name: words.odd },
      { role: "among", hue: instead.among !== null ? instead.among : String(member[2]), fraction: levels.fraction,
        ref: colors.fraction, name: words.distractor }
    ];
    var colW = (ctx.width - 2 * INSET - LOOK_GAP) / 2;
    var side = Math.min(PAIR_GROUND, colW);
    var lineH = ctx.measure("Ag", "ink").h;
    var bottom = 0;
    var clipped = false;
    discs.forEach(function (one, index) {
      var x0 = INSET + index * (colW + LOOK_GAP);
      var cx = x0 + colW / 2;
      var group = ctx.shape("g", { "class": "br-one", "data-role": one.role, "data-hue": one.hue });
      var rect = svgNode("rect", { x: cx - side / 2, y: INSET, width: side, height: side, "class": "pr-ground" });
      if (ground) { rect.style.fill = ground; }
      group.appendChild(rect);
      var swatch = swatchAt(colors, one.hue, levels, one.fraction);
      clipped = clipped || Boolean(swatch && swatch.clipped);
      var level = levelOf(ctx.merged, one.fraction);
      var disc = poolDisc(group, { cx: cx, cy: INSET + side / 2, r: Math.min(PAIR_DISC, side / 2 - 4),
                                   "data-role": one.role }, swatch, ground, lit[one.role], lit.typed);
      if (level !== null) { disc.setAttribute("data-cd-m2", level); }
      var says = [[one.name, "ink"], [one.hue, ""],
                  [level === null ? figure(null) : said(ctx, level, colors.luminance), lit[one.role] ? "num strong" : "num ink"]];
      if (one.fraction !== null) { says.push([shareWords(one.fraction, one.ref), ""]); }
      var y = INSET + side + CAP_GAP;
      says.forEach(function (pair) {
        linesOf(ctx, [pair[0]], " ", pair[1], colW).forEach(function (line) {
          var size = ctx.measure(line, pair[1]);
          var made = ctx.text(cx - size.w / 2, y, line, pair[1]);
          made.setAttribute("data-says", one.role);
          group.appendChild(made);
          y += Math.max(size.h, lineH) + 1;
        });
      });
      bottom = Math.max(bottom, y);
    });
    var key = [];
    if (clipped || setClips(colors, levels)) { key.push(clipWords(ctx, colors, levels)); }
    key.push({ plain: true, wrap: true, keep: true, words: ctx.words.approximate });
    var reads = poolReads(colors, array ? [array.looks, array.among] : []);
    // The levels in force beside a draft of a level; a drafted hue moves no level.
    var drafted = poolReads(colors).some(function (name) { return (ctx.drafted || []).indexOf(name) !== -1; });
    if (drafted) {
      var before = levelsOf(colors, ctx.inForce);
      var oddWas = levelOf(ctx.inForce, before.odd);
      var amongWas = levelOf(ctx.inForce, before.fraction);
      if (oddWas !== null && amongWas !== null) {
        key.push({ plain: true, keep: true, words: ctx.words.timeline.in_force + ": " + words.odd + " " +
          said(ctx, oddWas, colors.luminance) + ", " + words.distractor + " " + said(ctx, amongWas, colors.luminance) });
      }
    }
    return { height: bottom + 2, key: key, reads: reads };
  }

  // --- Kinds 7 to 9: the special trials' shares, the answers counted, the staircase -----------

  // Display choices (the design's section 7), not task numbers: a share's cell and the gap
  // between cells; the legend's swatch, its gap from the grid, and the narrowest legend column
  // kept beside the grid; the gap that sets the cells past 100 apart, its rule in the middle; the
  // most cells past 100 drawn (the words say the whole of it).
  var GRID = 10;
  var CELL = 14;
  var CELL_GAP = 2;
  var SWATCH = 12;
  var LEGEND_GAP = 16;
  var LEGEND_MIN = 170;
  var OVER_GAP = 16;
  var MOST_OVER = 300;
  // Each special kind's fill and pattern, in the description's order (section 5.2, item 7):
  // the share of ink in each falls from solid through holes, lines and dots, so each reads apart
  // in grayscale as well as by its pattern; a sixth kind and beyond take them again.
  var SHARE_PATTERNS = ["solid", "holes", "lines", "dots"];
  var shareDefs = 0;

  // check.special_share: a finite number above 0 as it is, anything else 0.
  function shareOf(value) { return finiteNumber(value) ? Math.max(value, 0) : 0; }
  // A percent or a share as its box shows it, with its "%": a fraction by figure's x100.
  function percentWords(ctx, value, name) {
    var row = typeof name === "string" ? ctx.rows[name] : null;
    if (row && (row.percent || row.unit === "percent")) { return figure(value, row) + "%"; }
    return said(ctx, value, name);
  }
  // The patterns a shares drawing fills its cells with, once per drawing, each id its own on the
  // page (two panes may be drawn at once). Returns {pattern: "url(#id)"}.
  function shareFills(ctx) {
    shareDefs += 1;
    var tag = "wlx-share-" + shareDefs + "-";
    var defs = ctx.shape("defs", {});
    var fills = { solid: null };
    var make = function (name, size, transform, parts) {
      var pattern = svgNode("pattern", { id: tag + name, width: size, height: size,
                                         patternUnits: "userSpaceOnUse" });
      if (transform) { pattern.setAttribute("patternTransform", transform); }
      parts.forEach(function (part) { pattern.appendChild(svgNode(part[0], part[1])); });
      defs.appendChild(pattern);
      fills[name] = "url(#" + tag + name + ")";
    };
    make("holes", 5, null, [["rect", { x: 0, y: 0, width: 5, height: 5, "class": "sh-ink" }],
                            ["circle", { cx: 2.5, cy: 2.5, r: 1.5, "class": "sh-paper" }]]);
    make("lines", 4, "rotate(45)", [["rect", { x: 0, y: 0, width: 4, height: 4, "class": "sh-paper" }],
                                     ["rect", { x: 0, y: 0, width: 1.8, height: 4, "class": "sh-ink" }]]);
    make("dots", 5, null, [["rect", { x: 0, y: 0, width: 5, height: 5, "class": "sh-paper" }],
                           ["circle", { cx: 2.5, cy: 2.5, r: 1.25, "class": "sh-ink" }]]);
    return fills;
  }
  // A cell (or a legend's swatch) of special kind `index`, filled with its pattern.
  function shareCell(ctx, fills, index, x, y, size, attrs) {
    var pattern = SHARE_PATTERNS[index % SHARE_PATTERNS.length];
    var cell = ctx.shape("rect", { x: x, y: y, width: size, height: size }, "sh-cell sh-" + pattern);
    if (fills[pattern]) { cell.style.fill = fills[pattern]; }
    cell.setAttribute("data-pattern", pattern);
    Object.keys(attrs || {}).forEach(function (name) { cell.setAttribute(name, attrs[name]); });
    return cell;
  }

  // **The special trials' shares** (section 5.2, item 7; Q5): a 10 x 10 grid, a cell a percent,
  // each special kind's cells in the description's order, each with its own fill and pattern,
  // the rest "normal search". **Past 100 the overflow is drawn**: the 100 cells, then the cells
  // past them outlined beyond the grid, and the words of what past 100 means
  // (check.IN_PROPORTION). The share focused is ringed teal. A legend beside the grid (below it
  // where the drawing is narrow) names each kind with its percent.
  function drawShares(ctx) {
    var specials = ctx.desc.specials || [];
    if (!specials.length) { return { height: 0 }; }
    var want = ctx.focus || ctx.opened;
    var plan = ctx.words.plan || {};
    var shares = specials.map(function (special) {
      return { name: special.share, label: special.label || labelOf(ctx, special.share),
               value: shareOf(numberIn(special.share, ctx.merged)), kind: special.kind };
    });
    var total = shares.reduce(function (sum, share) { return sum + share.value; }, 0);
    var cells = [];
    var overCount = 0;
    if (total > GRID * GRID) {
      // **Past 100 the rig draws each kind in proportion** (check.IN_PROPORTION; the whole-build
      // review's I2): the hundred cells are each kind's value / total of them, by largest
      // remainder so they sum to 100 (ties to the kind listed first), and what was asked past 100
      // is drawn apart, as cells of no kind.
      var exact = shares.map(function (share) { return share.value / total * GRID * GRID; });
      var counts = exact.map(function (one) { return Math.floor(one); });
      var left = GRID * GRID - counts.reduce(function (sum, one) { return sum + one; }, 0);
      var order = exact.map(function (one, index) { return index; });
      order.sort(function (a, b) {
        var by = (exact[b] - counts[b]) - (exact[a] - counts[a]);
        return by !== 0 ? by : a - b;
      });
      for (var n = 0; n < left; n += 1) { counts[order[n % order.length]] += 1; }
      counts.forEach(function (count, index) {
        for (var at = 0; at < count; at += 1) { cells.push(index); }
      });
      overCount = Math.min(Math.round(total - GRID * GRID), MOST_OVER);
    } else {
      var reached = 0;
      shares.forEach(function (share, index) {
        var from = Math.round(reached);
        reached += share.value;
        var to = Math.min(Math.round(reached), GRID * GRID);
        for (var at = from; at < to; at += 1) { cells.push(index); }
      });
    }
    var fills = shareFills(ctx);
    var pitch = CELL + CELL_GAP;
    var gridW = GRID * pitch - CELL_GAP;
    var x0 = INSET;
    var y0 = INSET;
    for (var at = 0; at < GRID * GRID; at += 1) {
      var cx = x0 + (at % GRID) * pitch;
      var cy = y0 + Math.floor(at / GRID) * pitch;
      if (at < cells.length) {
        var index = cells[at];
        var made = shareCell(ctx, fills, index, cx, cy, CELL, { "data-cell": at + 1, "data-share": shares[index].name });
        if (shares[index].name === want) { made.setAttribute("class", made.getAttribute("class") + " sh-open"); }
      } else {
        ctx.shape("rect", { x: cx, y: cy, width: CELL, height: CELL, "data-cell": at + 1, "data-share": "" }, "sh-cell sh-normal");
      }
    }
    var bottom = y0 + GRID * pitch - CELL_GAP;
    if (overCount > 0) {
      // The cells past 100 stand apart from the grid: a hairline rule across it, in the gap between.
      var ruleY = bottom + OVER_GAP / 2;
      ctx.shape("line", { x1: x0, y1: ruleY, x2: x0 + gridW, y2: ruleY }, "sh-rule");
      var top = bottom + OVER_GAP;
      for (var k = 0; k < overCount; k += 1) {
        var ox = x0 + (k % GRID) * pitch;
        var oy = top + Math.floor(k / GRID) * pitch;
        ctx.shape("rect", { x: ox + 0.5, y: oy + 0.5, width: CELL - 1, height: CELL - 1,
                            "data-over": GRID * GRID + k + 1, "data-share": "" }, "sh-over");
      }
      bottom = top + Math.ceil(overCount / GRID) * pitch - CELL_GAP;
    }
    // The legend: beside the grid where a column of LEGEND_MIN fits, else under it.
    var beside = ctx.width - INSET - (x0 + gridW + LEGEND_GAP) >= LEGEND_MIN;
    var lx = beside ? x0 + gridW + LEGEND_GAP : INSET;
    var ly = beside ? y0 : bottom + LEGEND_GAP;
    var textX = lx + SWATCH + 6;
    var col = ctx.width - INSET - textX;
    var lineH = ctx.measure("Ag", "ink").h;
    var entry = function (swatch, words, cls, attrs) {
      swatch(lx, ly + Math.max(0, (lineH - SWATCH) / 2));
      linesOf(ctx, [words], " ", cls, col).forEach(function (line) {
        var text = ctx.text(textX, ly, line, cls);
        Object.keys(attrs).forEach(function (name) { text.setAttribute(name, attrs[name]); });
        ly += lineH + 1;
      });
      ly += 3;
    };
    shares.forEach(function (share, index) {
      entry(function (x, y) { shareCell(ctx, fills, index, x, y, SWATCH, { "data-swatch": share.name }); },
            share.label + " " + percentWords(ctx, share.value, share.name),
            share.name === want ? "strong" : "ink", { "data-legend": share.name });
    });
    var first = shares[0].name;
    var rest = total < 100 ? figure(100 - total, ctx.rows[first]) + " " + ctx.words.normal :
      plan.none + " " + ctx.words.normal;
    entry(function (x, y) {
      ctx.shape("rect", { x: x, y: y, width: SWATCH, height: SWATCH, "data-swatch": "" }, "sh-cell sh-normal");
    }, rest, "ink", { "data-legend": "" });
    if (total > 100) {
      var past = ctx.words.past_100.replace("{n}", figure(total - 100, ctx.rows[first]));
      entry(function (x, y) {
        ctx.shape("rect", { x: x + 0.5, y: y + 0.5, width: SWATCH - 1, height: SWATCH - 1, "data-swatch": "over" }, "sh-over");
      }, past, "ink", { "data-past": "1" });
    }
    var key = [{ plain: true, wrap: total > 100, words: total > 100 ? plan.cell_over : plan.cell }];
    var names = shares.map(function (share) { return share.name; });
    var typed = names.some(function (name) { return (ctx.drafted || []).indexOf(name) !== -1; });
    if (typed) {
      key.push({ plain: true, wrap: true, keep: true, words: ctx.words.timeline.in_force + ": " + shares.map(function (share) {
        return share.label + " " + percentWords(ctx, shareOf(numberIn(share.name, ctx.inForce)), share.name);
      }).join(", ") });
    }
    return { height: Math.max(bottom, ly - 3) + INSET, key: key, reads: names };
  }

  // **The least right answers of `window` meeting `bar`, as the scheduler compares them**
  // (scheduler.Scheduler._met_up: `right / of >= proportion`, the window full; a move back where
  // `right / of < proportion`, so below this count): window + 1 where no count meets it (a bar
  // past 1); null for a bar or a window that is no number, or a window that is no whole number
  // of at least 1 (task.rule_at reads a window so). Held to that comparison by
  // tests/test_drawings_js.py.
  function needed(bar, window) {
    if (!finiteNumber(bar) || !finiteNumber(window) || window < 1 || Math.floor(window) !== window) {
      return null;
    }
    for (var right = 0; right <= window; right += 1) {
      if (right / window >= bar) { return right; }
    }
    return window + 1;
  }
  // task.rule_at's window: a setting's value read as the nearest whole number, at least 1; null
  // for no number.
  function windowOf(value) { return finiteNumber(value) ? Math.max(1, Math.floor(value + 0.5)) : null; }
  // scheduler._margin: the nearest whole number from 0, 0 where it gives none.
  function marginOf(value) { return finiteNumber(value) ? Math.max(0, Math.trunc(value + 0.5)) : 0; }

  // Display choices: an answer's cell, the gap between cells, how many to a row (25 where they
  // fit, else 10), the margin's band under its row, and the gap between the two bars.
  var ANSWER = 10;
  var ANSWER_GAP = 2;
  var ANSWER_ROWS = [25, 10];
  var BAND = 3;
  var BAR_GAP = 14;

  // **The answers counted** (section 5.2, item 8): for each bar the plan suggests by (move up,
  // move back), its window's answers as cells, the right answers its bar counts filled up to the
  // bar's cell, marked ("at least 40 of the last 50"; "fewer than 25 of the last 50" to move
  // back), and the margin as a band under the counts a suggestion standing still holds at: below
  // the bar to move up, from it to move back (scheduler.holds). The opened bar's cell is teal;
  // under a draft, the bar's cell in force a quiet dashed outline.
  function drawAnswers(ctx) {
    var plan = ctx.desc.plan;
    if (!plan) { return { height: 0 }; }
    var words = ctx.words.plan || {};
    var want = ctx.focus || ctx.opened;
    var margin = marginOf(numberIn(plan.margin, ctx.merged));
    var marginWas = marginOf(numberIn(plan.margin, ctx.inForce));
    var marginOpen = want === plan.margin;
    var typed = function (name) { return (ctx.drafted || []).indexOf(name) !== -1; };
    var avail = ctx.width - 2 * INSET;
    var pitch = ANSWER + ANSWER_GAP;
    var cols = ANSWER_ROWS.filter(function (n) { return n * pitch - ANSWER_GAP <= avail; })[0] || ANSWER_ROWS[ANSWER_ROWS.length - 1];
    var lineH = ctx.measure("Ag", "ink").h;
    var y = INSET;
    var key = [];
    var reads = [];
    var moves = [["up", plan.up], ["back", plan.back]].filter(function (pair) { return pair[1] && pair[1].length === 2; });
    moves.forEach(function (pair, at) {
      var move = pair[0];
      var barRef = pair[1][0];
      var windowRef = pair[1][1];
      reads.push(barRef, windowRef);
      var bar = numberIn(barRef, ctx.merged);
      var window = windowOf(numberIn(windowRef, ctx.merged));
      var need = window === null ? null : needed(bar, window);
      var open = want === barRef || want === windowRef ||
        (want === ctx.opened && ctx.members.indexOf(barRef) !== -1 && ctx.members.indexOf(windowRef) !== -1);
      var group = ctx.shape("g", { "class": "an-row", "data-move": move, "data-needed": need === null ? "" : need,
                                   "data-window": window === null ? "" : window });
      var said = labelOf(ctx, barRef) + " " + (bar === null ? figure(null) : percentWords(ctx, bar, barRef)) + ": ";
      if (need === null) {
        said += figure(null);
      } else if (need > window) {
        said += words.never.replace("{w}", figure(window, ctx.rows[windowRef]));
      } else {
        said += (move === "up" ? words.at_least : words.fewer) + " " + figure(need, ctx.rows[windowRef]) + " " +
          words.of_last + " " + figure(window, ctx.rows[windowRef]);
      }
      linesOf(ctx, [said], " ", open ? "strong" : "ink", avail).forEach(function (line) {
        var text = ctx.text(INSET, y, line, open ? "strong" : "ink");
        text.setAttribute("data-says", move);
        group.appendChild(text);
        y += lineH + 1;
      });
      y += 3;
      if (window === null) { return; }
      var rowPitch = ANSWER + BAND + 3;
      var cellAt = function (k) {
        return { x: INSET + ((k - 1) % cols) * pitch, y: y + Math.floor((k - 1) / cols) * rowPitch };
      };
      // The margin's band: the counts a suggestion standing still holds at (scheduler.holds).
      var lo = move === "up" ? need - margin : need;
      var hi = move === "up" ? need - 1 : need + margin - 1;
      lo = Math.max(1, lo);
      hi = Math.min(window, hi);
      if (need !== null && need <= window && margin > 0 && lo <= hi) {
        group.setAttribute("data-band", lo + " " + hi);
        for (var k = lo; k <= hi; k += 1) {
          var spot = cellAt(k);
          var end = k === hi || k % cols === 0;
          var band = svgNode("rect", { x: spot.x, y: spot.y + ANSWER + 1, width: ANSWER + (end ? 0 : ANSWER_GAP),
                                       height: BAND, "class": "an-band" + (marginOpen ? " an-open" : "") });
          group.appendChild(band);
        }
      }
      for (var cell = 1; cell <= window; cell += 1) {
        var at2 = cellAt(cell);
        var cls = cell === need ? "an-bar" + (open ? " an-open" : "") : need !== null && cell < need ? "an-right" : "an-empty";
        var rect = svgNode("rect", { x: at2.x, y: at2.y, width: ANSWER, height: ANSWER, "data-cell": cell, "class": cls });
        if (cell === need) { rect.setAttribute("data-bar", "1"); }
        group.appendChild(rect);
      }
      // The bar's cell in force, under a draft of what this bar reads.
      if (typed(barRef) || typed(windowRef)) {
        var was = needed(numberIn(barRef, ctx.inForce), windowOf(numberIn(windowRef, ctx.inForce)));
        if (was !== null && was >= 1 && was <= window && was !== need) {
          var old = cellAt(was);
          group.appendChild(svgNode("rect", { x: old.x - 1.5, y: old.y - 1.5, width: ANSWER + 3, height: ANSWER + 3,
                                              "class": "force", "data-force": was }));
        }
      }
      y += Math.ceil(window / cols) * rowPitch - BAND - 3 + (margin > 0 ? BAND + 1 : 0);
      if (at < moves.length - 1) { y += BAR_GAP; }
    });
    reads.push(plan.margin);
    key.push({ swatch: "an-right", words: words.right });
    key.push({ swatch: "an-bar", words: words.bar });
    if (margin > 0) {
      key.push({ swatch: "an-band", wrap: true, words: words.band.replace("{m}", figure(margin, ctx.rows[plan.margin])) });
    }
    if (reads.some(typed)) {
      var parts = moves.map(function (pair) {
        var need = needed(numberIn(pair[1][0], ctx.inForce), windowOf(numberIn(pair[1][1], ctx.inForce)));
        var window = windowOf(numberIn(pair[1][1], ctx.inForce));
        return need === null ? figure(null) : figure(need) + " " + words.of_last + " " + figure(window);
      });
      key.push({ swatch: "force", wrap: true, keep: true, words: ctx.words.timeline.in_force + ": " + parts.join(", ") +
        (marginWas !== margin ? ", " + labelOf(ctx, plan.margin) + " " + figure(marginWas) : "") });
    }
    return { height: y + INSET, key: key, reads: reads.filter(function (name) { return typeof name === "string"; }) };
  }

  // task.STEPS_LIMIT: the most levels a staircase's steps make.
  var STEPS_LIMIT = 1000;
  // Python's round(x, 10): the exact binary value rounded half to even at ten decimals (fixed),
  // read back as the nearest number.
  function round10(x) { return Number(fixed(x, 10)); }
  // **A staircase's levels by a step: a port of task.Steps.levels** (held to it by
  // tests/test_drawings_js.py): from `start`, the easiest, toward `end`, the hardest, `by` apart,
  // `end` the last whether or not a step lands on it, each rounded to 10 decimals, the nearest
  // whole number each where `whole` (a setting an array reads as a whole number), repeats
  // dropped. Null where Python raises: a step that is no positive finite number, a start or an
  // end that is no finite number, more than STEPS_LIMIT levels. (Steps' `exact` makes whole
  // levels ints in Python; they are already whole, so their values are the same.)
  function levels(start, end, by, whole) {
    if (!finiteNumber(by) || by <= 0 || !finiteNumber(start) || !finiteNumber(end)) { return null; }
    var span = Math.abs(end - start);
    var count = Math.floor(span / by + 1e-9);
    if (count + 1 > STEPS_LIMIT) { return null; }
    var sign = end >= start ? 1.0 : -1.0;
    var made = [];
    for (var k = 0; k <= count; k += 1) { made.push(round10(start + sign * k * by)); }
    if (!made.length || Math.abs(made[made.length - 1] - end) > 1e-9) { made.push(end); }
    else { made[made.length - 1] = end; }
    if (whole) { made = made.map(function (level) { return Math.floor(level + 0.5); }); }
    var found = [];
    made.forEach(function (level) { if (found.indexOf(level) === -1) { found.push(level); } });
    return found;
  }
  // The settings an array reads as a whole number (check._whole_numbers): each array's count and
  // its target's place, as the description's screen names them.
  function wholeSettings(desc) {
    var found = [];
    ((desc.screen && desc.screen.stimuli) || []).forEach(function (stim) {
      if (!stim.array) { return; }
      [stim.array.n, stim.array.target].forEach(function (ref) { if (typeof ref === "string") { found.push(ref); } });
    });
    return found;
  }
  // The staircase the opened setting belongs to: its step's, its floor's, its counts', else the
  // first.
  function staircaseOf(ctx, parts) {
    var stairs = ctx.desc.plan && ctx.desc.plan.staircases ? ctx.desc.plan.staircases : [];
    var want = ctx.focus || ctx.opened;
    return stairs.filter(function (one) {
      return parts.some(function (part) { return one[part] === want; });
    })[0] || stairs[0] || null;
  }
  // A staircase's levels in `made`: from its floor's value (or its literal), its step's, its
  // end, whole where an array reads its setting.
  function levelsIn(ctx, stair, made) {
    if (stair.levels) { return stair.levels.slice(); }
    return levels(numberIn(stair.floor, made), stair.end, numberIn(stair.step, made),
                  wholeSettings(ctx.desc).indexOf(stair.setting) !== -1);
  }
  // task._count_now: a count read as the nearest whole number, at least 1; null for none.
  function countOf(value) { return finiteNumber(value) ? Math.max(1, Math.floor(value + 0.5)) : null; }

  // Display choices: an example trial's cell (narrower where many trials must fit), the step
  // between levels in the walk, and how many levels the example climbs.
  var TRIAL_MOST = 16;
  var TRIAL_LEAST = 5;
  var LEVEL_STEP = 14;
  var WALK_LEVELS = 3;

  // **The staircase's rule, walked once as an example** (section 5.2, item 9; the spec's table,
  // "right in a row, wrong in a row"): trials as cells, right filled and wrong struck through,
  // and above them the level each leaves the staircase at, by taskd._Climb.step's rule -- one
  // level harder after `down` right in a row, one easier after `up` wrong in a row, a right
  // ending a run of wrongs and a wrong a run of rights, never past either end. The walk is `down`
  // right twice, `up` wrong, then `down` right again, labeled "an example". The runs the opened
  // count ends are teal.
  function drawRule(ctx) {
    var stair = staircaseOf(ctx, ["down", "up"]);
    if (!stair) { return { height: 0 }; }
    var words = ctx.words.plan || {};
    var want = ctx.focus || ctx.opened;
    var down = countOf(numberIn(stair.down, ctx.merged));
    var up = countOf(numberIn(stair.up, ctx.merged));
    if (down === null || up === null) { return { height: 0 }; }
    var answers = [];
    var run = function (right, n) { for (var i = 0; i < n; i += 1) { answers.push(right); } };
    run(true, down);
    run(true, down);
    run(false, up);
    run(true, down);
    // taskd._Climb.step, over WALK_LEVELS levels from the easiest.
    var level = 0;
    var rights = 0;
    var wrongs = 0;
    var walk = answers.map(function (right) {
      var stepped = null;
      if (right) {
        rights += 1; wrongs = 0;
        if (rights >= down) { level = Math.min(level + 1, WALK_LEVELS - 1); rights = 0; stepped = "harder"; }
      } else {
        rights = 0; wrongs += 1;
        if (wrongs >= up) { level = Math.max(level - 1, 0); wrongs = 0; stepped = "easier"; }
      }
      return { right: right, level: level, stepped: stepped };
    });
    var example = ctx.text(INSET, INSET, ctx.words.example, "strong");
    example.setAttribute("data-example", "1");
    var lineH = ctx.measure("Ag", "ink").h;
    var top = INSET + lineH + 8;
    var harder = ctx.measure(words.harder, "").w;
    var easier = ctx.measure(words.easier, "").w;
    var x0 = INSET + Math.max(harder, easier) + 8;
    var avail = ctx.width - INSET - x0;
    var cell = clamp(Math.floor(avail / walk.length), TRIAL_LEAST, TRIAL_MOST);
    var levelY = function (n) { return top + (WALK_LEVELS - 1 - n) * LEVEL_STEP + lineH / 2; };
    var hi = ctx.text(INSET, levelY(WALK_LEVELS - 1) - lineH / 2, words.harder, "");
    hi.setAttribute("data-axis", "harder");
    var lo = ctx.text(INSET, levelY(0) - lineH / 2, words.easier, "");
    lo.setAttribute("data-axis", "easier");
    for (var n = 0; n < WALK_LEVELS; n += 1) {
      ctx.shape("line", { x1: x0, y1: levelY(n), x2: x0 + walk.length * cell, y2: levelY(n) }, "st-level");
    }
    var points = [[x0, levelY(0)]];
    var before = 0;
    walk.forEach(function (one, at) {
      var x = x0 + (at + 1) * cell;
      points.push([x, levelY(before)]);
      if (one.level !== before) { points.push([x, levelY(one.level)]); }
      before = one.level;
    });
    ctx.shape("polyline", { points: points.map(function (p) { return p[0] + "," + p[1]; }).join(" ") }, "st-walk");
    var cellsY = levelY(0) + lineH / 2 + 8;
    var size = cell - 2;
    var runOpen = function (one) { return one.right ? want === stair.down : want === stair.up; };
    walk.forEach(function (one, at) {
      var x = x0 + at * cell + 1;
      var cls = (one.right ? "st-right" : "st-wrong") + (runOpen(one) ? " st-open" : "");
      var made = ctx.shape("rect", { x: x, y: cellsY, width: size, height: size, "data-trial": at + 1,
                                     "data-right": one.right ? "1" : "0", "data-level": one.level }, cls);
      if (one.stepped) { made.setAttribute("data-stepped", one.stepped); }
      if (!one.right) {
        ctx.shape("line", { x1: x + 1, y1: cellsY + size - 1, x2: x + size - 1, y2: cellsY + 1 }, "st-strike");
      }
      if (one.stepped) {
        var sx = x0 + (at + 1) * cell;
        ctx.shape("line", { x1: sx, y1: levelY(Math.max(one.level, 0)), x2: sx, y2: cellsY + size },
                  "st-step" + (runOpen(one) ? " st-open" : ""));
      }
    });
    var key = [
      { swatch: "st-right", words: words.right_cell },
      { swatch: "st-wrong", words: words.wrong_cell },
      { plain: true, wrap: true, keep: true, words: words.harder_after + " " + figure(down, ctx.rows[stair.down]) + " " + words.right_row },
      { plain: true, wrap: true, keep: true, words: words.easier_after + " " + figure(up, ctx.rows[stair.up]) + " " + words.wrong_row }
    ];
    var reads = [stair.down, stair.up].filter(function (name) { return typeof name === "string"; });
    if (reads.some(function (name) { return (ctx.drafted || []).indexOf(name) !== -1; })) {
      key.push({ plain: true, keep: true, words: ctx.words.timeline.in_force + ": " +
        figure(countOf(numberIn(stair.down, ctx.inForce))) + " " + words.right_row + ", " +
        figure(countOf(numberIn(stair.up, ctx.inForce))) + " " + words.wrong_row });
    }
    return { height: cellsY + size + INSET, key: key, reads: reads };
  }

  // Display choices: a level's sketch (a brightness pair's ground and discs; a ring's square,
  // radius and largest disc), the gap between levels, and the most levels drawn (the first and
  // the last halves, the count of those between said).
  var LEVEL_PAIR_W = 40;
  var LEVEL_PAIR_H = 22;
  var LEVEL_PAIR_DISC = 6;
  var LEVEL_RING_SIDE = 36;
  var LEVEL_RING_R = 12;
  var LEVEL_RING_DISC = 3;
  var LEVEL_GAP = 10;
  var MOST_LEVELS = 40;

  // **The staircase's levels, floor to hardest** (section 5.2, item 9; Steps): each level a
  // small sketch in order -- a brightness pair (the target and a distractor, the one the
  // staircase steps at the level, the other at its own share) for a staircase on either's share,
  // a tiny ring of that many discs for one on an array's
  // count, else the number alone -- with its value under it, the first marked as the floor and the
  // last as the hardest. The opened floor's level is framed teal; the opened step's values are
  // teal; dashed under a draft, the levels in force said in the key.
  function drawLevels(ctx) {
    var stair = staircaseOf(ctx, ["step", "floor"]);
    if (!stair) { return { height: 0 }; }
    var words = ctx.words.plan || {};
    var want = ctx.focus || ctx.opened;
    var made = levelsIn(ctx, stair, ctx.merged);
    var colors = colorsOf(ctx);
    var asPairs = Boolean(colors && (stair.setting === colors.fraction || stair.setting === colors.odd_fraction));
    var asRings = !asPairs && wholeSettings(ctx.desc).indexOf(stair.setting) !== -1;
    var reads = [stair.floor, stair.step].filter(function (name) { return typeof name === "string"; });
    if (asPairs) { reads = reads.concat(poolReads(colors)); }
    var typed = reads.some(function (name) { return (ctx.drafted || []).indexOf(name) !== -1; });
    var lineH = ctx.measure("Ag", "ink").h;
    var key = [];
    if (!made) {
      ctx.text(INSET, INSET, words.no_levels, "ink").setAttribute("data-no-levels", "1");
      return { height: INSET * 2 + lineH, reads: reads };
    }
    var shown = made.map(function (value, at) { return { value: value, at: at }; });
    if (shown.length > MOST_LEVELS) {
      var half = Math.floor(MOST_LEVELS / 2);
      shown = shown.slice(0, half).concat([{ more: made.length - 2 * half + 1 }], shown.slice(made.length - half + 1));
    }
    var ground = groundOf(ctx);
    var lit = colors ? litBy(ctx, colors) : null;
    var member = null;
    var lv = null;
    var hues = null;
    if (asPairs) {
      var now = numberIn(colors.pool, ctx.merged);
      var was = numberIn(colors.pool, ctx.inForce);
      member = colors.members.filter(function (one) { return holds(now, one[0]); })[0] ||
        colors.members.filter(function (one) { return holds(was, one[0]); })[0] || colors.members[0];
      lv = levelsOf(colors, ctx.merged);
      // Each in the hue that plays, as the pairings and the brightness pair draw it (playsInstead;
      // the whole-build review's M1); a drafted hue is this drawing's draft too, never a level's.
      var pooled = poolArray(ctx);
      var instead = playsInstead(ctx, pooled);
      hues = { odd: instead.odd !== null ? instead.odd : String(member[1]),
               among: instead.among !== null ? instead.among : String(member[2]) };
      if (pooled) {
        reads = reads.concat([pooled.looks, pooled.among].filter(function (name) { return typeof name === "string"; }));
      }
    }
    var sketchW = asPairs ? LEVEL_PAIR_W : asRings ? LEVEL_RING_SIDE : 0;
    var sketchH = asPairs ? LEVEL_PAIR_H : asRings ? LEVEL_RING_SIDE : 0;
    // A level's value as its setting's box shows it, a percent with its "%", a count bare (the
    // key names the setting).
    var settingRow = ctx.rows[stair.setting];
    var valueWords = function (value) {
      return settingRow && (settingRow.percent || settingRow.unit === "percent") ? figure(value, settingRow) + "%" :
        figure(value, settingRow || { step: 0.01 });
    };
    var label = function (item) {
      return item.more ? "+" + figure(item.more) + " " + words.more : valueWords(item.value);
    };
    var tileW = shown.reduce(function (most, item) {
      return Math.max(most, ctx.measure(label(item), "num ink").w);
    }, Math.max(sketchW, ctx.measure(words.floor, "").w, ctx.measure(words.hardest, "").w));
    var avail = ctx.width - 2 * INSET;
    var cols = Math.max(1, Math.floor((avail + LEVEL_GAP) / (tileW + LEVEL_GAP)));
    if (tileW > avail) { tileW = avail; }
    var y = INSET;
    var clipped = false;
    var stepOpen = want === stair.step;
    var floorOpen = want === stair.floor;
    for (var start = 0; start < shown.length; start += cols) {
      var row = shown.slice(start, start + cols);
      var ends = row.some(function (item) { return item.at === 0 || item.at === made.length - 1; });
      row.forEach(function (item, column) {
        var cx = INSET + column * (tileW + LEVEL_GAP) + tileW / 2;
        var group = ctx.shape("g", { "class": "lv-tile" });
        if (item.more) {
          group.setAttribute("data-more", item.more);
          var said = label(item);
          var size = ctx.measure(said, "");
          group.appendChild(ctx.text(cx - size.w / 2, y + Math.max(0, (sketchH - size.h) / 2), said, ""));
          return;
        }
        group.setAttribute("data-level", item.value);
        group.setAttribute("data-at", item.at);
        if (item.at === 0) { group.setAttribute("data-floor", "1"); }
        if (item.at === made.length - 1) { group.setAttribute("data-hardest", "1"); }
        var gx = cx - sketchW / 2;
        if (asPairs) {
          var rect = svgNode("rect", { x: gx, y: y, width: sketchW, height: sketchH, "class": "pr-ground" });
          if (ground) { rect.style.fill = ground; }
          group.appendChild(rect);
          // The target at its fraction and the distractors at theirs, the stepped one at the level.
          [["odd", hues.odd, stair.setting === colors.odd_fraction ? item.value : lv.odd],
           ["among", hues.among, stair.setting === colors.fraction ? item.value : lv.fraction]].forEach(function (one, side) {
            var swatch = one[2] === null ? null : swatchAt(colors, one[1], lv, Math.max(0, one[2]));
            clipped = clipped || Boolean(swatch && swatch.clipped);
            poolDisc(group, { cx: cx + (side === 0 ? -1 : 1) * sketchW / 4, cy: y + sketchH / 2,
                              r: LEVEL_PAIR_DISC, "data-role": one[0] }, swatch, ground, false, false);
          });
        } else if (asRings) {
          group.appendChild(svgNode("rect", { x: gx, y: y, width: sketchW, height: sketchH, "class": "lv-ground" }));
          var n = clamp(Math.floor(item.value), 1, MOST_OBJECTS);
          var r = n > 1 ? Math.min(LEVEL_RING_DISC, LEVEL_RING_R * Math.sin(Math.PI / n) * 0.8) : LEVEL_RING_DISC;
          r = Math.max(r, 1.2);
          for (var i = 0; i < n; i += 1) {
            var angle = 2 * Math.PI * i / n;
            group.appendChild(svgNode("circle", { cx: cx + LEVEL_RING_R * Math.cos(angle),
                                                  cy: y + sketchH / 2 - LEVEL_RING_R * Math.sin(angle), r: r,
                                                  "class": "lv-disc" }));
          }
        }
        if (floorOpen && item.at === 0 && sketchW > 0) {
          group.appendChild(svgNode("rect", { x: gx - 2.5, y: y - 2.5, width: sketchW + 5, height: sketchH + 5,
                                              "class": "lv-frame " + (typed ? "draft" : "lv-open") }));
        }
        var text = label(item);
        var cls = stepOpen || (floorOpen && item.at === 0) ? "num strong lv-open" : "num ink";
        var size2 = ctx.measure(text, cls);
        var ty = y + sketchH + (sketchH ? CAP_GAP : 0);
        var made2 = ctx.text(cx - size2.w / 2, ty, text, cls);
        made2.setAttribute("data-value", item.value);
        group.appendChild(made2);
        var end = item.at === 0 ? words.floor : item.at === made.length - 1 ? words.hardest : null;
        if (end) {
          var size3 = ctx.measure(end, "");
          var tag = ctx.text(cx - size3.w / 2, ty + lineH + 1, end, "");
          tag.setAttribute("data-end", item.at === 0 ? "floor" : "hardest");
          group.appendChild(tag);
        }
      });
      y += sketchH + (sketchH ? CAP_GAP : 0) + lineH + (ends ? lineH + 1 : 0) + LEVEL_GAP;
    }
    y -= LEVEL_GAP;
    key.push({ plain: true, words: labelOf(ctx, stair.setting) + ": " + words.easiest_first.replace("{n}", figure(made.length)) });
    if (asPairs) {
      if (clipped || setClips(colors, lv)) { key.push(clipWords(ctx, colors, lv)); }
      key.push({ plain: true, words: ctx.words.pairings.sketch });
      key.push({ plain: true, wrap: true, keep: true, words: ctx.words.approximate });
    } else if (asRings) {
      key.push({ plain: true, words: ctx.words.pairings.sketch });
    }
    if (typed) {
      var before = levelsIn(ctx, stair, ctx.inForce);
      if (before && before.length) {
        key.push({ swatch: "force", wrap: true, keep: true, words: ctx.words.timeline.in_force + ": " +
          words.easiest_first.replace("{n}", figure(before.length)) + ", " +
          valueWords(before[0]) + "\u2013" + valueWords(before[before.length - 1]) });
      }
    }
    return { height: y + INSET, key: key, reads: reads };
  }

  // --- The estimate: the layout checks, from the description alone (section 5.5) ------------
  //
  // The PI's Q1, "Layout only": a copy in the page of check.laid_out's layout checks and nothing
  // else -- off screen, crowding, gaze windows reaching or overlapping, touching, shares past 100
  // -- read from the description's `estimate` relations (drawings.relations) and a value for
  // every setting, each relation computed as its check computes it, a span (a draw's ends) read
  // at its worst as the check reads a range. Held to check.laid_out, code and subject, by
  // tests/test_drawings_js.py in both engines. Marked "estimate" wherever it is said; it never
  // says "nothing to warn of", only what it checked.

  // geometry.ring_spacing_deg: n objects on a true circle of `radius` degrees, neighbors apart.
  function ringSpacingDeg(radius, n) {
    return 2.0 * Math.asin(Math.sin(radius * RAD) * Math.sin(Math.PI / n)) * DEG;
  }
  // geometry.circle_extent_deg: how far a true circle of `radius` about (x, y) reaches per axis.
  function circleExtentDeg(x, y, radius) {
    var ax = x * RAD;
    var ay = y * RAD;
    var cx = Math.sin(ax) * Math.cos(ay);
    var cy = Math.cos(ax) * Math.sin(ay);
    var cz = Math.cos(ax) * Math.cos(ay);
    var norm2 = cx * cx + cy * cy + cz * cz;
    var reach = Math.abs(Math.sin(radius * RAD));
    var side = function (share) {
      var ratio = reach / Math.sqrt(1.0 - share * share / norm2);
      return ratio >= 1.0 ? 90.0 : Math.asin(ratio) * DEG;
    };
    return [side(cy), side(cx)];
  }
  // geometry.separation_deg: the true angle between two per-axis positions.
  function separationDeg(x1, y1, x2, y2) {
    var ax = x1 * RAD, ay = y1 * RAD, bx = x2 * RAD, by = y2 * RAD;
    var ux = Math.sin(ax) * Math.cos(ay), uy = Math.cos(ax) * Math.sin(ay), uz = Math.cos(ax) * Math.cos(ay);
    var vx = Math.sin(bx) * Math.cos(by), vy = Math.cos(bx) * Math.sin(by), vz = Math.cos(bx) * Math.cos(by);
    var across = Math.hypot(uy * vz - uz * vy, uz * vx - ux * vz, ux * vy - uy * vx);
    return Math.atan2(across, ux * vx + uy * vy + uz * vz) * DEG;
  }
  // geometry.polar_deg: `eccentricity` from straight ahead, `direction` counter-clockwise.
  function polarDeg(eccentricity, direction) {
    var e = eccentricity * RAD, t = direction * RAD;
    var vx = Math.sin(e) * Math.cos(t), vy = Math.sin(e) * Math.sin(t), vz = Math.cos(e);
    if (vz > 0.0) { return [Math.atan2(vx, vz) * DEG, Math.atan2(vy, vz) * DEG]; }
    if (Math.abs(vx) >= Math.abs(vy)) {
      return [Math.atan2(vx, vz) * DEG, vz ? Math.atan(vy / vz) * DEG : 0.0];
    }
    return [vz ? Math.atan(vx / vz) * DEG : 0.0, Math.atan2(vy, vz) * DEG];
  }
  // A name as Python's repr writes it in a finding's subject ('search', or "it's").
  function quoted(name) {
    var text = String(name);
    if (text.indexOf("'") !== -1 && text.indexOf('"') === -1) { return '"' + text + '"'; }
    return "'" + text.replace(/\\/g, "\\\\").replace(/'/g, "\\'") + "'";
  }
  // **A reference's span at `values`** [least, most]: a literal as itself; a setting's finite
  // number; a draw's two ends (a pair); null where it holds neither, which no check is read at
  // (check.at_values leaves such a setting at its declared range, which the page does not hold).
  function spanOf(ref, values) {
    var value = typeof ref === "string" ? (own(values, ref) ? values[ref] : undefined) : ref;
    if (finiteNumber(value)) { return [value, value]; }
    if (value && value.length === 2 && finiteNumber(value[0]) && finiteNumber(value[1])) {
      return [Math.min(value[0], value[1]), Math.max(value[0], value[1])];
    }
    return null;
  }
  // Every choice of one end of each span (the corners a range can reach), or null.
  function corners(spans) {
    if (spans.some(function (one) { return one === null; })) { return null; }
    var made = [[]];
    spans.forEach(function (span) {
      var ends2 = span[0] === span[1] ? [span[0]] : span;
      var next = [];
      made.forEach(function (picked) {
        ends2.forEach(function (end) { next.push(picked.concat([end])); });
      });
      made = next;
    });
    return made;
  }
  // The greatest of several sizes' greatest (check._widest), or null where any holds none.
  function widestOf(refs, values) {
    if (!refs || !refs.length) { return null; }
    var most = null;
    for (var at = 0; at < refs.length; at += 1) {
      var span = spanOf(refs[at], values);
      if (span === null) { return null; }
      most = most === null ? span[1] : Math.max(most, span[1]);
    }
    return most;
  }
  // The greatest radius of an array's object windows (check._window_reach's most): a radius's
  // most, or a scale's most times half the widest object.
  function objectReach(windows, values) {
    if (!windows) { return null; }
    if (own(windows, "radius")) {
      var radius = spanOf(windows.radius, values);
      return radius === null ? null : radius[1];
    }
    var scale = spanOf(windows.scale, values);
    var widest = widestOf(windows.sizes, values);
    return scale === null || widest === null ? null : scale[1] * widest / 2.0;
  }
  // A position the description gives ([x, y], {eccentricity, direction}, or a setting holding a
  // point) as the spans of its parts, with how to turn one choice of them into per-axis degrees.
  function placeOf(at, values) {
    if (typeof at === "string") {
      var point = own(values, at) ? values[at] : null;
      return point && point.length === 2 ? placeOf([point[0], point[1]], values) : null;
    }
    if (at && !Array.isArray(at) && typeof at === "object") {
      return { spans: [spanOf(at.eccentricity, values), spanOf(at.direction, values)],
               at: function (e, t) { return polarDeg(e, t); } };
    }
    if (at && at.length === 2) {
      return { spans: [spanOf(at[0], values), spanOf(at[1], values)],
               at: function (x, y) { return [x, y]; } };
    }
    return null;
  }
  // Whether per-axis (x, y) is inside a viewport's field (Geometry.can_show): within its half
  // field on each axis and in no housing (D tan per axis, edges inclusive).
  function inField(vp, x, y) {
    var field = vp.field;
    if (Math.abs(x) > field.half_deg[0] || Math.abs(y) > field.half_deg[1]) { return false; }
    var at = cmOf(vp, x, y);
    return !(field.housings_cm || []).some(function (box) {
      return box[0] <= at[0] && at[0] <= box[2] && box[1] <= at[1] && at[1] <= box[3];
    });
  }
  // **Each relation as its check reads it**: true where it would warn, false where not, null
  // where a value it reads is not held (it is then said neither way).
  var RELATIONS = {
    // check._offscreen_stimuli: each eye's image of the stimulus, an array's ring as the nine
    // points of its box, outside the field or on a housing.
    field: function (rel, values, desc) {
      var vp = (desc.screen.viewports || []).filter(function (one) { return one.eye === rel.eye; })[0];
      var shift = rel.shift_deg;
      if (!vp || !finiteNumber(shift)) { return null; }
      var off = false;
      for (var s = 0; s < rel.signs.length; s += 1) {
        var sign = rel.signs[s];
        var place = placeOf(rel.at !== null && rel.at !== undefined ? rel.at :
          (sign < 0 ? rel.at_left : rel.at_right), values);
        if (!place) { return null; }
        var rest = [spanOf(rel.disparity, values)];
        if (rel.radius !== null && rel.radius !== undefined) { rest.push(spanOf(rel.radius, values)); }
        var picks = corners(place.spans.concat(rest));
        if (picks === null) { return null; }
        for (var p = 0; p < picks.length; p += 1) {
          var pick = picks[p];
          var center = place.at(pick[0], pick[1]);
          var points = [center];
          if (pick.length > 3) {
            var extent = circleExtentDeg(center[0], center[1], pick[3]);
            points = [];
            [1, -1, 0].forEach(function (sx) {
              [1, -1, 0].forEach(function (sy) {
                points.push([center[0] + sx * extent[0], center[1] + sy * extent[1]]);
              });
            });
          }
          var moved = sign * (pick[2] / 2 - shift);
          if (points.some(function (one) { return !inField(vp, one[0] + moved, one[1]); })) { off = true; }
        }
      }
      return off;
    },
    // check._crowded (crowded-array) and check._objects_touch (objects-touch): the most objects
    // on the smallest ring, against twice the widest window, or the largest mean of neighbors.
    ring_spacing: function (rel, values) {
      var count = spanOf(rel.n, values);
      var ring = spanOf(rel.radius, values);
      if (count === null || ring === null) { return null; }
      var most = Math.trunc(count[1]);
      var neighbors = rel.among_drawn && (rel.target_drawn || most >= 3);
      if (rel.code === "crowded-array") {
        var widest = objectReach(rel.windows, values);
        if (widest === null) { return null; }
        if (most < 2 || !neighbors) { return false; }
        return ringSpacingDeg(ring[0], most) < 2.0 * widest;
      }
      var least = ring[0] <= 0.0 && 0.0 <= ring[1] ? 0.0 : Math.min(Math.abs(ring[0]), Math.abs(ring[1]));
      if (!(most >= 2) || !neighbors) { return false; }
      var among = widestOf(rel.among_sizes, values);
      var mean;
      if (rel.target_drawn) {
        var target = widestOf(rel.target_sizes, values);
        if (target === null || among === null) { return null; }
        mean = (target + among) / 2.0;
        if (most >= 3) { mean = Math.max(mean, among); }
      } else {
        if (among === null) { return null; }
        mean = among;
      }
      return ringSpacingDeg(least, most) < mean;
    },
    // check.answer_reaches: the window whose exit starts the answer, at its widest, against the
    // nearest the ring comes to its center, plus the objects' windows at their widest.
    window_reach: function (rel, values) {
      var ring = spanOf(rel.ring, values);
      var window = spanOf(rel.window_radius, values);
      var reach = objectReach(rel.windows, values);
      if (ring === null || window === null || reach === null || !finiteNumber(rel.apart_deg)) { return null; }
      var apart = rel.apart_deg;
      var nearest = ring[0] <= apart && apart <= ring[1] ? 0.0 :
        Math.min(Math.abs(ring[0] - apart), Math.abs(ring[1] - apart));
      return nearest < window[1] + reach;
    },
    // check._overlapping_windows: two hand-written windows one state scores, nearer than their
    // radii's sum.
    windows_meet: function (rel, values) {
      var first = placeOf(rel.first.at, values);
      var second = placeOf(rel.second.at, values);
      var a = spanOf(rel.first.radius, values);
      var b = spanOf(rel.second.radius, values);
      if (!first || !second || a === null || b === null) { return null; }
      var one = corners(first.spans);
      var other = corners(second.spans);
      if (one === null || other === null) { return null; }
      var gap = Infinity;
      one.forEach(function (p) {
        other.forEach(function (q) {
          var u = first.at(p[0], p[1]);
          var v = second.at(q[0], q[1]);
          gap = Math.min(gap, separationDeg(u[0], u[1], v[0], v[1]));
        });
      });
      return gap < a[1] + b[1];
    },
    // check._over_100: the special kinds' shares (check.special_share: a finite number above 0,
    // anything else none) adding past 100.
    sum_over: function (rel, values) {
      var total = 0;
      for (var at = 0; at < rel.shares.length; at += 1) {
        if (!own(values, rel.shares[at])) { return null; }
        var share = values[rel.shares[at]];
        total += finiteNumber(share) ? Math.max(share, 0.0) : 0.0;
      }
      return total > rel.over;
    }
  };
  // **What a finding of `rel` is about, as check.laid_out says it** (`Finding.subjects`): an
  // array, a window or a state's two windows, each in each structure it holds in where the task
  // has several (check.in_structures); a stimulus off screen about nothing (""); the shares past
  // 100 about each share's setting, never by structure.
  function subjectsOf(rel, several) {
    var own2;
    if (rel.kind === "sum_over") {
      return rel.shares.map(function (name) { return "setting " + quoted(name); });
    }
    if (rel.kind === "field") { return [""]; }
    if (rel.kind === "ring_spacing") { own2 = "array " + quoted(rel.subject); }
    else if (rel.kind === "window_reach") { own2 = "window " + quoted(rel.window); }
    else { own2 = "state " + quoted(rel.state) + ": " + quoted(rel.first.name) + " and " + quoted(rel.second.name); }
    return several ? rel.structures.map(function (name) { return name + ": " + own2; }) : [own2];
  }
  // **The estimate in full** at `values` ({name: value}, a draw as its two ends): what it found,
  // each {code, subject, about} (`about` the relation's plain subject, for the words), and the
  // relations it could not read (by index).
  function judged(desc, values) {
    var found = [];
    var unread = [];
    var relations = desc && desc.estimate ? desc.estimate.relations || [] : [];
    var several = desc && desc.timelines ? Object.keys(desc.timelines).length > 1 : false;
    var seen = {};
    relations.forEach(function (rel, at) {
      var rule = RELATIONS[rel.kind];
      var said = rule ? rule(rel, values || {}, desc) : null;
      if (said === null) { unread.push(at); return; }
      if (!said) { return; }
      subjectsOf(rel, several).forEach(function (subject) {
        var key = JSON.stringify([rel.code, subject]);
        if (seen[key]) { return; }
        seen[key] = true;
        found.push({ code: rel.code, subject: subject, about: rel.kind === "sum_over" ? null : rel.subject });
      });
    });
    return { found: found, unread: unread };
  }
  // **The estimate** (`[{code, subject}]`), each finding by its code and subject as
  // check.laid_out gives them, at `values`: a value for every setting ({name: value}, a draw as
  // its [least, most]); a setting with no value is read by no relation.
  function estimate(desc, values) {
    return judged(desc, values).found.map(function (one) { return { code: one.code, subject: one.subject }; });
  }
  // The page's merged or in-force values ({values, shapes, drawn}) as the estimate reads them:
  // a setting drawn each trial at its draw's ends; a size scaled by eccentricity at no value (the
  // estimate does not place each object to size it, so it judges nothing a scaled size reads).
  function valuesOf(made) {
    var values = {};
    if (!made || !made.values) { return values; }
    Object.keys(made.values).forEach(function (name) {
      var shape = made.shapes ? made.shapes[name] : null;
      if (shape && shape.shape === "scaled") { return; }
      var pair = made.drawn && made.drawn[name] ? ends(shape) : null;
      values[name] = pair || made.values[name];
    });
    return values;
  }
  // The estimate's mark (`span.w-est`, its words `words.estimate` whole): where they start with its
  // shortest form (`estimate_short`), the rest in `span.w-more`, which Explanations off hides (the
  // drawings' try-out revision's Task 5), so a line is led by "estimate" alone.
  function estimateMark(words) {
    var whole = String(words.estimate || "");
    var short = String(words.estimate_short || "");
    if (!short || short === whole || whole.indexOf(short) !== 0) { return htmlNode("span", "w-est", whole); }
    var mark = htmlNode("span", "w-est", short);
    mark.appendChild(htmlNode("span", "w-more", whole.slice(short.length)));
    return mark;
  }
  // One line of the words: the estimate's mark, then what follows.
  function wordsLine(kind, words, said, items) {
    var line = htmlNode("p", "w-line");
    line.setAttribute("data-source", "estimate");
    line.setAttribute("data-kind", kind);
    line.appendChild(estimateMark(words));
    line.appendChild(document.createTextNode(" \u00b7 " + said + (items ? ": " : "")));
    (items || []).forEach(function (item, at) {
      if (at) { line.appendChild(document.createTextNode(", ")); }
      var codes = words.codes || {};
      var made = htmlNode("span", "w-item", (codes[item.code] || item.code) +
        (item.about ? " (" + item.about + ")" : ""));
      made.setAttribute("data-code", item.code);
      made.setAttribute("data-subjects", JSON.stringify(item.subjects));
      line.appendChild(made);
    });
    return line;
  }
  // The line where the estimate found none of its findings: its words in `span.w-none`, and with
  // Explanations off -- the "checked" line they refer to hidden -- the page's CSS shows the words
  // that stand alone, `data-short` (`none_short`), in their place (the drawings' try-out
  // revision's Task 8). Its `textContent` stays the whole words.
  function noneLine(words) {
    var line = htmlNode("p", "w-line");
    line.setAttribute("data-source", "estimate");
    line.setAttribute("data-kind", "none");
    if (words.none_short) { line.setAttribute("data-short", words.none_short); }
    line.appendChild(estimateMark(words));
    line.appendChild(document.createTextNode(" \u00b7 "));
    line.appendChild(htmlNode("span", "w-none", words.none_found));
    return line;
  }
  // Findings grouped for the words: one item per code and plain subject, holding every subject
  // check.laid_out gives it (one per structure).
  function grouped(findings) {
    var items = [];
    findings.forEach(function (one) {
      var item = items.filter(function (seen) { return seen.code === one.code && seen.about === one.about; })[0];
      if (!item) {
        item = { code: one.code, about: one.about, subjects: [] };
        items.push(item);
      }
      if (item.subjects.indexOf(one.subject) === -1) { item.subjects.push(one.subject); }
    });
    items.forEach(function (item) { item.subjects.sort(); });
    return items;
  }
  // **The rig's lines** (Task 13; the design's section 5.5, "Answer"): one `p.w-line.w-rig` per
  // line of the answer (`web.judged_words`), its gist shown and its whole on a click where they
  // differ (`span.w-gist`, `role=button`, `data-at` "seq:index", which the page keeps open across
  // redraws in `rig.opened`); quiet and marked "(before your last edit)" where `stale`.
  function rigLines(area, answer, rig, stale) {
    var words = rig.words || {};
    (answer.lines || []).forEach(function (one, index) {
      var line = htmlNode("p", "w-line w-rig" + (one.kind === "refused" ? " w-refused" : "") +
        (stale ? " w-stale" : ""));
      line.setAttribute("data-source", "rig");
      line.setAttribute("data-kind", one.kind);
      if (stale) { line.setAttribute("data-stale", "1"); }
      var at = answer.seq + ":" + index;
      if (one.gist === one.whole) {
        line.appendChild(document.createTextNode(one.gist));
      } else {
        var open = Boolean(rig.opened && rig.opened[at]);
        var gist = htmlNode("span", "w-gist", open ? one.whole : one.gist);
        gist.setAttribute("role", "button");
        gist.setAttribute("tabindex", "0");
        gist.setAttribute("data-at", at);
        gist.setAttribute("aria-expanded", open ? "true" : "false");
        line.appendChild(gist);
      }
      if (stale) { line.appendChild(document.createTextNode(words.stale)); }
      area.appendChild(line);
    });
  }
  // **The words atop the pane** (`div.words`, its first child; the design's section 5.5): the
  // estimate at the merged values (in force, then waiting, then every sendable draft) compared
  // with the estimate at the values in force, by Task 1's rule -- a finding counts as cleared only
  // where no finding of the draft has its code and subject: "would warn: ..." of each new one,
  // "would clear: ..." of each cleared, "already warned of: ..." of each found at both, or "none
  // of these found"; each line marked "estimate, from the layout alone"; and, always last, what it
  // checked and what it does not judge. A relation the draft or the values in force cannot read
  // is said neither way. Nothing where the description has no estimate.
  // **Then the rig's words** (Task 13; `request.rig`, the page's: `{answer, stale, checking,
  // words, opened}`, or null with no draft to ask of): the rig's answer to the newest draft,
  // checked, replaces every line of the estimate, its "checked" and "it does not judge" lines
  // too, which describe the estimate alone; otherwise the estimate stands, and under it the
  // rig's "paused-only" or "no-run", "checking..." while the newest draft waits, and an older
  // draft's answer, quiet, "(before your last edit)".
  function wordsArea(pane, request) {
    var desc = request ? request.desc : null;
    var old = pane.querySelector(":scope > .words");
    if (old) { old.parentNode.removeChild(old); }
    if (!desc || desc.version !== VERSION || !desc.estimate) { return null; }
    var rig = request.rig || null;
    var answer = rig && rig.answer ? rig.answer : null;
    if (answer && !rig.stale && answer.state === "judged") {
      var said = htmlNode("div", "words");
      said.setAttribute("data-from", "rig");
      rigLines(said, answer, rig, false);
      pane.insertBefore(said, pane.firstChild);
      return said;
    }
    var words = request.words || {};
    var draft = judged(desc, valuesOf(request.merged));
    var force = judged(desc, valuesOf(request.inForce));
    var blind = draft.unread.concat(force.unread);
    var relations = desc.estimate.relations || [];
    var readable = function (one) {
      return !blind.some(function (at) { return relations[at] && relations[at].code === one.code; });
    };
    var keyOf = function (one) { return one.code + "\u0000" + one.subject; };
    var inForce = {};
    force.found.forEach(function (one) { inForce[keyOf(one)] = true; });
    var drafted = {};
    draft.found.forEach(function (one) { drafted[keyOf(one)] = true; });
    var warn = draft.found.filter(function (one) { return !inForce[keyOf(one)] && readable(one); });
    var clear = force.found.filter(function (one) { return !drafted[keyOf(one)] && readable(one); });
    var already = draft.found.filter(function (one) { return inForce[keyOf(one)]; });
    var area = htmlNode("div", "words");
    area.setAttribute("data-from", "estimate");
    if (warn.length) { area.appendChild(wordsLine("warn", words, words.would_warn, grouped(warn))); }
    if (clear.length) { area.appendChild(wordsLine("clear", words, words.would_clear, grouped(clear))); }
    if (already.length) { area.appendChild(wordsLine("already", words, words.already, grouped(already))); }
    if (!draft.found.length && !clear.length) { area.appendChild(noneLine(words)); }
    var checked = htmlNode("p", "w-checked", words.checked);
    checked.setAttribute("data-kind", "checked");
    checked.setAttribute("data-source", "estimate");
    var limits = htmlNode("p", "w-limits", words.limits);
    limits.setAttribute("data-kind", "limits");
    limits.setAttribute("data-source", "estimate");
    area.appendChild(checked);
    area.appendChild(limits);
    if (answer && !rig.stale) { rigLines(area, answer, rig, false); }
    if (rig && rig.checking) {
      var checking = htmlNode("p", "w-line w-rig w-checking", (rig.words || {}).checking);
      checking.setAttribute("data-source", "rig");
      checking.setAttribute("data-kind", "checking");
      area.appendChild(checking);
    }
    if (answer && rig.stale) { rigLines(area, answer, rig, true); }
    pane.insertBefore(area, pane.firstChild);
    return area;
  }

  register("timeline", function (ctx) { return drawTimeline(ctx, false, "errors"); });
  register("timeline-catch", function (ctx) { return drawTimeline(ctx, true, "errors"); });
  register("allowance", function (ctx) { return drawTimeline(ctx, false, "allowance"); });
  register("distribution", drawDistribution);
  register("screen", drawScreen);
  register("fixation", drawFixation);
  register("pairings", drawPairings);
  register("brightness", drawBrightness);
  register("shares", drawShares);
  register("answers", drawAnswers);
  register("staircase-rule", drawRule);
  register("staircase-levels", drawLevels);

  return {
    VERSION: VERSION, SPARE: SPARE, CLEAR: CLEAR, LANES: LANES, LEAD_GAP: LEAD_GAP,
    layoutsOf: layoutsOf, placesOf: placesOf, MOST_LAYOUTS: MOST_LAYOUTS,
    PROFILE_BINS: PROFILE_BINS, UNCUT: UNCUT, NONAGING_DECAY: NONAGING_DECAY, FAR: FAR,
    register: register, registered: registered, draw: draw, place: place, figure: figure,
    profile: profile, ends: ends, CIRCLE_POINTS: CIRCLE_POINTS, cmOf: cmOf, degreesOf: degreesOf,
    onCircleDeg: onCircleDeg, circle: circle, srgbHex: srgbHex, needed: needed, levels: levels,
    STEPS_LIMIT: STEPS_LIMIT, estimate: estimate, wordsArea: wordsArea, valuesOf: valuesOf
  };
})();
