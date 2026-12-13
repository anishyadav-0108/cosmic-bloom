# Cosmic Bloom — A Particle Universe Experience

**Cosmic Bloom** is a procedural generative-art piece where up to **14,000 luminous particles** gather from a tilted spiral galaxy into a multi-layered cosmic flower, bloom with gentle organic motion, shift across five color palettes with an outward radial sweep, detonate into a burst of dust and shockwaves, and reassemble in an endless cycle.

Available as:
- **`cosmic_bloom.py`** — Python implementation using `pygame` and `numpy` with struct-of-arrays physics and half-resolution bloom/trail post-processing.
- **`cosmic_bloom.html`** — Self-contained HTML5 Canvas + JavaScript port that runs directly in the browser with no build step or external dependencies.

---

## Features & Visual Architecture

- **Endless Timeline State Machine (`Director`)**: Orchestrates initial formation, blooming, hold phase, detonation/dissolve, palette transitions, and infinite reassembly.
- **Parametric Flower & Swarm Physics (`Blueprint` & `Swarm`)**: Generates a curved Bézier stem, veined leaves, a pulsing core, and four layered petal rings (`9`, `9`, `8`, and `6` petals) driven by damped spring forces, curl/sway motion, and flow noise.
- **Outward-Sweeping Color Engine (`Palette`)**: Smoothly interpolates across **5 built-in palettes** (*Aurora Teal*, *Amethyst*, *Rose Quartz*, *Ice Blue*, and *Golden Amber*) sweeping outward from the flower's core.
- **Atmosphere & Post-Processing (`Backdrop`, `StarField`, `DustField`, `ShockWave`, `PostFX`)**: Procedural value-noise nebula and vignette, twinkling parallax starfield, soft bokeh dust motes, multi-ring shockwaves, half-resolution trail accumulation, bloom pyramid, and adaptive quality scaling.

---

## Quick Start

### Option 1: Browser (HTML5 Canvas)

1. Open `cosmic_bloom.html` directly in any modern web browser.
2. Optional query parameters:
   - `?lite` — Uses `6,000` particles for lighter hardware (e.g., `cosmic_bloom.html?lite`).
   - `?speed=3` — Adjusts simulation playback speed (default is `1.5`).

### Option 2: Python (Pygame + NumPy)

Install dependencies:

```bash
pip install pygame numpy
