# MApper — Brand Guide

*For icon design, marketing assets, and visual identity*

---

## 1. Product Identity

### Name
**MApper** — capital M, capital A, lowercase pper.

The name comes from **MA**p: **M**ulti-method **A**ssessment of **p**roducts, processes and environmental resources. The "pper" completes the word "mapper" — suggesting navigation, mapping, and charting a course through complex environmental data.

**Never write:** Mapper, MAPPER, mApper, MapPer.

### Tagline
**Unified LCA · DSM/MFA · pLCA · AESA**

Short version: "Multi-method sustainability assessment"

One-liner: "The first software integrating Life Cycle Assessment, Dynamic Stock Modeling, Prospective LCA, and Absolute Environmental Sustainability Assessment."

### What it does (plain language)
MApper helps researchers and sustainability practitioners assess whether a product system, fleet, or sector operates within the planet's ecological limits. It tracks products from birth to death across decades, computes environmental impacts, models how technology evolves, and compares results against science-based planetary boundaries.

### Target audience
- Academic researchers in industrial ecology and sustainability science
- Environmental consultancies (Rambøll, COWI, Arup)
- National energy/environment agencies
- Automotive OEMs and battery manufacturers
- Anyone assessing absolute environmental sustainability

---

## 2. Visual Identity

### Core concept
MApper lives at the intersection of **scientific rigor** and **navigational clarity**. The visual identity should feel like a mission-control tool — precise, dark, authoritative — while remaining approachable for researchers who aren't software engineers.

Think: **observatory dashboard**, not startup SaaS. **Scientific instrument**, not consumer app.

### Color palette

#### Primary (dark foundation)
| Name | Hex | Usage |
|------|-----|-------|
| Background | `#0d1117` | App background, primary dark surface |
| Surface | `#161b22` | Cards, panels, elevated surfaces |
| Border | `#30363d` | Dividers, card borders |
| Text primary | `#e6edf3` | Headings, primary content |
| Text secondary | `#8b949e` | Labels, descriptions, metadata |
| Text tertiary | `#484f58` | Hints, disabled text |

#### Accent (teal — the signature color)
| Name | Hex | Usage |
|------|-----|-------|
| Accent | `#14b8a6` | Primary actions, active states, links, highlights |
| Accent hover | `#2dd4bf` | Hover states |
| Accent muted | `#0f766e` | Subtle accents, pressed states |
| Accent bg | `rgba(20,184,166,0.1)` | Tinted backgrounds |

Teal was chosen because:
- It sits between blue (trust, technology) and green (sustainability, environment)
- It's distinct from every major LCA software (SimaPro=blue, openLCA=green, GaBi=red)
- It reads well on dark backgrounds without being neon
- It carries associations with water, atmosphere, and earth systems

#### Semantic colors (used in AESA and status indicators)
| Name | Hex | Meaning |
|------|-----|---------|
| Safe | `#1D9E75` | Within Safe Operating Space (SR ≤ 1.0) |
| Uncertainty | `#EF9F27` | Zone of Uncertainty (1.0 < SR ≤ 2.0) |
| High Risk | `#E24B4A` | High Risk Zone (SR > 2.0) |

These are **never** used as accent or brand colors — they are reserved for sustainability assessment status only.

#### Alternative accents (user-selectable themes)
MApper offers 6 accent themes. The default is teal, but users can switch to:
| Theme | Hex |
|-------|-----|
| Teal (default) | `#14b8a6` |
| Blue | `#3b82f6` |
| Purple | `#8b5cf6` |
| Orange | `#f97316` |
| Rose | `#f43f5e` |
| Emerald | `#10b981` |

For brand/marketing materials, **always use teal**. The alternative themes are a user preference feature, not brand variants.

---

## 3. Logo & Icon

### Current state
MApper currently uses a text-based logo: **MApper** with "MA" in teal and "pper" in white. The website favicon uses a teal node-M design. No formal icon exists yet.

### Icon design brief

**Format requirements:**
- Desktop app icon: 512×512 px and 1024×1024 px (macOS .icns), 256×256 (Windows .ico)
- Website favicon: 32×32, 180×180 (Apple touch), 192×192 and 512×512 (PWA manifest)
- Social/marketing: 1200×1200 for social profiles, og:image at 1200×630

**Design direction:**

The icon should communicate:
1. **Multi-method integration** — multiple things coming together into one
2. **Environmental / planetary scope** — this is about sustainability
3. **Scientific precision** — not playful, not corporate, but rigorous
4. **Navigation / mapping** — charting a course, finding a path

**Concepts to explore:**

*Concept A — Interconnected nodes*
A network of nodes (3-4) connected by lines, forming an abstract "M" or a molecular/system structure. Nodes could represent the 4 methods (LCA, DSM, pLCA, AESA) converging. Teal nodes on dark background. This extends the existing website canvas animation (orbiting nodes with connecting lines).

*Concept B — Radar/compass*
The AESA radar chart is MApper's most distinctive visualization — a polar chart showing whether a system operates within planetary boundaries. An abstracted radar shape (concentric circles with a filled polygon) could serve as the icon. Teal polygon on dark concentric rings.

*Concept C — Layered rings*
Concentric rings representing the planetary boundaries (Safe Operating Space), with an "M" or arrow element at the center. The rings could be segmented like the AESA radar spokes. Teal accent on dark background.

*Concept D — Stylized M*
A geometric "M" constructed from connected pathway lines (suggesting flows, mapping, connections). The "M" could incorporate an upward arrow (progress toward sustainability) or a node-junction motif.

