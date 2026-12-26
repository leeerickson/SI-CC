"""Build the .ico for the executable and installer from the SI emblem art in icons/.

16-48 px use the simple taskbar art (no streaks or tilt), larger sizes the full emblem."""
import os
import sys

from PIL import Image

root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
out = sys.argv[1]
sizes = (16, 20, 24, 32, 40, 48, 64, 128, 256)
ims = [Image.open(os.path.join(root, "icons", f"emblem-{s}.png")).convert("RGBA") for s in sizes]
ims[-1].save(out, format="ICO", sizes=[(s, s) for s in sizes], append_images=ims[:-1])
print("icon:", out)
