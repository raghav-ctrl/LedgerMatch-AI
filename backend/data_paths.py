"""Shared storage location; local development retains the original data directory."""
import os
from pathlib import Path

DEFAULT_DATA_DIR = Path(__file__).resolve().parent.parent / 'data'
DATA_DIR = Path(os.environ.get('LEDGERMATCH_DATA_DIR') or DEFAULT_DATA_DIR).resolve()
