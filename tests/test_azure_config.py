import pytest

from scripts import azure_config as ac

SECRET = "sk-or-v1-abc123"
TARGET = ["--name", "bot", "--resource-group", "rg"]


def test_collect_skips_blank_and_unknown():
    env = {"OPENAI_COMPAT_API_KEY": f" {SECRET} ", "IG_VERIFY_TOKEN": "", "FFMPEG_BIN_DIR": "x"}
    assert ac.collect(env, ac.SECRETS) == {"OPENAI_COMPAT_API_KEY": SECRET}
    assert ac.collect({"LLM_MODEL": None}, ac.PLAIN) == {}


@pytest.mark.parametrize("value", ["a&b", "a|b", "a^b", "a=b", "a b", "a%PATH%", 'a"b', "ç"])
def test_unsafe_values_are_refused_without_echo(value):
    with pytest.raises(ac.ConfigCopyError) as exc:
        ac.collect({"IG_VERIFY_TOKEN": value}, ac.SECRETS)
    assert "IG_VERIFY_TOKEN" in str(exc.value)
    assert value not in str(exc.value)


def test_star_is_allowed_only_for_reel_senders():
    assert ac.collect({"REEL_DOWNLOAD_SENDERS": "*"}, ac.PLAIN) == {"REEL_DOWNLOAD_SENDERS": "*"}
    with pytest.raises(ac.ConfigCopyError):
        ac.collect({"LLM_MODEL": "*"}, ac.PLAIN)
    with pytest.raises(ac.ConfigCopyError):
        ac.collect({"REEL_DOWNLOAD_SENDERS": "*,1"}, ac.PLAIN)


def test_commands_use_secret_references():
    secrets = {"META_APP_SECRET": SECRET}
    plain = {"LLM_MODEL": "a/b"}
    assert ac.commands("az", "bot", "rg", secrets, plain) == [
        ["az", "containerapp", "secret", "set", *TARGET, "--secrets", f"meta-app-secret={SECRET}"],
        [
            "az", "containerapp", "update", *TARGET, "--set-env-vars",
            "META_APP_SECRET=secretref:meta-app-secret", "LLM_MODEL=a/b",
            "HOST=0.0.0.0", "PORT=8000",
        ],
    ]


def test_commands_without_secrets_skip_secret_set():
    [only] = ac.commands("az", "bot", "rg", {}, {})
    assert only[1:3] == ["containerapp", "update"]


def test_run_passes_values_but_prints_only_names(capsys):
    seen = []
    env = {"META_APP_SECRET": SECRET, "REEL_DOWNLOAD_SENDERS": "12,34"}
    assert ac.run("bot", "rg", env, False, lambda a: seen.append(a) or 0, "az") == 0
    assert len(seen) == 2
    assert f"meta-app-secret={SECRET}" in seen[0]
    assert "REEL_DOWNLOAD_SENDERS=12,34" in seen[1]
    out = capsys.readouterr()
    assert SECRET not in out.out + out.err
    assert "12,34" not in out.out + out.err
    assert "META_APP_SECRET" in out.out


def test_run_stops_at_first_failure():
    seen = []
    code = ac.run(
        "bot", "rg", {"META_APP_SECRET": SECRET}, False, lambda a: seen.append(a) or 3, "az"
    )
    assert code == 3
    assert len(seen) == 1


def test_dry_run_does_not_execute():
    def boom(_):
        raise AssertionError("should not run")

    assert ac.run("bot", "rg", {"LLM_MODEL": "a/b"}, True, boom, None) == 0


@pytest.mark.parametrize(
    ("app", "group"), [("-x", "rg"), ("bot", "a b"), ("x;y", "rg"), ("", "rg")]
)
def test_bad_names(app, group):
    assert ac.run(app, group, {}, True, lambda _: 0, "az") == 2


def test_missing_cli():
    assert ac.run("bot", "rg", {}, False, lambda _: 0, None) == 2


def test_blank_plain_settings_are_removed():
    seen = []
    env = {"REEL_DOWNLOAD_SENDERS": "", "IG_VERIFY_TOKEN": "", "LLM_MODEL": "a/b"}
    assert ac.run("bot", "rg", env, False, lambda a: seen.append(a) or 0, "az") == 0
    [update] = seen
    assert update[-2:] == ["--remove-env-vars", "REEL_DOWNLOAD_SENDERS"]


def test_missing_names_are_not_removed():
    assert ac.blank({"LLM_MODEL": "a/b"}, ac.PLAIN) == []
    assert ac.blank({"LLM_MODEL": None}, ac.PLAIN) == ["LLM_MODEL"]
