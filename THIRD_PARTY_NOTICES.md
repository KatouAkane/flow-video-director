# Third-Party & Motion-Pack License Notices

The Flow Video Director plugin, Python production pipeline, and Studio Web Board are licensed under the **PolyForm Noncommercial License 1.0.0** (see [LICENSE](./LICENSE)).

To ensure user-rendered motion cards and exported videos remain unencumbered for creators, bundled self-contained HTML/CSS/JS motion packs and external dependencies maintain clean-room separation:

1. **Offline Code Motion Packs (`skills/flow-director/packs/pack_01_tvc_macro`, `pack_02_product_launch`, `pack_03_narrative_cinema`)**: Each pack includes its own standalone `MIT` license (`pack_*/LICENSE`) covering the motion card template assets rendered into user video outputs.
2. **Python & Node.js Build/Runtime Dependencies**: Permissively licensed (`MIT` / `BSD-3-Clause` / `HPND`) libraries including `Pillow`, `NumPy`, `esbuild`, and `typescript`.
3. **Optional External Media Binaries**: Portable `FFmpeg` (invoked as a separate CLI process via `setup_tools.ps1` / system `PATH`) and `realesrgan-ncnn-vulkan` (`MIT`).
