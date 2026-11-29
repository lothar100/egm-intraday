"""Pack the fixed combined Explorer and Detail demo from a trusted checkout."""
import sys

sys.dont_write_bytecode = True
from omarchy_paced_stream import CapsuleProfile
from package_omarchy_demo import main


if __name__ == "__main__":
    sys.exit(main(profile=CapsuleProfile.JOINT))
