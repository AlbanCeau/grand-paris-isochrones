"""Offline public-transport isochrones for Île-de-France."""

from .config import setup_java

# Configure Java before anything imports r5py.
setup_java()
