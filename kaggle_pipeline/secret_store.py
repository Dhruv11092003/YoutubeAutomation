"""Read secrets without ever printing them.

Lookup order for each name:
  1. Kaggle notebook secrets (kaggle_secrets.UserSecretsClient), when running on Kaggle.
  2. Environment variables (GitHub Actions, local shells).
  3. A JSON file from the private Kaggle dataset (FACTORY_SECRETS_FILE or
     /kaggle/input/<dataset>/factory_secrets.json). Secrets attached in the Kaggle editor
     are not carried over by `kaggle kernels push`, so the weekly trigger can refresh this
     private dataset from GitHub secrets instead (see docs/CONTENT_FACTORY.md).
"""
from __future__ import annotations

import glob
import json
import os
from functools import lru_cache

KAGGLE_INPUT = "/kaggle/input"


class MissingSecret(RuntimeError):
    pass


@lru_cache(maxsize=1)
def _file_secrets() -> dict[str, str]:
    candidates = []
    if os.environ.get("FACTORY_SECRETS_FILE"):
        candidates.append(os.environ["FACTORY_SECRETS_FILE"])
    candidates += sorted(glob.glob(os.path.join(KAGGLE_INPUT, "*", "factory_secrets.json")))
    candidates += sorted(glob.glob(os.path.join(KAGGLE_INPUT, "datasets", "*", "*", "factory_secrets.json")))
    for path in candidates:
        try:
            with open(path, encoding="utf-8") as fh:
                data = json.load(fh)
            if isinstance(data, dict):
                return {k: v if isinstance(v, str) else json.dumps(v) for k, v in data.items() if v}
        except (OSError, ValueError):
            continue
    return {}


@lru_cache(maxsize=1)
def _kaggle_client():
    if not os.path.isdir(KAGGLE_INPUT) and not os.environ.get("KAGGLE_KERNEL_RUN_TYPE"):
        return None
    try:
        from kaggle_secrets import UserSecretsClient  # type: ignore
        return UserSecretsClient()
    except Exception:
        return None


def get(name: str, default: str | None = None) -> str | None:
    client = _kaggle_client()
    if client is not None:
        try:
            value = client.get_secret(name)
            if value:
                return value
        except Exception:
            pass
    value = os.environ.get(name)
    if value:
        return value
    value = _file_secrets().get(name)
    if value:
        return value
    return default


def require(name: str, *fallbacks: str) -> str:
    for key in (name, *fallbacks):
        value = get(key)
        if value:
            return value
    names = ", ".join((name, *fallbacks))
    raise MissingSecret(
        f"Secret {names} is not set. On Kaggle add it under Add-ons > Secrets for this notebook, "
        f"or enable the private secrets dataset (docs/CONTENT_FACTORY.md, 'Kaggle secrets'). "
        f"On GitHub add it under Settings > Secrets and variables > Actions."
    )


def present(*names: str) -> dict[str, bool]:
    """Which secrets are set (for logs: names only, never values)."""
    return {n: bool(get(n)) for n in names}


def export_to_env(*names: str) -> None:
    """Copy selected secrets into os.environ for child processes (e.g. the Claude CLI)."""
    for n in names:
        v = get(n)
        if v and not os.environ.get(n):
            os.environ[n] = v
