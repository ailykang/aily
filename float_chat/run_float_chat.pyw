# -*- coding: utf-8 -*-
"""Console-less launcher for Multi-AI Floating Chat Room."""
import sys
from pathlib import Path

BASE = Path(__file__).resolve().parent
if str(BASE) not in sys.path:
    sys.path.insert(0, str(BASE))

import app

if __name__ == '__main__':
    app.main()
