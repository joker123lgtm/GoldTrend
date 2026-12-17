"""Capture today's evidence independently of network availability."""
from pathlib import Path
import subprocess
import sys
from audit_store import main

if __name__ == '__main__':
    main()  # Persist the existing paper plans even if remote feeds are offline.
    subprocess.run([sys.executable, '-B', str(Path(__file__).with_name('collect_audit.py')),
                    '--recent'], check=True)
    main()
