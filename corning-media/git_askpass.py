#!/usr/bin/env python3
"""Provide optional read-only GitHub credentials to Git without logging them."""

import os
import sys

if len(sys.argv) > 1 and "username" in sys.argv[1].lower():
    print("x-access-token")
else:
    print(os.environ.get("GITHUB_TOKEN", ""))
