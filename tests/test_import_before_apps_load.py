from __future__ import annotations

import subprocess
import sys

_IMPORT_FIRST = """
import django
from django.conf import settings

settings.configure(INSTALLED_APPS=["django.contrib.contenttypes", "django.contrib.auth"])
import django_ag_ui

django.setup()
assert django_ag_ui.AGUIServer and django_ag_ui.DjangoAGUIView
"""


def test_the_package_imports_before_django_has_loaded_its_apps() -> None:
    done = subprocess.run(
        [sys.executable, "-c", _IMPORT_FIRST], capture_output=True, text=True, check=False
    )

    assert done.returncode == 0, done.stderr
