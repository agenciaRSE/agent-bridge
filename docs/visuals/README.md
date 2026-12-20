# README artwork

[Back to Puente](../../README.md) · [Guía en español](../../README.md#espanol)

The English and Spanish guides share [one cover](../assets/puente.webp). Each language has two short animations, two matching stills, and three diagrams. All media lives in [docs/assets](../assets/). The images contain fictional examples. The renderer never reads a Puente mailbox.

## Rebuild the diagrams and animations

The optional [renderer](render.mjs) uses Node.js. The Python application has no JavaScript build step. From the repository root, run these commands to regenerate the PNGs and GIFs.

```sh
cd docs/visuals
npm install --prefix . --ignore-scripts --no-save --package-lock=false @resvg/resvg-wasm@2.6.2 @fontsource/inter@5.3.2 @fontsource/dm-mono@5.3.1 opentype.js@1.3.4 gifenc@1.0.3
node render.mjs
```

The renderer lays out type with Inter and DM Mono, draws each scene as SVG, and rasterizes it with resvg. Each GIF uses one palette across four steps. Unchanged pixels in later frames are transparent, so the file only needs to encode changes. The matching PNG shows all four steps together.

| Files | What to keep in sync |
| --- | --- |
| `messages-*.gif` and `messages-*.png` | The recipient reads 42, sends reply 43, and acknowledges 42. Each delivery needs its own acknowledgment. |
| `files-*.gif` and `files-*.png` | The second agent gets `BUSY` and successfully retries after the first releases its reservation. |
| `scopes-*.png` | One database, two project paths, and an explicit room shared across repositories. |
| `broadcast-*.png` | A separate example with message 42 sent to two recipients. Only one has acknowledged it. |
| `interfaces-*.png` | Three local access methods using the same SQLite database. |

When changing a scenario, edit both languages in the renderer and check the matching descriptions and alt text in the root README. Review the first and last frame of each step, the reduced-motion version, and the Spanish disclosure at narrow and wide viewport sizes. Keep the two existing Mermaid diagrams in each guide editable in Markdown.

## Cover illustration

Generated with the built-in OpenAI image generation tool and encoded as WebP at the original 2172 × 724 resolution. The renderer leaves the cover unchanged.

<details>
<summary>Original image prompt</summary>

Create a very wide 3:1 panoramic editorial illustration for the top of Puente's technical README. Communicate one idea instantly: two independent terminal sessions on the same local computer exchange small messages over a bridge. A finely made miniature diorama on a clean dark warm charcoal (#2b2622) studio surface. On the left and right sit two beautifully detailed compact retro-futuristic cream desktop terminals, facing slightly inward with both dark screens clearly visible. Each shows just a large crisp luminous `>_` terminal prompt. The left has tangerine-orange accents and the right has seafoam-teal accents. Between them is a low, elegant ivory arched bridge spanning a small gap in their shared graphite plinth. Above the bridge two small folded envelopes travel in opposite directions, one orange, one teal, with short, fine dotted trails suggesting motion. Brightly legible silhouettes. Wide symmetrical left-to-right composition viewed from slightly above, subtle isometric perspective, matte injection-molded surfaces, model-maker precision, soft studio shadows, restrained warm rim light. Fill the frame horizontally. Keep both terminals, the bridge, and the envelopes fully in frame with air around the edges. No words or letters apart from the two `>_` prompts, no title, no logos, no watermark, no characters, no cloud or internet, no busy setting, no decorative border.

</details>
