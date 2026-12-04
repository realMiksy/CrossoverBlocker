# Install and recover CrossoverBlocker

## Requirements

- Windows 64-bit
- Brawlhalla installed through Steam
- Brawlhalla closed while applying or restoring a preset

The release is a portable application. It does not require Python or a separate installer.

## Download and apply

1. [Download the latest CrossoverBlocker.exe](https://github.com/realMiksy/CrossoverBlocker/releases/latest/download/CrossoverBlocker.exe).
2. Save it somewhere convenient, such as a dedicated folder in Downloads.
3. Close Brawlhalla and open **CrossoverBlocker.exe**.
4. Choose **Crossovers + epic / special skins**, one of the separate groups, or an individual skin.
5. Click **Use default effects** and wait for the success message.
6. Start Brawlhalla again.

Your Steam installation is detected automatically. Skins, weapon artwork, and sounds remain in place; the selected custom attack visuals use their base equivalents.

## Optional performance visuals

This preset is separate from the signature changes. It does not adjust Steam launch options or Windows settings.

1. Close Brawlhalla.
2. Click **Apply performance visuals**.
3. Wait for the success message, then restart Brawlhalla.

The preset removes selected ambient scenery animations, including birds, smoke, lights, and particles. Platforms and hazard-warning animations are kept. FPS and input-latency improvements have not been measured.

To undo only this preset, close Brawlhalla and click **Restore performance visuals**. Your signature settings stay as they are.

## Restore the original files

| What you want to recover | Button to use |
| --- | --- |
| Original crossover and epic-skin effects | **Restore signature effects** |
| Original decorative scenery | **Restore performance visuals** |
| Every file changed by either preset | **Restore everything** |

Always close Brawlhalla first. Wait for the verified success message, then restart the game.

Restore actions recover the files saved before CrossoverBlocker changed them. They do not remove unrelated mods or replace files outside the tool's backups.

### Backup location

```text
%LOCALAPPDATA%\BrawlhallaSignatureAssets\<installation-id>\original\
```

Keep this folder if you move or remove the app. Each original is verified by checksum. Earlier Enchantress-test backups are preserved when upgrading to v0.4.

## Upgrading from an older test build

1. Close Brawlhalla and the older toggle app.
2. Download and use **CrossoverBlocker.exe v0.4.0**.
3. Apply your chosen signature selection again.

v0.4 repairs v0.3's blue/glass-like effects on normal characters and protects the shared vanilla flashes. Use v0.4's controls for future changes and recovery; reopening v0.3 can reapply its old behavior.

## Game updates and troubleshooting

### The app says Brawlhalla is running

Exit the game fully, then try again. Signature and scenery changes take effect after a restart.

### A file changed outside the tool, or the game version changed

The app stops instead of overwriting an unknown file. This can happen after a game update or another mod changes the same assets.

For the current official files, open Steam and use:

**Library → Brawlhalla → Properties → Installed Files → Verify integrity of game files**

Steam verification can replace other mods too. Once the official files are restored, use a CrossoverBlocker build compatible with that game version.

### I still see a custom effect

Open **Coverage report** in the app. Some effects are shared between moves, and an individual mapping may preserve a shared asset to protect normal attacks. The report records these cases. Report the skin, weapon, move, and app version when describing a visual issue.

### I want to remove the app

Close Brawlhalla, click **Restore everything**, and wait for success. You can then remove the portable EXE. Keep the backup folder until you have confirmed the game looks normal.
