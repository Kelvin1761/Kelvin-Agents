---
name: hk-racing-3d-blender-threejs
description: 3D asset production and WebGL racecourse engineering workflow for the HK Horse Racing Game (`horserace_game_developers` + `game-development`). Covers headless Blender (`bpy`) modeling/rigging/baking/glTF export, Three.js WebGL racecourse rendering, Colab GPU render offloading, and Google AI Pro Flow media credits.
---

# HK Racing 3D Pipeline: Blender (`bpy`) + Three.js + Colab + Flow

Use alongside `horserace_game_developers` and `game-development` (`3d-games`, `web-games`, `game-art`, `game-audio`) when building 3D visuals, horses, jockeys, racecourses (Sha Tin / Happy Valley), or media assets for the HK horse racing game.

## 1. Blender (`bpy`) Headless Asset Pipeline
- **Scripted reproducibility**: Author procedural geometry, UV unwrapping, PBR material nodes, and animation setups in Python `bpy` scripts (`blender --background --python build_asset.py`) so Codex Terra (`3d` role) or Claude can iterate reproducibly.
- **Horse & Jockey Rigging**:
  - Separate reusable skeletal rig (`Armature`) from mesh skins so different horse coat textures and **HKJC jockey silk patterns** swap via material/texture instances without duplicating geometry.
  - Author clean looping NLA actions (`idle_gate`, `walk`, `canter`, `gallop_cruise`, `gallop_sprint`, `photo_finish_stretch`) with root motion normalized on the forward axis (`-Y` or `+Z` documented consistently).
- **glTF 2.0 (`.glb`) Export Standards**:
  - Target real-time triangle budgets: Hero horse + jockey `< 18k tris` (LOD0), mid-field `< 8k tris` (LOD1), far/crowd billboard `< 2k tris`.
  - Apply transforms (`Ctrl+A`), pack or bake PBR textures (`Albedo`, `Roughness/Metallic`, `Normal`) at `1024x1024` (or `512x512` for silks/props), and export with **Draco mesh compression** + KTX2/BasisU where supported.
- **Offload Heavy Renders & Bakes to Colab GPU**:
  - Do NOT burn local 8 GB M1 RAM/CPU on Cycles lightmap baking, turntable previews, or sprite-sheet rendering.
  - Package the `.blend` / `bpy` build script and run it headless on Colab T4/L4 via `colab run --gpu T4` (see `colab-operator` skill), downloading only the resulting `.glb` / baked `.png` textures back to the repo.

## 2. Three.js WebGL Racecourse Engine
- **Track Geometry (`CatmullRomCurve3`)**:
  - Model Sha Tin (wide turf + AWT inner track, long 430m home straight) and Happy Valley (tight city-backdrop circuit with sloped turns) using closed `CatmullRomCurve3` splines parameterized by arc-length (`getPointAt(u)`, `getTangentAt(u)`).
  - Drive horse positions via normalized race progress `u` + lateral rail offset `lane` (`1..14`), banking slightly on bends.
- **60 FPS Rendering Budgets (Desktop & Mobile)**:
  - Use `THREE.InstancedMesh` for running rails, furlong markers, turf tufts, stadium seats, and night floodlight towers (keep total draw calls `< 80` during a 14-horse race).
  - Clone rigged `.glb` horses using `SkeletonUtils.clone()`, drive animation speed proportionally to instantaneous stride velocity via `AnimationMixer` `timeScale`.
  - Use baked/fake ambient occlusion on the turf + 1 directional shadow-casting light (cascaded or tight frustum following the lead pack) to avoid mobile GPU stalls.
- **Broadcast & Interactive Camera Rigs**:
  - `BroadcastTrackCam`: side-on tracking dolly with subtle FOV compression in the final 200m.
  - `RailChaseCam`: low-angle dynamic follow cam behind selected horse.
  - `PhotoFinishCam`: locked orthographic/narrow-FOV camera on the winning post with slow-motion time-dilation trigger.

## 3. Leveraging Google AI Pro `Flow` (1,000 Credits/Mo), Image API & Audio
- Use Kelvin's **1,000 monthly Google Flow credits** (included in Google AI Pro) for:
  - HK night-racing stadium skyline concept art, atmospheric skyboxes, and promotional key visuals.
  - Reference sheets & tileable textures for jockey silks, turf wear patterns, and UI loading banners.
  - Race-day ambient audio, starting-gate bell/crowd roar SFX, and short promotional video teasers.
- Use `.agents/skills/horserace_game_developers/scripts/gemini_game_asset.py` (installed dormant, shared AUD $12/mo hard cap) for Flow prompt templates (`flow-prompt`) or automated PNG texture/icon generation (`generate-image --model gemini-3-pro-image`).
- Keep raw generated media/working files small or archived on external storage; commit only optimized web assets (`< 2 MB` per asset bundle) to the game repo.
