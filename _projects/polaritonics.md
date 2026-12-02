---
layout: page
title: Computational Polaritonics
description: >
  Polaritons are hybrid light–matter quasiparticles that emerge under strong coupling, which can significantly modify the physical properties and chemical reactivity of molecular systems. Atomistic simulations provide both microscopic and macroscopic insights into these effects, helping interpret experimental observations and make testable predictions.
img: assets/img/research_figures/cavmd.png
img_scale: 1.0
importance: 1
category: work
research_area: photonics
research_filter: Polaritonics
related_publications: true
scholar:
  sort_by: urldate,key
  order: descending,descending
  group_by: year
  group_order: descending
---

`CavMD` is an efficient method for simulating collective vibrational strong coupling in large ensembles of realistic molecules in a Fabry–Pérot cavity, where photons are described by a set of harmonic oscillators in the normal-mode basis.

Using this framework, we can study how cavity environments reshape intramolecular vibrational energy transfer, including the selective excitation of IR-inactive modes via vibrational polaritons in the single-mode limit {% cite jiSelectiveExcitationIRInactive2025 %}.

Beyond the single-mode limit, `Mesoscale CavMD` extends the capabilities of the `CavMD` method to study macroscopic transport in polaritonic systems. The goal of simulating ever-larger systems led to the development of `MaxwellLink`, a new software package for self-consistent light–matter simulations {% cite jiMaxwellLinkUnifiedFramework2026 %}.

Using this powerful simulation software, we report a novel mechanism for freezing vibrational polariton transport that goes beyond a simple ballistic-to-diffusive picture. Under strong pumping, polariton transport becomes spatially frozen due to in-plane symmetry breaking in k-space {% cite jiNonlinearFreezingVibrational2026 %}. Recently, inspired by the freezing mechanism, we achieved the first atomistic simulation of vibrational polariton condensation. This has provided the final missing piece of the puzzle, which had been absent since the first paper on exciton-polariton condensation was published 20 years ago {% cite jiAtomisticEmergenceVibrational2026 %}.

<div class="row">
  <div class="col-sm-8 mx-auto mt-3 mt-md-0">
    {% include figure.liquid loading="eager" path="assets/img/research_figures/cavmd.png" title="Selective excitation via vibrational polaritons" class="img-fluid rounded z-depth-1 d-block mx-auto" max-width="600px" %}
  </div>
</div>
<div class="caption">
  Fabry–Pérot cavity setup in CavMD.
</div>
