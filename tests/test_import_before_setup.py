from __future__ import annotations

import subprocess
import sys

_IMPORT = """
from django.conf import settings
settings.configure(INSTALLED_APPS=["django.contrib.contenttypes", "django.contrib.auth"])
import django_ag_ui
"""


def test_the_package_imports_before_the_app_registry_is_ready() -> None:
    """An app's ``apps.py`` may import the package, so nothing it loads may define a model."""
    done = subprocess.run([sys.executable, "-c", _IMPORT], capture_output=True, text=True)
    assert done.returncode == 0, done.stderr
