"""Permite ``python -m mlsas`` cuando el comando ``mlsas`` no está en el PATH."""

from .cli import principal

if __name__ == "__main__":
    raise SystemExit(principal())
