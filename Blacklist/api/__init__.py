"""Web layer over the namematch engine.

The engine in ../namematch is unchanged and remains usable from the CLI. This
package wraps it: identity, roles, uploads with attribution, and an audit
trail. It calls namematch.pipeline rather than reimplementing any scoring.
"""

__all__ = ["__version__"]

__version__ = "0.2.0"
