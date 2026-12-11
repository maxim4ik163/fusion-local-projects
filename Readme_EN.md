# Local Projects — offline project manager for Autodesk Fusion

**Русская версия → [README.md](README.md)**

Version **1.2.1** · Tested with Fusion **2703.1.20** (Windows) ·
[Download](https://github.com/FractalBubble/fusion-local-projects/releases/latest)

This fork adds features that may not be present in the upstream release archive linked above. To install this version, download this repository's `main` branch and use its `LocalProjects` folder.

An add-in for Autodesk Fusion 360 that replaces the cloud hub with a plain folder
on disk. Built for offline, air-gapped and portable setups: create, open and save
`.f3d` locally, export `.stl` for FDM, keep versions with forks and ZIP backups.

![Local Projects palette](docs/screenshot_en.png)

## Features

- Local `.f3d` save/export (optional `.stl` for FDM and `.stp` for CAD exchange), no Autodesk cloud required.
- **Save**, **Save as…**, and native **f3d** binding; **Ctrl+S** always saves
  locally, without cloud dialogs.
- Recursive project tree; every file (F3D/STL/STEP) is shown on its own row.
- New project/folder, open by double-click, reveal in Explorer, rescan.
- **Fork**: `<name>_v2.f3d`, `_v3`… while the original stays untouched.
- **ZIP backup** of the project folder to `_backups`.
- **EN/RU** UI (English by default), independent of Fusion's locale.
- Portable relative paths: a relative projects root resolves from the portable
  Fusion folder.

## Requirements

- Autodesk Fusion 360 (tested with **2703.1.20**), Windows.
- Python is embedded in Fusion; nothing else to install.

## Installation

1. On this fork's GitHub page, select `main`, choose **Code → Download ZIP**, and unpack the archive.
2. Close Fusion.
3. Copy the `LocalProjects` folder into the add-ins folder:
   - portable build:  
     `<FusionPortable>\PortableData\Roaming\Autodesk\Autodesk Fusion 360\API\AddIns\`
   - regular install:  
     `%APPDATA%\Autodesk\Autodesk Fusion 360\API\AddIns\`
4. Start Fusion. The add-in runs on startup (`runOnStartup: true`), creates an
   empty local design instead of the cloud Home page and opens the palette.
5. If the palette does not appear: `Tools → Scripts and Add-Ins → Add-Ins →
   Local Projects → Run`.

Launcher button: **SOLID → LOCAL** at the end of the ribbon; the same button is
duplicated at the end of **UTILITIES**. Fusion API does not expose the
quick-access toolbar, so the button lives in the ribbon.

## Saving

| Button | Action |
| --- | --- |
| **Save** | Writes `.f3d` to the current project path; also `.stl` and/or `.stp` if enabled. |
| **Ctrl+S** | Same as Save: writes `.f3d` (+ STL/STEP) to the current path instantly, no dialogs. The add-in intercepts the key itself, because Fusion's own Save opens the cloud dialog offline. |
| **Save as…** | Sets folder/name, renames the document, writes `.f3d` (+ STL). |
| **f3d** | Native Fusion save to the known project path and binding of the document — for Fusion's autosave, recovery and normal workflows. |
| **Export STL** | Separate STL export next to the `.f3d`. |

Notes:

- **Ctrl+S** works while a Fusion window is active (including when the palette has
  focus). In other applications the shortcut stays normal.
- After Ctrl+S Fusion may keep the asterisk in the title: the local export is
  invisible to Fusion, but the file is already written. The **f3d** button (native
  save) clears it.
- Fusion does not report which file its native dialog saved to, so the add-in
  pre-fills the known project path; no manual file selection is needed. To target a
  different file: **Save as…** first, then **f3d**.

## Projects and extras

- The project tree shows folders and files; double-click an F3D to open it.
- **Show empty folders** reveals folders without supported files, so they can be selected as destinations for new projects. It is off by default and refreshes the tree immediately.
- **Collapse folders / Expand folders** controls all first-level folders. The selected mode persists between launches; nested folders are controlled separately.
- **New project** creates a document and an `.f3d` in the selected folder.
- **Fork** keeps the previous version; **ZIP backup** stores the whole project
  folder in `<projects root>\_backups`.
- Two checkboxes in the side panel — **STL next to F3D** and **STEP (.stp) next to
  F3D** — enable extra export on every save: the Save button, intercepted Ctrl+S,
  Save as… and fork. They are independent; a failed export does not cancel the
  `.f3d` save and is reported in the status bar.
- Settings live in `settings.json` next to the installed add-in; see
  `settings.example.json`.

## Compatibility and limitations

- Written against the public Fusion API; tested with Fusion 2703.1.20 on Windows.
- An `.f3d` created by a newer Fusion version may not open in older builds; use
  STEP/STL for exchange.
- Fusion's Data/hub API is not used; offline it blocks the main thread for
  minutes.
- Do not rely on Fusion autosave/recovery; save explicitly (buttons, fork, ZIP).

## Disclaimer

Not affiliated with Autodesk. Autodesk and Fusion are trademarks of Autodesk,
Inc. No Autodesk code or assets are included (all icons are original). Use at your
own risk; make sure your use complies with your Fusion license.

## Files in this repository

- `LocalProjects/` — the add-in (manifest, Python, palette, icons)
- `README.md` — this manual (RU)
- `Readme_EN.md` — English version (EN)
- `LICENSE` — MIT
- `settings.example.json` — settings example
- `docs/screenshot_ru.png`, `docs/screenshot_en.png` — palette previews

## License

MIT — see [LICENSE](LICENSE).
