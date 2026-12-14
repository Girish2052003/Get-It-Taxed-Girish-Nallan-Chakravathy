"""Install the same desktop entry for single-CPU and universal Debian packages."""
from pathlib import Path


ICON = Path(__file__).resolve().parents[2] / "branding/GetItTaxed.png"
SYSTEM_ICON = Path("usr/share/icons/hicolor/256x256/apps/org.getittaxed.png")
SYSTEM_ENTRY = Path("usr/share/applications/org.getittaxed.desktop")


def stage_shortcut(stage, *seeds):
    # This file is also part of app/ in each portable, where the normal
    # installer and signed update manifests bind its exact contents.
    image = ICON.read_bytes()
    if not seeds or any((seed / "app/GetItTaxed.png").read_bytes() != image for seed in seeds):
        raise ValueError("The Linux application icon does not match the installer.")
    target = stage / SYSTEM_ICON
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_bytes(image)
    desktop = stage / SYSTEM_ENTRY
    desktop.parent.mkdir(parents=True, exist_ok=True)
    desktop.write_text(
        "[Desktop Entry]\nType=Application\nName=Get It Taxed\n"
        "Comment=Check spreadsheets, forecast trends and run audits\n"
        "Exec=/usr/bin/get-it-taxed\nIcon=org.getittaxed\n"
        "Terminal=false\nCategories=Office;Finance;\n",
        encoding="utf-8",
    )
