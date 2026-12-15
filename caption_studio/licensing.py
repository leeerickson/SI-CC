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


# Registration is switched off while the app is being tested: no trial clock, no registration window,
# and every feature is unlocked. Set this back to True to bring the trial and the editions back.
ENABLED = False

PRO_FEATURES = "the batch queue and watch folder, the command line, and translation into other languages"


def edition() -> str:
    """'pro', 'standard', 'trial' (everything unlocked) or 'none' (trial over, not registered)."""
    if not ENABLED:
        return "pro"
    st = LIC.status()
    if st.licensed:
        return "pro" if st.tier >= 2 else "standard"
    return "trial" if st.state == "trial" else "none"


def is_pro() -> bool:
    return edition() in ("pro", "trial")
