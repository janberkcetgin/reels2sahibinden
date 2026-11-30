"""Copy the bot's settings from .env to an Azure Container App, without printing values.

    python scripts/azure_config.py --app <app> --resource-group <group> [--dry-run]

Only the names in NAMES are copied; blank ones are skipped. Secrets become
Container App secrets and reach the bot as `NAME=secretref:name`; the rest
are plain environment variables. A plain setting written blank in .env is
removed from the app (blank REEL_DOWNLOAD_SENDERS: video fetching off, "*": every
sender, demo only; blank
LLM_REASONING_EFFORT becomes the default "low" there). HOST and PORT are fixed.
Values go to `az` as arguments (briefly visible in the local process list)
and are never printed.
"""

import argparse
import re
import shutil
import subprocess
import sys
from collections.abc import Callable, Mapping, Sequence
from pathlib import Path

from dotenv import dotenv_values

ENV_FILE = Path(__file__).resolve().parent.parent / ".env"
SECRETS = ("OPENAI_COMPAT_API_KEY", "IG_ACCESS_TOKEN", "IG_VERIFY_TOKEN", "META_APP_SECRET")
PLAIN = (
    "LLM_PROVIDER",
    "LLM_MODEL",
    "LLM_REASONING_EFFORT",
    "OPENAI_COMPAT_BASE_URL",
    "MARKETPLACE",
    "REEL_DOWNLOAD_SENDERS",
)
FIXED = {"HOST": "0.0.0.0", "PORT": "8000"}
# az is a .cmd file on Windows; cmd.exe would interpret other characters.
SAFE_VALUE = re.compile(r"[A-Za-z0-9._:/,-]+", re.ASCII)
# "*" (every sender, demo) is allowed only here; cmd.exe does not expand it.
STAR_ALLOWED = ("REEL_DOWNLOAD_SENDERS",)
AZURE_NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9_-]{0,62}", re.ASCII)


class ConfigCopyError(Exception):
    pass


def collect(env: Mapping[str, str | None], names: Sequence[str]) -> dict[str, str]:
    """The non-blank values among `names`. Raises on unsafe values (without echoing them)."""
    values = {name: value.strip() for name in names if (value := env.get(name) or "").strip()}
    unsafe = [
        name
        for name, value in values.items()
        if not SAFE_VALUE.fullmatch(value) and not (name in STAR_ALLOWED and value == "*")
    ]
    if unsafe:
        raise ConfigCopyError("şu değerlerde özel karakter var, elle ayarla: " + ", ".join(unsafe))
    return values


def blank(env: Mapping[str, str | None], names: Sequence[str]) -> list[str]:
    """Names written in .env without a value."""
    return [name for name in names if name in env and not (env[name] or "").strip()]


def secret_name(name: str) -> str:
    return name.lower().replace("_", "-")


def commands(
    az: str,
    app: str,
    group: str,
    secrets: Mapping[str, str],
    plain: Mapping[str, str],
    remove: Sequence[str] = (),
) -> list[list[str]]:
    target = ["--name", app, "--resource-group", group]
    env = {name: f"secretref:{secret_name(name)}" for name in secrets} | dict(plain) | FIXED
    result = []
    if secrets:
        pairs = [f"{secret_name(name)}={value}" for name, value in secrets.items()]
        result.append([az, "containerapp", "secret", "set", *target, "--secrets", *pairs])
    pairs = [f"{name}={value}" for name, value in env.items()]
    update = [az, "containerapp", "update", *target, "--set-env-vars", *pairs]
    if remove:
        update += ["--remove-env-vars", *remove]
    result.append(update)
    return result


def run(
    app: str,
    group: str,
    env: Mapping[str, str | None],
    dry_run: bool,
    execute: Callable[[Sequence[str]], int],
    az: str | None,
) -> int:
    if not (AZURE_NAME.fullmatch(app) and AZURE_NAME.fullmatch(group)):
        print("Hata: geçersiz uygulama ya da kaynak grubu adı", file=sys.stderr)
        return 2
    try:
        secrets, plain = collect(env, SECRETS), collect(env, PLAIN)
    except ConfigCopyError as exc:
        print(f"Hata: {exc}", file=sys.stderr)
        return 2
    print("Sır olarak: " + (", ".join(secrets) or "-"))
    remove = blank(env, PLAIN)
    print("Düz: " + ", ".join([*plain, *FIXED]))
    if remove:
        print("Kaldırılacak (.env'de boş): " + ", ".join(remove))
    if dry_run:
        return 0
    if az is None:
        print("Hata: az (Azure CLI) bulunamadı", file=sys.stderr)
        return 2
    for args in commands(az, app, group, secrets, plain, remove):
        if code := execute(args):
            return code
    return 0


def _execute(args: Sequence[str]) -> int:
    # az echoes the app configuration back; keep it off the screen.
    done = subprocess.run(args, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    step = " ".join(args[1:4])
    if done.returncode == 0:
        print(f"{step}: tamam")
    else:
        # The output is hidden because it may contain values; az login / names are the usual cause.
        print(f"{step}: hata ({done.returncode}). 'az login' ve uygulama/grup adını kontrol et; "
              "sebep için komutu sırsız bir değerle elle dene.")
    return done.returncode


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=".env ayarlarını Azure Container App'e kopyalar.")
    parser.add_argument("--app", required=True)
    parser.add_argument("--resource-group", required=True)
    parser.add_argument("--dry-run", action="store_true", help="yalnızca adları göster")
    args = parser.parse_args(argv)
    for stream in (sys.stdout, sys.stderr):
        stream.reconfigure(encoding="utf-8", errors="replace")
    if not ENV_FILE.is_file():
        print("Hata: .env bulunamadı", file=sys.stderr)
        return 2
    env = dotenv_values(ENV_FILE)
    return run(args.app, args.resource_group, env, args.dry_run, _execute, shutil.which("az"))


if __name__ == "__main__":
    sys.exit(main())
