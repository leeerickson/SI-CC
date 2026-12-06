"""Launcher for SI Caption Studio (double-click, or drop a video onto it)."""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from caption_studio.app import main

main()
