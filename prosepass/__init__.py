"""prosepass: rewrite Markdown prose against rules.yaml and Vale."""

from importlib.metadata import PackageNotFoundError, version

try:
    __version__ = version("prosepass")
except PackageNotFoundError:  # a checkout that was never installed
    __version__ = "0.0.0"
