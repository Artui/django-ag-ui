from __future__ import annotations

SECRET_KEY = "test"
DEBUG = False
ALLOWED_HOSTS = ["*"]
USE_TZ = True

INSTALLED_APPS = [
    "django.contrib.contenttypes",
    "django.contrib.auth",
    # Opt-in reference store app — exercises the shipped model + migration.
    "django_spec_agents.contrib.store",
    # `docs/named-agents.md` imports from it, and `make docs-check` runs on these settings.
    "django_spec_agents.contrib.agent_users",
    "tests.skillapp",
    "tests.routineapp",
    "tests.connectorapp",
    "tests.widgetapp",
    "tests.agentapp",
]

DATABASES = {
    "default": {
        "ENGINE": "django.db.backends.sqlite3",
        "NAME": ":memory:",
    }
}

# In-memory file storage so the reference attachment store's FileField never
# touches disk during tests (unique UUID names keep entries from colliding).
STORAGES = {
    "default": {"BACKEND": "django.core.files.storage.InMemoryStorage"},
}

MIDDLEWARE: list[str] = []

CACHES = {
    "default": {
        "BACKEND": "django.core.cache.backends.locmem.LocMemCache",
    }
}

DEFAULT_AUTO_FIELD = "django.db.models.AutoField"
