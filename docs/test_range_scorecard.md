# mainship test range — scorecard

_2026-12-03 22:43 UTC · SYNTHETIC scenarios (rendered sky and drones), hybrid detector (motion finds, RF-DETR confirms), 3 cameras. Not real footage._

**6/6 scenarios pass.**

## ✅ baseline
Shahed-type inbound (silent), recon quad hovering (Remote ID), bird near cam1, light aircraft (ADS-B).

| object | role | tracked | 3D err | alert | first alert | range at alert | Remote ID | launch bearing err | pass |
|---|---|---|---|---|---|---|---|---|---|
| delta_owa | drone | yes | 3.2 m | yes | 2.4 s | 3472 m | silent | 0° | ✅ |
| quadcopter | drone | yes | 0.4 m | yes | 2.4 s | 493 m | broadcasting | — | ✅ |
| bird | bird | yes | — | no | — | — | — | — | ✅ |
| aircraft | aircraft | yes ×3 | 4.3 m | no | — | — | ADS-B: LZ-PLV | — | ✅ |

False alarms (alerts on nothing real, shown at any time): **0** · extra alerts for an already-alerted object: 0

## ✅ swarm
Three silent quads converging from 030°/050°/070° (500 m out) plus a Shahed-type inbound on 045°.

| object | role | tracked | 3D err | alert | first alert | range at alert | Remote ID | launch bearing err | pass |
|---|---|---|---|---|---|---|---|---|---|
| quad_0 | drone | yes | 0.6 m | yes | 3.4 s | 493 m | silent | 0° | ✅ |
| quad_1 | drone | yes | 0.6 m | yes | 3.6 s | 491 m | silent | 1° | ✅ |
| quad_2 | drone | yes | 0.6 m | yes | 2.4 s | 501 m | silent | 0° | ✅ |
| owa_1 | drone | yes | 3.4 m | yes | 2.6 s | 3270 m | silent | 0° | ✅ |

False alarms (alerts on nothing real, shown at any time): **0** · extra alerts for an already-alerted object: 0

## ✅ birds_only
Four birds circling close to the cameras and a light aircraft with ADS-B. No drones: zero alerts expected.

| object | role | tracked | 3D err | alert | first alert | range at alert | Remote ID | launch bearing err | pass |
|---|---|---|---|---|---|---|---|---|---|
| bird_0 | bird | yes | — | no | — | — | — | — | ✅ |
| bird_1 | bird | yes ×2 | 1.5 m | no | — | — | — | — | ✅ |
| bird_2 | bird | yes ×2 | 1.2 m | no | — | — | — | — | ✅ |
| bird_3 | bird | yes | 0.9 m | no | — | — | — | — | ✅ |
| aircraft | aircraft | yes ×2 | 8.4 m | no | — | — | ADS-B: LZ-BRD | — | ✅ |

False alarms (alerts on nothing real, shown at any time): **0** · extra alerts for an already-alerted object: 0

## ✅ busy_sky
Airliner and helicopter (both ADS-B) plus one silent fixed-wing recon drone. Exactly one alert expected.

| object | role | tracked | 3D err | alert | first alert | range at alert | Remote ID | launch bearing err | pass |
|---|---|---|---|---|---|---|---|---|---|
| airliner | aircraft | yes ×2 | 11.0 m | no | — | — | ADS-B: FBU4512 | — | ✅ |
| heli | aircraft | yes | 4.0 m | no | — | — | ADS-B: LZ-HEL | — | ✅ |
| recon | drone | yes | 2.9 m | yes | 2.6 s | 2122 m | silent | 0° | ✅ |

False alarms (alerts on nothing real, shown at any time): **0** · extra alerts for an already-alerted object: 0

## ✅ long_range
Shahed-type from 5 km. Measures how far out the first alert fires (no pass/fail on range).

| object | role | tracked | 3D err | alert | first alert | range at alert | Remote ID | launch bearing err | pass |
|---|---|---|---|---|---|---|---|---|---|
| owa_far | drone | yes | 4.0 m | yes | 2.6 s | 4870 m | silent | 0° | ✅ |

False alarms (alerts on nothing real, shown at any time): **0** · extra alerts for an already-alerted object: 0

## ✅ hard_weather
Baseline objects, but clouds drift across the frame, the cameras vibrate on their masts and the sensor is noisier. A stress test for the model-free motion detector.

| object | role | tracked | 3D err | alert | first alert | range at alert | Remote ID | launch bearing err | pass |
|---|---|---|---|---|---|---|---|---|---|
| delta_owa | drone | yes | 6.1 m | yes | 3.4 s | 3422 m | silent | 0° | ✅ |
| quadcopter | drone | yes ×2 | 2.1 m | yes | 2.4 s | 493 m | broadcasting | — | ✅ |
| bird | bird | yes | — | no | — | — | — | — | ✅ |
| aircraft | aircraft | yes ×3 | 13.6 m | no | — | — | ADS-B: LZ-PLV | — | ✅ |

False alarms (alerts on nothing real, shown at any time): **0** · extra alerts for an already-alerted object: 0 (+1 folded into the first once the same Remote ID serial matched)
