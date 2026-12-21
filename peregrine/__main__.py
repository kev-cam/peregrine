"""Allow running as `python -m peregrine`."""

import sys

from .cli import main

sys.exit(main())
