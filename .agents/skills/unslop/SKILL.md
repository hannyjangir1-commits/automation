---
name: unslop
description: Audit and refine Venturelume screens so they feel product-specific and deliberately designed instead of AI-generated. Use for UI cleanup, redesign, visual QA, or landing-page polish.
license: CC-BY-4.0
metadata:
  author: Damir Sokolovsky
  source: https://github.com/heydamir/unslop
---

# Unslop

Adapted from Damir Sokolovsky's `unslop` skill, licensed CC BY 4.0. Preserve this credit and link in copies or adaptations.

Use this workflow when reviewing or changing a Venturelume screen. Preserve the product, content order, routes, and working behavior. Change only presentation unless the user explicitly requests product changes.

## Workflow

1. Inspect the rendered screen and its source. Prefer a real browser render; if browser access is unavailable, inspect the template and CSS and state that rendered inspection is pending.
2. Audit every visible surface for hue gradients, gradient text, glows, decorative blobs, emoji icons, arbitrary spacing, inconsistent radii, noisy copy, fake data, excessive pills, competing accents, unexplained motion, and weak responsive behavior.
3. Write a short direction before editing: product, character, world, moments, and signature detail.
4. Apply passes in order: spacing, color, icons, copy, type, layout, details, visuals, motion.
5. Use a 4px spacing grid, one low-saturation neutral ramp, three text roles, one restrained accent, nested radii, and named transitions. Keep rich color inside the product preview or one meaningful moment.
6. Remove gradient text, hue-to-hue gradients, colored glows, generic AI decoration, emoji labels, hype claims, greeting headlines, and unnecessary looping motion. Do not replace removed decoration with another trend.
7. Keep one primary action and at most one secondary action in the hero. Prefer an asymmetric split or product preview over a centered stack.
8. Check keyboard focus, contrast, reduced motion, mobile stacking, and that equal components share size and spacing.
9. Report the direction, audit findings, changes by pass, and any remaining browser-verification limits.

## Venturelume direction

- Product: a calm chat-first workspace that helps technical students turn projects into validated startup plans.
- Character: exact, encouraging, grounded.
- World: a workbench where code becomes a clear route to users.
- Moments: the discovery conversation and the structured module preview.
- Signature: a small amber route marker used only for the active path or primary action.

## Attribution

Source: https://github.com/heydamir/unslop
Author: Damir Sokolovsky (https://x.com/heydamir)
License: CC BY 4.0
