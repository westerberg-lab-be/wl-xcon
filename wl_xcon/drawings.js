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
  function keyLine(items) {
    var line = htmlNode("span", "key");
    items.forEach(function (item) {
      var one = htmlNode("span", "ki");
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
        key.push({ swatch: item.role === "zero" || item.role === "marks" ? "tick" : "",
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
      key.push({ swatch: "force", words: words.in_force + " " + spanWords(ctx, was, step.setting, step.kind === "up_to") });
    });
    // Each limit: a tick past its hold, through the bar's height and above it.
    limits.forEach(function (limit) {
      var at = placeAt(limit.at);
      ctx.shape("line", { x1: at, y1: barTop - TICK, x2: at, y2: barBottom, "data-limit": limit.ref,
                          "data-far": limit.at > axis ? "true" : "false" }, "limit" + (limit.open ? " open" : ""));
      if (!limit.open) { key.push({ swatch: "limit", words: labelOf(ctx, limit.ref) + " " + said(ctx, limit.value, limit.ref) }); }
      if (limit.open && drafted && limit.was !== null) {
        var was = placeAt(limit.step.start + Math.max(0, limit.was));
        ctx.shape("line", { x1: was, y1: barTop - TICK, x2: was, y2: barBottom, "data-force": limit.ref }, "force");
        key.push({ swatch: "force", words: words.in_force + " " + said(ctx, limit.was, limit.ref) });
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
        key.push({ swatch: "force", words: ctx.words.timeline.in_force + " " + said(ctx, was, ref) });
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
        if (was !== null) { key.push({ swatch: "force", words: ctx.words.timeline.in_force + " " + said(ctx, was, ref) }); }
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
      if (inForce !== null) { key.push({ swatch: "force", words: words.in_force + " " + inForce }); }
    }
    return { height: endsY + firstSize.h + 2, caption: ctx.words.said, key: key, reads: [name] };
  }

  register("timeline", function (ctx) { return drawTimeline(ctx, false, "errors"); });
  register("timeline-catch", function (ctx) { return drawTimeline(ctx, true, "errors"); });
  register("allowance", function (ctx) { return drawTimeline(ctx, false, "allowance"); });
  register("distribution", drawDistribution);

  return {
    VERSION: VERSION, SPARE: SPARE, CLEAR: CLEAR, LANES: LANES, LEAD_GAP: LEAD_GAP,
    PROFILE_BINS: PROFILE_BINS, UNCUT: UNCUT, NONAGING_DECAY: NONAGING_DECAY, FAR: FAR,
    register: register, registered: registered, draw: draw, place: place, figure: figure,
    profile: profile, ends: ends
  };
})();
