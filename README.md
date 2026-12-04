<div align="center">

# CrossoverBlocker

**Familiar effects. Your favorite skins.**

Keep crossover and epic skins while using familiar base-legend attack visuals in Brawlhalla.

[**Download for Windows**](https://github.com/realMiksy/CrossoverBlocker/releases/latest/download/CrossoverBlocker.exe) · [Website](https://realmiksy.github.io/CrossoverBlocker/) · [Installation guide](INSTALL.md) · [Releases](https://github.com/realMiksy/CrossoverBlocker/releases)

![Brawlhalla marketing artwork featuring its legends](docs/assets/brawlhalla-hero.jpg)

**Windows 64-bit · Steam auto-detection · Portable EXE · No Python installation**

</div>

## Keep the skin. Simplify the effects.

CrossoverBlocker replaces custom attack animations and effects with their base-legend equivalents. **It keeps your skin, weapon artwork, and sounds.** It does not disable skins or unlock cosmetics.

The v0.4 mapping covers **93 crossover entries** and **34 epic or special-skin entries**, including styles that share assets. Ordinary shared hit effects and base animations are protected. Per-skin details are available through **Coverage report** in the app.

![CrossoverBlocker control panel showing independent signature, performance, and restore controls](docs/assets/app-screenshot.png)

## Get started

1. [Download CrossoverBlocker.exe](https://github.com/realMiksy/CrossoverBlocker/releases/latest/download/CrossoverBlocker.exe).
2. Close Brawlhalla, then open the downloaded app. Your Steam installation is detected automatically.
3. Choose the skins to change and click **Use default effects**.
4. Start Brawlhalla again.

There is no installer and no Python setup. See [INSTALL.md](INSTALL.md) for recovery steps and troubleshooting.

## Separate controls for each change

| Control | What it does |
| --- | --- |
| **Use default effects** | Normalizes the selected crossover and epic-skin attack visuals while keeping skin and weapon artwork. |
| **Restore signature effects** | Restores signature assets without changing the performance preset. |
| **Apply performance visuals** | Removes selected decorative map animations independently of signature settings. |
| **Restore performance visuals** | Brings back decorative scenery without changing signature settings. |
| **Restore everything** | Recovers the backed-up originals for both presets. |

### Optional performance visuals

The scenery preset removes **129 decorative animation loops**, representing **34,712 stored animation frames**, such as ambient birds, smoke, lights, and particles. Platforms and hazard-warning animations are preserved.

This changes animation assets rather than launch options. It reduces decorative work, but **FPS and input-latency improvements have not been benchmarked** and will depend on your PC. Signature changes do not require this preset.

## Recovery is built in

Original files are backed up and checked by checksum before switching. The app requires Brawlhalla to be closed and refuses to overwrite assets it no longer recognizes.

To return to your original setup, close Brawlhalla and click **Restore everything**. Backups are stored at:

```text
%LOCALAPPDATA%\BrawlhallaSignatureAssets\<installation-id>\original\
```

Restore before a game update when possible. If an update changes the files while a patch is installed, Steam's **Verify integrity of game files** can recover the current official assets. Details are in the [installation and recovery guide](INSTALL.md#restore-the-original-files).

## About the current build

- **v0.4 fixes the v0.3 blue/glass-like hit-flash bug** by restoring and protecting six shared vanilla hit effects.
- Signature and performance presets have independent apply and restore actions.
- Base-game graphics and animation targets are protected. Game data archives are not edited.
- Some effects are shared between moves. These can use one base variant, and combined layers can differ in overlap. The coverage report lists such cases.
- This remains experimental; every skin, move, color, stance, and match mode has not been exhaustively checked in-game.

## Project and artwork

CrossoverBlocker is a community project. Brawlhalla and its marketing artwork belong to Blue Mammoth Games / Ubisoft; this project is not affiliated with or endorsed by them. Marketing imagery is sourced from the [official Steam CDN](https://shared.steamstatic.com/store_item_assets/steam/apps/291550/library_hero.jpg).

The app loads its game artwork from the local installation or Steam cache. Release downloads do not bundle game-data archives. Third-party format references retain their accompanying license notices.
