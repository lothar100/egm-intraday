"""Pack both fixed offline UI demos into one pinned portable capsule from a trusted checkout."""

import sys

sys.dont_write_bytecode = True
from package_omarchy_demo import main


if __name__ == "__main__":
    sys.exit(main(suite=True))
