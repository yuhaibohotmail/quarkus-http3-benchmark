"""Compatibility entry point for existing benchmark commands."""
from pathlib import Path
from runpy import run_path

if __name__ == '__main__':
    run_path(str(Path(__file__).parent / 'patches/build-quic-send-batch.py'), run_name='__main__')
