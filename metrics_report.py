#!/usr/bin/env python3
import json
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT))
import server

def main():
    data = server.metrics_summary()
    print(json.dumps(data, indent=2))

if __name__ == "__main__":
    main()