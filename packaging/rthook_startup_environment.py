"""First custom runtime hook in both frozen executables."""
from utils.startup_environment import scrub_startup_environment

scrub_startup_environment()
