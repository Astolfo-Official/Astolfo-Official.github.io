---
layout: page
title: AI-enhanced Research
description: >
  As AI become increasingly capable, ignoring them risks a rapid academic death. Yet blind trust in AI agents is dangerous: they remain prone to hallucinations and can present fabricated claims with unsettling confidence. Learning to use these agents within clear boundaries, to automate repetitive tasks and conduct preliminary explorations, while rigorously checking their outputs, is becoming a survival skill for the modern scientists.
img: assets/img/research_figures/fermilink.png
img_scale: 1.22
importance: 3
category: work
research_area: ai-agents
research_filter: AI Agents
related_publications: true
scholar:
  sort_by: urldate,key
  order: descending,descending
  group_by: year
  group_order: descending
---

`AI-enhanced Research` explores how large language models and autonomous agents can assist scientific discovery by planning simulations, coordinating domain tools, and improving research code. The focus is on building reliable agentic workflows that remain grounded in physics, chemistry, and numerical constraints rather than treating scientific computing as a generic text-generation problem.

A representative direction in this effort is `FermiLink`, a unified agent framework for multidomain autonomous scientific simulations {% cite mengFermiLinkUnifiedAgent2026 %}. This line of work studies how LLM-based agents can decompose scientific tasks, interface with simulation backends, iteratively refine code, and organize multi-step computational experiments across different research settings.

<div class="row">
  <div class="col-sm-8 mx-auto mt-3 mt-md-0">
    {% include figure.liquid loading="eager" path="assets/img/publication_preview/mengFermiLinkUnifiedAgent2026.png" title="FermiLink for autonomous scientific simulations" class="img-fluid rounded z-depth-1 d-block mx-auto" max-width="300px" %}
  </div>
</div>
<div class="caption">
  FermiLink, a unified agent framework for multidomain autonomous scientific simulations.
</div>
