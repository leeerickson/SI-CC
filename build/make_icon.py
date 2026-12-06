"""Render the app icon to an .ico file for the executable."""
import os
import sys

root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, root)

from PIL import Image
from PySide6.QtWidgets import QApplication

from caption_studio import theme

app = QApplication([])
theme.load_fonts()
out = sys.argv[1]
png = out + ".png"
theme.app_icon().pixmap(256, 256).save(png, "PNG")
Image.open(png).save(out, sizes=[(16, 16), (24, 24), (32, 32), (48, 48), (64, 64), (128, 128), (256, 256)])
os.remove(png)
print("icon:", out)
