"""Preview the orb without running Jarvis:
    uv run python -m jarvis.ui              your chosen style (ui.orb_style)
    uv run python -m jarvis.ui --compare    all three side by side
"""

import sys

from jarvis.ui.app import main

main(["--compare"] if "--compare" in sys.argv[1:] else ["--preview"])
