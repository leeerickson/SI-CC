"""Write the still start-up picture the packaged program shows while it unpacks."""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from PySide6.QtWidgets import QApplication

from caption_studio import __version__, splash, theme

app = QApplication(sys.argv)
theme.load_fonts()
splash.save_still(sys.argv[1], __version__)
