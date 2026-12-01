---
title: "figma match strips Framelink's text markup and unescapes what the designer typed (#521)"
author: Reggie
date: 2026-12-01
branch: fix-521-figma-styled-text
cost: { minutes: 5, tokens: 200647 }
id: l-99b6384a
scope: repo
status: active
src: agent
touches:
  - bin/fc_designmatch.py
  - docs/verify.md
  - tests/test_designmatch.py
---

## Decided
- Framelink 0.13.2 (read in its dist code; compose runs it through npx figma-developer-mcp) writes a TEXT node's text two ways.
  With no style overrides and no list: the text with a backslash before each of `\ * _ ~ [ ] ( ) { }` and each line break as a backslash-n.
  With overrides: each run is italic `*x*`, then bold `**x**`, then strike `~~x~~`, then link `[x](url)` (parens and whitespace in the url are percent-encoded), with leading and trailing whitespace outside the markers, and `{tsN}...{/tsN}` around a run whose style differs in some other way (colour, size, family).
  Lines are joined by a literal backslash-n.
- fc_designmatch.plain_text is the one place that undoes this, called from elements() so compare, fact_line and the judge facts all read plain words.
  A backslash-escaped character is that character.
  Markup goes only where it opens and closes: an open marker touches the word after it, a close marker the word before it, `{tsN}` pairs by N, `[` pairs with the next `](url)`.
  An unpaired or space-padded marker (a bare `2 * 3`) stays, so an older Framelink that did not escape still reads right.
- Plain text was broken too, not only styled runs: a node typed `Price (USD)` arrives as `Price \(USD\)` and never matched the page.
## Tried and ruled out
- Stripping every `*` and `{...}`: it eats what a designer typed, and Framelink's own escape is the only way to tell them apart.
- Comparing a styled run's own properties (boldWeight against the built `<a>` or `<b>`): not done.
  The node carries one boldWeight for all bold runs, and a build that styles a run without an element of its own would turn into noise.
## Watch out
- List lines are written with a `- ` or `1. ` prefix (2 spaces of indent a level), and typed text of that shape is not escaped, so the two cannot be told apart from the text alone.
  List prefixes are left in place.
