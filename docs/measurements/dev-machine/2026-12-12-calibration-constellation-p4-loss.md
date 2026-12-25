# Calibration constellation in direct view, with P4 lost — which dots to add inside 10°

> **This is a simulation, not a rig measurement, and must never be cited as one.**
> There is no eye tracker, no animal and no camera. The forward model from gaze angle
> to raw Purkinje vector is an *assumption* — stated in the script, swept across four
> optics settings, and replaced by bench data at V3. **So is the model of P4 loss**: the
> limit is swept because our animals' is unmeasured (XC-081). **No degree value below is a
> claim about our hardware.** What the numbers do support is a *ranking* between
> constellations, and every ranking here is reported across the sweeps so it is
> visible whether it survives the assumptions changing.
>
> The conditioning columns are different in kind: they are `wl-preproc`'s own
> `_conditioning`, imported from their source rather than reimplemented, so those
> columns are exactly what will gate a real session.

**Date:** 2026-12-12. **Script:** `tools/calibration_design.py --setup direct-p4-loss`, seeded,
deterministic. **Setup:** direct view, as in
[2026-09-28's record](2026-09-28-calibration-constellation-direct.md): its ±15° region, its
tested disc out to 16° and its thirteen dots. **Against:** `wl-preproc` at `b7c0238`.

**The question.** P4 is likely hidden by the iris beyond about 10° of gaze in macaques
[@ressmeyer2026openirisdpi, §2.2]. That leaves five of the thirteen dots, and the second-order
map needs six. On 2026-12-12 the PI decided to keep the thirteen, to add four or more dots
inside 10°, and to take five good holds of 0.6 s at each, in random order. This asks how many
to add, and where. **The PI approved the layout below, all 19 dots, the same day**, as part of
[the eye-calibration block's design](../../superpowers/specs/2026-12-12-eye-calibration-block-design.md)
(§2); `calibration.constellation` is unchanged until that is built.

**The method is 2026-09-28's, with P4 loss added**: the same forward model, optics sweep and
scatter of gaze about a dot (0.35° per axis). What is new, each part an assumption:

- **A hold is read only when gaze is inside that hold's P4 limit.** The limit has a mean, swept
  over 8, 9, 10, 11 and 12° and no loss, and varies by 1° (SD) from hold to hold. It is the same
  in every direction.
- **A dot is usable when at least three of its five holds were read**, and its reading is their
  mean. A lost hold is known to be lost; it never enters as a wrong number.
- **The map is the one a session would get**: the second order where the usable dots pass
  `wl-preproc`'s count and conditioning, else the affine.
- **Error is scored separately inside 10° and from 10° to 16°.** The second is extrapolation
  when P4 is lost. It describes the map out there, not gaze the DPI would report, since a lost
  P4 gives no signal to map.

## What it settled

**Add six dots: four on the axes at 7°, and two at (2.71°, 2.71°) and (−2.71°, −2.71°).**
Nineteen dots, 95 rewarded holds. Coordinates in section 10. Six is the smallest of the numbers
compared (four, six, eight) that keeps the second-order map when the animal skips five dots.

1. **Today's thirteen usually do not reach the second order.** With P4 lost past 10° they leave
   5.3 usable dots on average, and the second-order gate passes in 25% of calibrations; past 9°
   or 8°, never. The affine gate passes in all of them at 10° (section 2).
2. **Four added dots pass, but with little to spare.** Both four-dot layouts pass every
   time at 10° if the animal works every dot. With axis dots at 8°, skipping one dot at random
   loses the second order in 5% of sessions and skipping five loses it in 40% (section 5): the
   four and today's intermediates lie nearly on one circle, so the fit rests on the center dot.
   Four at 5.42° survive better (75% after five skips), and are less accurate (0.41°
   against 0.31°).
3. **Six added dots hold**: 97% after five skips at a 10° limit and 95% at 9°. The thirteen were
   chosen at that level, 95%, without P4 loss (2026-09-28's section 5). The pair near the center
   is what buys it. A hexagon at 8° also adds six, and holds only 68%.
4. **Eight buy nothing that matters.** The same layout with four dots at 2.71° instead of two
   passes 100% after five skips, for ten more holds. Its P95 inside 10° is 0.317° against 0.326°,
   and six dots given six holds each do better than that, 0.303° (section 7). A ring of eight at
   8° has the lowest P95 inside 10° (0.270°) and falls to 77% after five skips.
5. **7° for the axis dots is a hedge on the limit.** Axis dots at 8° are better by 0.02° to
   0.04° of P95 when the limit is 9° or 10°. If it is 8°, they pass the second order in 75% of
   calibrations, where dots at 7° pass in all (section 6).

**The added dots buy the second-order map and tolerance of skipped dots. In this model they buy
little accuracy inside 10°.** The PI approved the layout on 2026-12-12; this limit on what it buys
stands.

- P95 inside 10° is 0.354° with today's thirteen and 0.326° with the six added. At a limit of 9°
  today's thirteen, on their affine map, are slightly better: 0.328° against 0.347°.
- Today's thirteen at eight holds a dot, 104 holds in all, reach 0.268° (section 7). Under the
  0.35° scatter, the number of holds matters more than the number of dots.
- **An affine map from the same nineteen dots is more accurate inside 10° than the second-order
  one**: 0.242° against 0.326° on average (section 9). Under strong obliquity the two are within
  0.01°. The second order gains only once gaze scatters less about the dot: at 0.20° the two are
  close, and at 0.10° it is 0.096° against 0.151°, on average. `calibration.fit_eye` takes the second order
  whenever the gate passes, which this does not support at 0.35°. The scatter is this script's
  assumption, unmeasured on our animals.

**Does the ranking survive?**

- **The four optics assumptions: yes, among the designs with dots added.** Section 3 orders
  them the same way in each column, to within a few thousandths of a degree. Today's thirteen move, from level
  with the six added under near-axial and radial-dominated optics to 0.08° worse under strong
  obliquity, because their map is mostly affine.
- **The P4 limit: for passing the gate, yes; for accuracy, not at 8°.** The recommended layout
  passes in every calibration at every limit, to the nearest percent. From 9° out,
  the order of the added designs' errors holds to within about 0.01°, but for the small 3×3 at
  ±4°, which is the worst at 9° and 10° and level with the rest by 12°. At 8° layouts with axis dots at 8° lose them and are worse
  than the recommended one, 0.58° to 0.69° against 0.48°, which is no better than today's
  thirteen (0.49°).
- **The loss model's own assumptions: yes** (section 8). Doubling or halving the hold-to-hold
  variation, or asking for one or all five tracked holds, leaves the recommended layout passing
  every time.

**Repeat noise.** Each cell averages 1,000 simulated calibrations under each of the four optics
assumptions. The largest standard error is printed under each table: at most 0.003° for the P95
inside 10° in section 2, and at most 0.8 points for a share in section 5. Differences of a few
thousandths of a degree are ties.

**What this does not model:** a limit that differs by direction, as an oblique camera could give;
a limit that drifts as the pupil changes during the block; a lost P4 reported as a position
instead of as lost (XC-006); and the pupil fallback beyond the limit, with its own map (XC-006).

---

# Calibration constellation: measurements

Generated by `tools/calibration_design.py`. Do not edit the numbers by hand.

1000 simulated calibrations per design, limit and optics assumption.

## 1. The designs

Conditioning is wl-preproc's own, second-order, gate 0.10: over every dot, and over
the dots inside 10°. `closest` is the smallest distance between two dots.

| design | dots | inside 10° | holds at 5 | distinct x, y | closest (deg) | all dots | inside 10° only |
|---|---|---|---|---|---|---|---|
| today's 13 | 13 | 5 | 65 | 5, 5 | 7.66 | 0.2765 | too few dots |
| 13 + 4: axes at 5.42 | 17 | 9 | 85 | 5, 5 | 5.42 | 0.3296 | 0.2277 |
| 13 + 4: axes at 8 | 17 | 9 | 85 | 7, 7 | 2.84 | 0.2915 | 0.1714 |
| 13 + 6: axes at 7, pair at 2.71 | 19 | 11 | 95 | 9, 9 | 3.83 | 0.3351 | 0.2248 |
| 13 + 6: axes at 8, (±4, 0) | 19 | 11 | 95 | 9, 7 | 2.84 | 0.3204 | 0.2254 |
| 13 + 6: hexagon at 8 | 19 | 11 | 95 | 9, 7 | 2.07 | 0.2937 | 0.1523 |
| 13 + 8: axes at 7, 2.71 diagonals | 21 | 13 | 105 | 9, 9 | 3.83 | 0.3578 | 0.2569 |
| 13 + 8: axes at 8 and 4 | 21 | 13 | 105 | 9, 9 | 2.84 | 0.3445 | 0.2600 |
| 13 + 8: ring of 8 at 8 | 21 | 13 | 105 | 9, 9 | 3.07 | 0.2953 | 0.1400 |
| 13 + 8: 3x3 at ±4 | 21 | 13 | 105 | 7, 7 | 2.01 | 0.3688 | 0.1945 |
| 9 inside 10 (3x3 at ±6.36) | 9 | 9 | 45 | 3, 3 | 6.36 | 0.2277 | 0.2277 |
| 13 inside 10 (±6.36, ±3.18) | 13 | 13 | 65 | 5, 5 | 4.50 | 0.2765 | 0.2765 |

## 2. With P4 lost past 10°

Means over the four optics assumptions. Errors in degrees, for gaze inside 10° and
for gaze from 10° to 16°. `second-order` and `affine` are how often the usable
dots pass that gate; the map scored is the second-order one where it passes, else
the affine one.

| design | usable dots | second-order | affine | P95 inside | RMS inside | P95 10-16° | RMS 10-16° |
|---|---|---|---|---|---|---|---|
| today's 13 | 5.3 | 25% | 100% | 0.354 | 0.195 | 0.954 | 0.541 |
| 13 + 4: axes at 5.42 | 9.3 | 100% | 100% | 0.412 | 0.211 | 1.348 | 0.764 |
| 13 + 4: axes at 8 | 9.3 | 100% | 100% | 0.311 | 0.189 | 1.065 | 0.605 |
| 13 + 6: axes at 7, pair at 2.71 | 11.3 | 100% | 100% | 0.326 | 0.174 | 1.079 | 0.614 |
| 13 + 6: axes at 8, (±4, 0) | 11.3 | 100% | 100% | 0.291 | 0.163 | 0.960 | 0.544 |
| 13 + 6: hexagon at 8 | 11.3 | 100% | 100% | 0.289 | 0.179 | 1.011 | 0.575 |
| 13 + 8: axes at 7, 2.71 diagonals | 13.3 | 100% | 100% | 0.317 | 0.163 | 1.020 | 0.580 |
| 13 + 8: axes at 8 and 4 | 13.3 | 100% | 100% | 0.285 | 0.152 | 0.919 | 0.520 |
| 13 + 8: ring of 8 at 8 | 13.3 | 100% | 100% | 0.270 | 0.172 | 0.960 | 0.548 |
| 13 + 8: 3x3 at ±4 | 13.3 | 100% | 100% | 0.515 | 0.244 | 1.634 | 0.922 |
| 9 inside 10 (3x3 at ±6.36) | 8.8 | 100% | 100% | 0.345 | 0.191 | 1.108 | 0.620 |
| 13 inside 10 (±6.36, ±3.18) | 12.8 | 100% | 100% | 0.323 | 0.166 | 1.016 | 0.572 |

Repeat noise: the largest standard error of a P95 above is 0.003 deg.

Repeat noise: the largest standard error of a P95 beyond 10° above is 0.010 deg.

## 3. The same, under each optics assumption

P95 error (deg) inside 10°, P4 lost past 10°.

| design | near-axial | moderate | strong obliquity | radial-dominated |
|---|---|---|---|---|
| today's 13 | 0.324 | 0.354 | 0.406 | 0.329 |
| 13 + 4: axes at 5.42 | 0.414 | 0.409 | 0.415 | 0.410 |
| 13 + 4: axes at 8 | 0.309 | 0.311 | 0.309 | 0.313 |
| 13 + 6: axes at 7, pair at 2.71 | 0.323 | 0.328 | 0.322 | 0.328 |
| 13 + 6: axes at 8, (±4, 0) | 0.293 | 0.287 | 0.292 | 0.293 |
| 13 + 6: hexagon at 8 | 0.291 | 0.285 | 0.287 | 0.291 |
| 13 + 8: axes at 7, 2.71 diagonals | 0.319 | 0.318 | 0.317 | 0.315 |
| 13 + 8: axes at 8 and 4 | 0.286 | 0.283 | 0.285 | 0.286 |
| 13 + 8: ring of 8 at 8 | 0.266 | 0.271 | 0.270 | 0.272 |
| 13 + 8: 3x3 at ±4 | 0.505 | 0.514 | 0.520 | 0.519 |
| 9 inside 10 (3x3 at ±6.36) | 0.346 | 0.347 | 0.342 | 0.344 |
| 13 inside 10 (±6.36, ±3.18) | 0.316 | 0.323 | 0.321 | 0.330 |

## 4. Where P4 is lost

Means over the four optics assumptions, as the limit moves.

How often the usable dots pass the second-order gate:

| design | 8° | 9° | 10° | 11° | 12° | no loss |
|---|---|---|---|---|---|---|
| today's 13 | 0% | 0% | 25% | 98% | 100% | 100% |
| 13 + 4: axes at 5.42 | 99% | 100% | 100% | 100% | 100% | 100% |
| 13 + 4: axes at 8 | 60% | 100% | 100% | 100% | 100% | 100% |
| 13 + 6: axes at 7, pair at 2.71 | 100% | 100% | 100% | 100% | 100% | 100% |
| 13 + 6: axes at 8, (±4, 0) | 86% | 100% | 100% | 100% | 100% | 100% |
| 13 + 6: hexagon at 8 | 68% | 100% | 100% | 100% | 100% | 100% |
| 13 + 8: axes at 7, 2.71 diagonals | 100% | 100% | 100% | 100% | 100% | 100% |
| 13 + 8: axes at 8 and 4 | 99% | 100% | 100% | 100% | 100% | 100% |
| 13 + 8: ring of 8 at 8 | 86% | 100% | 100% | 100% | 100% | 100% |
| 13 + 8: 3x3 at ±4 | 100% | 100% | 100% | 100% | 100% | 100% |
| 9 inside 10 (3x3 at ±6.36) | 14% | 94% | 100% | 100% | 100% | 100% |
| 13 inside 10 (±6.36, ±3.18) | 100% | 100% | 100% | 100% | 100% | 100% |

P95 error (deg) inside 10°:

| design | 8° | 9° | 10° | 11° | 12° | no loss |
|---|---|---|---|---|---|---|
| today's 13 | 0.488 | 0.328 | 0.354 | 0.352 | 0.256 | 0.176 |
| 13 + 4: axes at 5.42 | 0.618 | 0.444 | 0.412 | 0.301 | 0.233 | 0.158 |
| 13 + 4: axes at 8 | 0.585 | 0.345 | 0.311 | 0.267 | 0.229 | 0.153 |
| 13 + 6: axes at 7, pair at 2.71 | 0.483 | 0.347 | 0.326 | 0.268 | 0.222 | 0.149 |
| 13 + 6: axes at 8, (±4, 0) | 0.691 | 0.327 | 0.291 | 0.252 | 0.217 | 0.147 |
| 13 + 6: hexagon at 8 | 0.582 | 0.324 | 0.289 | 0.241 | 0.203 | 0.150 |
| 13 + 8: axes at 7, 2.71 diagonals | 0.443 | 0.338 | 0.317 | 0.261 | 0.215 | 0.145 |
| 13 + 8: axes at 8 and 4 | 0.609 | 0.317 | 0.285 | 0.247 | 0.213 | 0.142 |
| 13 + 8: ring of 8 at 8 | 0.587 | 0.300 | 0.270 | 0.226 | 0.194 | 0.143 |
| 13 + 8: 3x3 at ±4 | 0.649 | 0.577 | 0.515 | 0.295 | 0.215 | 0.148 |
| 9 inside 10 (3x3 at ±6.36) | 0.411 | 0.526 | 0.345 | 0.313 | 0.313 | 0.312 |
| 13 inside 10 (±6.36, ±3.18) | 0.632 | 0.468 | 0.323 | 0.304 | 0.300 | 0.301 |

Repeat noise: the largest standard error of a P95 above is 0.007 deg.

P95 error (deg) from 10° to 16°:

| design | 8° | 9° | 10° | 11° | 12° | no loss |
|---|---|---|---|---|---|---|
| today's 13 | 1.004 | 0.773 | 0.954 | 1.085 | 0.733 | 0.344 |
| 13 + 4: axes at 5.42 | 1.982 | 1.449 | 1.348 | 0.946 | 0.700 | 0.337 |
| 13 + 4: axes at 8 | 1.581 | 1.172 | 1.065 | 0.863 | 0.702 | 0.324 |
| 13 + 6: axes at 7, pair at 2.71 | 1.518 | 1.140 | 1.079 | 0.854 | 0.678 | 0.329 |
| 13 + 6: axes at 8, (±4, 0) | 2.025 | 1.059 | 0.960 | 0.799 | 0.669 | 0.322 |
| 13 + 6: hexagon at 8 | 1.650 | 1.115 | 1.011 | 0.795 | 0.624 | 0.324 |
| 13 + 8: axes at 7, 2.71 diagonals | 1.382 | 1.085 | 1.020 | 0.819 | 0.657 | 0.329 |
| 13 + 8: axes at 8 and 4 | 1.847 | 1.006 | 0.919 | 0.773 | 0.653 | 0.320 |
| 13 + 8: ring of 8 at 8 | 1.727 | 1.053 | 0.960 | 0.755 | 0.608 | 0.321 |
| 13 + 8: 3x3 at ±4 | 2.051 | 1.825 | 1.634 | 0.921 | 0.650 | 0.337 |
| 9 inside 10 (3x3 at ±6.36) | 1.048 | 1.687 | 1.108 | 1.006 | 1.006 | 0.998 |
| 13 inside 10 (±6.36, ±3.18) | 2.034 | 1.500 | 1.016 | 0.958 | 0.946 | 0.956 |

Repeat noise: the largest standard error of a P95 beyond 10° above is 0.021 deg.

## 5. Dots the animal skips, on top of P4 loss

How often the second-order gate still passes, the skipped dots drawn at random
from all those presented, P4 lost past 10°:

| design | skip 0 | skip 1 | skip 2 | skip 3 | skip 4 | skip 5 | P95 inside, skip 5 | no map, skip 5 |
|---|---|---|---|---|---|---|---|---|
| today's 13 | 25% | 15% | 7% | 4% | 2% | 1% | 0.492 | 27.1% |
| 13 + 4: axes at 5.42 | 100% | 100% | 100% | 97% | 89% | 75% | 0.626 | 0.0% |
| 13 + 4: axes at 8 | 100% | 95% | 89% | 81% | 73% | 60% | 0.455 | 0.0% |
| 13 + 6: axes at 7, pair at 2.71 | 100% | 100% | 100% | 100% | 99% | 97% | 0.523 | 0.0% |
| 13 + 6: axes at 8, (±4, 0) | 100% | 100% | 100% | 100% | 99% | 96% | 0.479 | 0.0% |
| 13 + 6: hexagon at 8 | 100% | 95% | 90% | 86% | 77% | 68% | 0.368 | 0.0% |
| 13 + 8: axes at 7, 2.71 diagonals | 100% | 100% | 100% | 100% | 100% | 100% | 0.462 | 0.0% |
| 13 + 8: axes at 8 and 4 | 100% | 100% | 100% | 100% | 100% | 100% | 0.409 | 0.0% |
| 13 + 8: ring of 8 at 8 | 100% | 95% | 91% | 86% | 81% | 77% | 0.313 | 0.0% |
| 13 + 8: 3x3 at ±4 | 100% | 100% | 100% | 100% | 99% | 96% | 0.696 | 0.0% |
| 9 inside 10 (3x3 at ±6.36) | 100% | 100% | 97% | 65% | 0% | 0% | 0.502 | 0.6% |
| 13 inside 10 (±6.36, ±3.18) | 100% | 100% | 100% | 100% | 99% | 93% | 0.645 | 0.0% |

Repeat noise: the largest standard error of a P95 above is 0.006 deg.
A share above carries a standard error of at most 0.8 points.

How often the second-order gate still passes, the skipped dots drawn at random
from all those presented, P4 lost past 9°:

| design | skip 0 | skip 1 | skip 2 | skip 3 | skip 4 | skip 5 | P95 inside, skip 5 | no map, skip 5 |
|---|---|---|---|---|---|---|---|---|
| today's 13 | 0% | 0% | 0% | 0% | 0% | 0% | 0.491 | 35.0% |
| 13 + 4: axes at 5.42 | 100% | 100% | 100% | 95% | 85% | 70% | 0.637 | 0.0% |
| 13 + 4: axes at 8 | 100% | 95% | 87% | 80% | 70% | 56% | 0.486 | 0.0% |
| 13 + 6: axes at 7, pair at 2.71 | 100% | 100% | 100% | 100% | 99% | 95% | 0.560 | 0.0% |
| 13 + 6: axes at 8, (±4, 0) | 100% | 100% | 100% | 100% | 98% | 95% | 0.552 | 0.0% |
| 13 + 6: hexagon at 8 | 100% | 94% | 89% | 83% | 77% | 68% | 0.412 | 0.0% |
| 13 + 8: axes at 7, 2.71 diagonals | 100% | 100% | 100% | 100% | 100% | 100% | 0.482 | 0.0% |
| 13 + 8: axes at 8 and 4 | 100% | 100% | 100% | 100% | 100% | 100% | 0.468 | 0.0% |
| 13 + 8: ring of 8 at 8 | 100% | 95% | 90% | 85% | 80% | 76% | 0.352 | 0.0% |
| 13 + 8: 3x3 at ±4 | 100% | 100% | 100% | 99% | 98% | 95% | 0.732 | 0.0% |
| 9 inside 10 (3x3 at ±6.36) | 93% | 72% | 42% | 14% | 0% | 0% | 0.640 | 23.8% |
| 13 inside 10 (±6.36, ±3.18) | 100% | 100% | 100% | 98% | 90% | 73% | 0.838 | 0.0% |

Repeat noise: the largest standard error of a P95 above is 0.009 deg.
A share above carries a standard error of at most 0.8 points.

## 6. How far out the added axis dots go

P95 error (deg) inside 10° by limit, then how often the second order passes with P4
lost past 8°, and past 10° with five dots skipped. Means over the optics.

Four added, on the axes:

| axis dots at | 8° | 9° | 10° | 11° | second-order at 8° | at 10°, skip 5 |
|---|---|---|---|---|---|---|
| 5.42° | 0.618 | 0.440 | 0.416 | 0.302 | 100% | 74% |
| 6° | 0.549 | 0.411 | 0.382 | 0.295 | 99% | 64% |
| 6.5° | 0.511 | 0.384 | 0.362 | 0.286 | 99% | 64% |
| 7° | 0.513 | 0.368 | 0.342 | 0.276 | 98% | 66% |
| 7.5° | 0.568 | 0.351 | 0.326 | 0.270 | 89% | 61% |
| 8° | 0.590 | 0.347 | 0.311 | 0.265 | 59% | 60% |
| 8.5° | 0.528 | 0.369 | 0.299 | 0.258 | 21% | 62% |
| 9° | 0.494 | 0.429 | 0.298 | 0.254 | 4% | 59% |

Repeat noise: the largest standard error of a P95 above is 0.006 deg.

Six added: the four, and the pair at 2.71:

| axis dots at | 8° | 9° | 10° | 11° | second-order at 8° | at 10°, skip 5 |
|---|---|---|---|---|---|---|
| 5.42° | 0.590 | 0.433 | 0.401 | 0.294 | 100% | 95% |
| 6° | 0.523 | 0.396 | 0.371 | 0.285 | 100% | 96% |
| 6.5° | 0.488 | 0.371 | 0.346 | 0.275 | 100% | 96% |
| 7° | 0.476 | 0.348 | 0.327 | 0.268 | 100% | 96% |
| 7.5° | 0.534 | 0.333 | 0.308 | 0.259 | 96% | 95% |
| 8° | 0.581 | 0.327 | 0.291 | 0.252 | 75% | 95% |
| 8.5° | 0.513 | 0.353 | 0.280 | 0.245 | 33% | 96% |
| 9° | 0.430 | 0.408 | 0.280 | 0.239 | 8% | 94% |

Repeat noise: the largest standard error of a P95 above is 0.005 deg.

## 7. More dots, or more holds

P95 error (deg) inside 10°, P4 lost past 10°, at about the same total of holds. A
design with more dots spends more holds at five a dot, so part of what it gains in
section 2 is only that.

| design | dots | holds per dot | total holds | P95 inside | RMS inside |
|---|---|---|---|---|---|
| today's 13 | 13 | 8 | 104 | 0.268 | 0.149 |
| 13 + 4: axes at 8 | 17 | 6 | 102 | 0.287 | 0.176 |
| 13 + 6: axes at 7, pair at 2.71 | 19 | 5 | 95 | 0.327 | 0.175 |
| 13 + 6: axes at 7, pair at 2.71 | 19 | 6 | 114 | 0.303 | 0.162 |
| 13 + 8: axes at 7, 2.71 diagonals | 21 | 5 | 105 | 0.319 | 0.164 |

Repeat noise: the largest standard error of a P95 above is 0.001 deg.

## 8. The loss model's own assumptions

P4 lost past 10°. `scatter` is how far the limit moves from hold to hold (SD);
`tracked` is how many of a dot's 5 holds must have kept P4 for it to count. Each
cell: usable dots, second-order passes, P95 inside 10°.

| design | scatter 0.5°, tracked 3 | scatter 1°, tracked 3 | scatter 2°, tracked 3 | scatter 1°, tracked 1 | scatter 1°, tracked 5 |
|---|---|---|---|---|---|
| today's 13 | 5.0, 2%, 0.313 | 5.3, 24%, 0.351 | 5.8, 60%, 0.414 | 7.8, 99%, 0.404 | 4.7, 0%, 0.337 |
| 13 + 4: axes at 8 | 9.0, 100%, 0.313 | 9.3, 100%, 0.309 | 9.7, 100%, 0.324 | 11.8, 100%, 0.308 | 8.2, 99%, 0.361 |
| 13 + 6: axes at 7, pair at 2.71 | 11.0, 100%, 0.332 | 11.3, 100%, 0.328 | 11.8, 100%, 0.327 | 13.8, 100%, 0.316 | 10.7, 100%, 0.349 |
| 13 + 8: axes at 7, 2.71 diagonals | 13.0, 100%, 0.322 | 13.3, 100%, 0.320 | 13.8, 100%, 0.318 | 15.8, 100%, 0.309 | 12.7, 100%, 0.338 |

Repeat noise: the largest standard error of a P95 above is 0.002 deg.

## 9. Whether the second order is worth reaching

P95 error (deg) inside 10°, P4 lost past 10°, with the map the session gets today
(the second order wherever it passes) and with an affine map from the same dots.
`scatter` is gaze about the dot from hold to hold (SD, per axis): 0.35° is this
script's assumption everywhere else.

| design | scatter | map | near-axial | moderate | strong obliquity | radial-dominated | mean |
|---|---|---|---|---|---|---|---|
| today's 13 | 0.35° | as today | 0.308 | 0.346 | 0.407 | 0.320 | 0.345 |
| today's 13 | 0.35° | affine | 0.266 | 0.309 | 0.382 | 0.274 | 0.307 |
| today's 13 | 0.20° | as today | 0.176 | 0.228 | 0.298 | 0.194 | 0.224 |
| today's 13 | 0.20° | affine | 0.152 | 0.216 | 0.309 | 0.170 | 0.212 |
| today's 13 | 0.10° | as today | 0.095 | 0.163 | 0.245 | 0.114 | 0.154 |
| today's 13 | 0.10° | affine | 0.084 | 0.172 | 0.279 | 0.105 | 0.160 |
| 13 + 6: axes at 7, pair at 2.71 | 0.35° | as today | 0.323 | 0.325 | 0.324 | 0.330 | 0.326 |
| 13 + 6: axes at 7, pair at 2.71 | 0.35° | affine | 0.189 | 0.247 | 0.331 | 0.202 | 0.242 |
| 13 + 6: axes at 7, pair at 2.71 | 0.20° | as today | 0.188 | 0.188 | 0.186 | 0.188 | 0.187 |
| 13 + 6: axes at 7, pair at 2.71 | 0.20° | affine | 0.112 | 0.192 | 0.293 | 0.132 | 0.182 |
| 13 + 6: axes at 7, pair at 2.71 | 0.10° | as today | 0.096 | 0.095 | 0.095 | 0.098 | 0.096 |
| 13 + 6: axes at 7, pair at 2.71 | 0.10° | affine | 0.065 | 0.168 | 0.279 | 0.091 | 0.151 |

Repeat noise: the largest standard error of a P95 above is 0.002 deg.

## 10. The layout this recommends

19 dots: today's 13, and 6 added inside 10°. 95 rewarded holds at 5 a dot.

| dot | x (deg) | y (deg) | eccentricity |  |
|---|---|---|---|---|
| 1 | -10.84 | -10.84 | 15.33 | today's |
| 2 | 0.00 | -10.84 | 10.84 | today's |
| 3 | 10.84 | -10.84 | 15.33 | today's |
| 4 | -10.84 | 0.00 | 10.84 | today's |
| 5 | 0.00 | 0.00 | 0.00 | today's |
| 6 | 10.84 | 0.00 | 10.84 | today's |
| 7 | -10.84 | 10.84 | 15.33 | today's |
| 8 | 0.00 | 10.84 | 10.84 | today's |
| 9 | 10.84 | 10.84 | 15.33 | today's |
| 10 | 5.42 | 5.42 | 7.66 | today's |
| 11 | -5.42 | 5.42 | 7.66 | today's |
| 12 | 5.42 | -5.42 | 7.66 | today's |
| 13 | -5.42 | -5.42 | 7.66 | today's |
| 14 | 7.00 | 0.00 | 7.00 | **added** |
| 15 | -7.00 | 0.00 | 7.00 | **added** |
| 16 | 0.00 | 7.00 | 7.00 | **added** |
| 17 | 0.00 | -7.00 | 7.00 | **added** |
| 18 | 2.71 | 2.71 | 3.83 | **added** |
| 19 | -2.71 | -2.71 | 3.83 | **added** |
