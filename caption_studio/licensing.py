"""Trial and registration (SI Licenses on streamingidiot.com).

One shared LicenseManager for the window and the command line. The product slug and public key
match the product set up in WordPress; changing either makes every issued code stop working.
"""
from __future__ import annotations

from .silicense import LicenseManager

LIC = LicenseManager(
    "si-caption-studio", "/vIubaSf4s5Ub2XtUTgae/lWdjx2ADPvCinX6z5yCRg=", vendor="StreamingIdiot",
    server_url="https://streamingidiot.com/", buy_url="https://streamingidiot.com/register-your-software/",
    buy_label="Registration page", trial_days=30, tiers={1: "Standard", 2: "Pro"})
