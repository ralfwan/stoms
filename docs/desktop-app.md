# Standalone Desktop App

STOMS is available as a zero-CLI, double-clickable desktop application for
**Windows**, **macOS**, and **Linux**. It wraps the STOMS viewer in a native
desktop window backed by a strictly local server on `127.0.0.1:0` — your
structures never leave your computer.

## Lite vs. Full downloads

Each GitHub Release publishes two variants per operating system:

| Variant | Filename pattern | Bundled features | Best for |
| --- | --- | --- | --- |
| **Lite** (Standard) | `stoms-*` | Core structure viewer (`ase`, `numpy`) + space-group symmetry (`spglib`) + embedded `uv` | Smaller download; activate `orbitals`, `phonopy`, or `smiles` on demand from the **Features** menu |
| **Full** | `stoms-full-*` | Everything in Lite **plus** molecular orbitals (`scikit-image`), phonons (`phonopy`, `pyyaml`, `seekpath`), and SMILES (`rdkit`) | 100% offline machines, teaching labs, or users who want every feature immediately built-in |

Packages per platform:

- **Windows (x64):** portable `.zip` and user-level `.exe` installer
- **macOS (arm64 & x64):** `.dmg` disk image (`STOMS.app`)
- **Linux (x64):** `.AppImage` (make executable with `chmod +x stoms-linux-x64.AppImage`)

## Opening structures

- **Empty start (double-click the app):** opens the drag-and-drop landing screen where you can drop `.xyz`, `.extxyz`, `.cif`, `POSCAR`, `.molden`, `.cube`, `.gbw`, `phonopy_params.yaml`, `.smi`, `.traj`, or `.ledger` files directly onto the window, or click **From SMILES…** to generate a 3D molecule from a SMILES string.
- **OS "Open With" / drag onto app icon:** right-click a structure file and choose **Open With → STOMS**, or drag one or more files onto the STOMS app icon to open them directly.
- **Native File menu:** use **File → Open File…** or **File → From SMILES…** inside the window to load additional files or SMILES structures into the current session.
- **From a terminal (optional):** if STOMS is installed in Python with the desktop extra (`pip install "stoms[desktop]"`), run:

```bash
stoms app                       # empty drop-zone
stoms app structure.cif         # open one file directly
stoms app frame1.xyz frame2.xyz # open multiple files together
```

## Activating optional features (Lite build)

In the **Lite** build, molecular orbitals, phonopy, and SMILES (RDKit) support can be activated
once from the native **Features** menu:

1. Open **Features → Activate Molecular orbitals…**, **Features → Activate Phonons (phonopy)…**, or **Features → Activate SMILES (RDKit)…**.
2. STOMS uses its embedded `uv` binary to install the required packages into a per-user directory scoped to the app's Python version:
   - **Windows:** `%LOCALAPPDATA%\stoms\plugins\py<major>.<minor>\`
   - **macOS:** `~/Library/Application Support/stoms/plugins/py<major>.<minor>/`
   - **Linux:** `${XDG_DATA_HOME:-~/.local/share}/stoms/plugins/py<major>.<minor>/`
3. Once activated, plugins persist across restarts and work completely offline. You can update or remove them anytime from the same **Features** menu.

In the **Full** build, all three features are already bundled and appear as
**Built-in**.

## First-run guide (unsigned builds)

STOMS desktop releases are built in GitHub Actions without paid Apple or
Microsoft code-signing certificates. On the very first launch, your OS will ask
you to confirm that you want to open an unsigned app.

### Windows SmartScreen

1. Click **More info** on the *"Windows protected your PC"* prompt.
2. Click **Run anyway**. Future launches open directly without the warning.

![Windows SmartScreen first-run guide](assets/windows-smartscreen-guide.svg)

### macOS Gatekeeper

1. Copy `STOMS.app` from the `.dmg` into **Applications**.
2. Right-click (or Control-click) `STOMS.app` and select **Open**, then confirm **Open** in the dialog.
   - On macOS Sequoia (15) and later, if the dialog only offers **Done**, open **System Settings → Privacy & Security**, scroll to **Security**, and click **Open Anyway** next to `STOMS.app`.

![macOS Gatekeeper first-run guide](assets/macos-gatekeeper-guide.svg)

## Running from source & local builds (developers)

On **Windows** and **macOS**, `pywebview` pulls in its native OS backend
automatically when you install `stoms[desktop]`.

On **Linux**, `pywebview` requires either **Qt** or **GTK / WebKitGTK** Python
bindings in the environment:

- **Option A — Qt (pure pip wheels, no `apt` packages needed, larger bundle):**

  *(Note: `PyQt6` is GPL-3.0; for redistributable non-GPL bundles use Option B with `PyGObject` or `PySide6`, both LGPL.)*

  ```bash
  # Run directly from source
  uv run --extra desktop --with qtpy --with PyQt6 --with PyQt6-WebEngine stoms app

  # Build a local Linux bundle with PyInstaller
  STOMS_DESKTOP_VARIANT=lite uv run --extra desktop --extra symmetry \
    --with pyinstaller --with qtpy --with PyQt6 --with PyQt6-WebEngine \
    pyinstaller packaging/desktop/stoms.spec
  ```

- **Option B — GTK / WebKitGTK (smaller bundle, matches the CI `.AppImage`):**

  Install the system GTK/WebKitGTK development libraries first (Ubuntu/Debian):

  ```bash
  sudo apt-get install -y \
    libgirepository1.0-dev libgirepository-2.0-dev libcairo2-dev pkg-config \
    gir1.2-gtk-3.0 gir1.2-webkit2-4.1
  ```

  Then run from source or build with `PyGObject`:

  ```bash
  # Run directly from source
  uv run --extra desktop --with PyGObject stoms app

  # Build a local Linux bundle with PyInstaller
  STOMS_DESKTOP_VARIANT=lite uv run --extra desktop --extra symmetry \
    --with pyinstaller --with PyGObject \
    pyinstaller packaging/desktop/stoms.spec
  ```

> **Note:** PyInstaller builds are always native to the OS and CPU architecture
> you run it on (a Linux build only runs on Linux). To produce Windows
> (`.zip`/`.exe`), macOS (`.dmg` arm64/x64), and Linux (`.AppImage`) artifacts
> together, run the **Build standalone desktop app** workflow in GitHub Actions
> (`.github/workflows/desktop-release.yml`).