**What to avoid:**
- Globes or generic earth imagery (overused in sustainability)
- Leaves, trees, or recycling arrows (too consumer/greenwashing)
- Flat/childish illustration style (this is a scientific tool)
- Gradients or gloss effects (the app is flat dark design)
- Bright/neon colors that look garish on a dark background
- Overly complex details that disappear at 32×32

**Style constraints:**
- Must read clearly at 32×32 (favicon) and 1024×1024 (app icon)
- Must work on both dark and light backgrounds (dark mode app vs light OS dock)
- Flat design, minimal detail, strong silhouette
- The icon should be recognizable without any text
- If color is removed (monochrome), it should still work

**Reference mood:**
- Figma's diamond icon — simple, geometric, instantly recognizable
- Linear.app's abstract mark — clean, modern, dark-native
- Obsidian's crystal — geometric, distinctive, works at all sizes
- Stripe's gradient mark — sophisticated, non-literal

---

## 4. Typography

### In-app
- Primary: system sans-serif stack (the app uses the OS default)
- Code/data: system monospace
- No custom fonts are loaded in the app (performance choice)

### Marketing / website / presentations
- Headings: a geometric sans-serif with character (suggestions: Satoshi, General Sans, Cabinet Grotesk, Outfit)
- Body: a clean sans-serif (suggestions: Inter, DM Sans, Plus Jakarta Sans)
- Monospace for code/technical content: JetBrains Mono, Fira Code

### Logo typography
The "MApper" wordmark uses:
- "MA" in accent teal (`#14b8a6`)
- "pper" in white/light (`#e6edf3`)
- A clean geometric sans-serif, medium weight
- Tracking slightly loose for legibility

---

## 5. Voice & Tone

### Personality
- **Rigorous** — this is a scientific tool. Don't oversell, don't hype.
- **Direct** — researchers value clarity over marketing polish.
- **Confident but not arrogant** — "the first software to integrate..." is a factual claim.
- **Accessible** — complex methodology explained simply, without dumbing down.

### Writing style
- Lead with what the user can DO, not what the technology IS
- Use precise terminology (LCA, DSM, AESA) — our audience knows these terms
- Avoid corporate buzzwords ("revolutionize", "disrupt", "game-changing", "leverage", "synergize")
- Short sentences. Active voice. Concrete examples.
- When explaining something complex, use the pattern: concept → formula → worked example

### Examples

**Good:** "MApper tracks 2.88 million vehicles across 25 years, from manufacturing to scrappage, and compares the fleet's environmental footprint against planetary boundaries."

**Bad:** "MApper leverages cutting-edge AI-powered analytics to revolutionize how stakeholders approach sustainability challenges in the automotive ecosystem."

**Good:** "Is the Danish fleet sustainable? The answer depends on which planetary boundary you ask about — and how you allocate the Safe Operating Space."

**Bad:** "Our holistic platform enables comprehensive sustainability insights through multi-dimensional analytical frameworks."

---

## 6. Imagery & Visuals

### Screenshots
- Always use the dark theme (default teal accent)
- Show real data, not empty states
- Highlight the AESA radar chart and stock composition charts — these are the most distinctive visuals
- Crop to focus on the relevant feature, don't show the full window with surrounding OS chrome

### Diagrams
- Use the app's own color palette (dark background, teal accents)
- Pipeline diagrams: Database → pLCA → Architect → DSM → Impact → AESA
- System boundary diagrams: flat, minimal, dark-native
- Avoid generic stock photos or AI-generated imagery

### Presentations
- Dark slides (matching the app aesthetic)
- Minimal text per slide
- One chart/diagram per slide maximum
- Use the accent teal for emphasis, semantic colors for AESA results only

---

## 7. Co-branding

### DTU affiliation
MApper is developed at DTU (Technical University of Denmark). In academic contexts:
- Include DTU logo alongside MApper logo
- Credit: "Developed at DTU Wind and Energy Systems / DTU Centre for Absolute Sustainability"
- The DTU logo is never modified or recolored

### Open-source identity
When public:
- GitHub presence with consistent branding (README banner, social preview image)
- License badge in README
- JOSS paper badge after publication

---

## 8. Asset Checklist for Design Team

Please deliver:

| Asset | Sizes | Format | Notes |
|-------|-------|--------|-------|
| App icon | 1024, 512, 256, 128, 64, 32, 16 px | PNG + SVG source | Must work on dark and light backgrounds |
| macOS .icns | Standard sizes | .icns | For Tauri packaging |
| Windows .ico | 256, 48, 32, 16 px | .ico | For Tauri packaging |
| Favicon | 32×32, 16×16 | .ico + .png | |
| Apple touch icon | 180×180 | .png | |
| PWA icons | 192×192, 512×512 | .png | |
| Social profile | 1200×1200 | .png | For GitHub, LinkedIn, Twitter |
| OG image | 1200×630 | .png | For link previews, include tagline |
| Wordmark (horizontal) | SVG + PNG at 2x | .svg + .png | "MApper" with teal MA |
| Wordmark (stacked) | SVG + PNG at 2x | .svg + .png | Icon above, "MApper" below |
| Monochrome variants | All above | .svg + .png | White-on-dark and dark-on-white |

---

## 9. Do's and Don'ts

### Do
- Use the dark palette as the primary brand context
- Keep the teal accent as the dominant brand color
- Show the product in context (screenshots with real data)
- Maintain scientific credibility in all communications
- Reference the methodology (MAp) alongside the software (MApper)

### Don't
- Use the AESA zone colors (green/amber/red) as brand colors
- Apply the logo on busy or colorful backgrounds
- Use gradients, shadows, or 3D effects on the icon
- Write "MFA" anywhere — use "DSM/MFA" or "Dynamic Stock Modeling"
- Use the word "AI" to describe MApper (it's computational, not AI)
- Add decorative leaves, globes, or recycling symbols to the brand
