"""Behaviour of scripts/check_redis_floor.sh — the Redis broker precondition guard.

Run as an `ExecStartPre` on archiver.service (archiver#109). Two assertions, with
deliberately different severities:

- **Version >= 7.0 — blocks.** A too-old *reachable* broker breaks the consumer
  path (`XAUTOCLAIM`), so the producer refuses to start.
- **`maxmemory` non-zero — warns only (archiver#128).** An uncapped broker makes
  `maxmemory-policy noeviction` inert, but the producer itself works fine against
  it; refusing to start the API over a broker tuning value would be a
  self-inflicted outage.

Otherwise soft by design: exit 0 (letting archiver start) when the bus is dormant
or the broker is unreachable. These tests drive it with a stub client on PATH
so no live Redis is required and each branch is exercised deterministically.

The client is resolved, not named (archiver#564): `valkey-cli` if present, else
`redis-cli` - the broker's own client is `valkey-cli` since CannObserv/broker#85.
So no test PATH may hold `/usr/bin` or `/bin`: a stub named one way and a script
resolving the other would reach the host's real client, which dials the broker
with a fake credential (CannObserv/replicator#258). `_run` builds PATH from the
stub dir plus `_tools`, a dir of symlinked shell tools that holds no client.
"""

import shutil
import subprocess
from pathlib import Path

import pytest

SCRIPT = Path(__file__).resolve().parents[2] / "scripts" / "check_redis_floor.sh"

CLIENTS = ("valkey-cli", "redis-cli")

# Everything the script and the stubs run by name. Never a client: see the module
# docstring. `timeout` is here because the script's bounded branch is the one
# production takes.
_TOOLS = (
    "bash", "env", "sed", "tr", "grep", "mktemp", "timeout", "rm",
    "find", "wc", "sleep", "cat",
)  # fmt: skip


def _tools(root: Path) -> Path:
    """A dir of symlinks to the shell tools the script and stubs need - no client."""
    tools = root / "tools"
    if tools.is_dir():
        return tools
    tools.mkdir()
    for tool in _TOOLS:
        src = shutil.which(tool)
        assert src is not None, f"{tool} is not on this host's PATH"
        (tools / tool).symlink_to(src)
    return tools


def _stub_redis_cli(
    tmp_path: Path,
    *,
    version: str | None,
    tls: bool = True,
    sleep: float = 0,
    maxmemory: str | None = "536870912",
    stderr: str = "",
    exit_code: int = 0,
    name: str = "redis-cli",
) -> Path:
    """Write a fake client named `name` to a bin dir; return the dir for PATH.

    Call it once per client to stub both; they share the bin and calls dirs.

    `--help` output includes `--tls` iff `tls`. Any other invocation optionally
    sleeps `sleep` seconds (to simulate a hanging connection), then answers by
    subcommand: `INFO server` prints a `redis_version:` line iff `version` is
    given, and `INFO memory` prints a Memory section iff `maxmemory` is given.
    `None` means "print nothing" — an unreachable or failed connection. `maxmemory`
    defaults to a capped broker so the tests that predate the cap check
    (archiver#128) exercise their own branch without tripping it.
    `stderr` is printed on every probe; a non-zero `exit_code` then exits before
    any reply.

    The Memory section is shaped like the live broker's: CRLF line endings, and
    `maxmemory_human:` / `maxmemory_policy:` beside `maxmemory:`, so a parse that
    keeps the CR or matches a prefix fails here rather than in production. Any
    `CONFIG` probe answers NOPERM, as it does for a user without `+config|get`
    (archiver#257, CannObserv/broker#50).

    Every probe also records what an observer would see (archiver#253): its
    argument vector, NUL-separated, in `calls/<n>.argv`, and its `REDISCLI_AUTH`
    in `calls/<n>.auth` (absent when unset). Read them with `_calls`. Which
    client ran is in `calls/<n>.name`; read it with `_called_names`.
    """
    binder = tmp_path / "bin"
    binder.mkdir(exist_ok=True)
    (tmp_path / "calls").mkdir(exist_ok=True)
    help_tls = "  --tls    Use TLS.\n" if tls else ""
    sleep_line = f"sleep {sleep}\n" if sleep else ""
    version_line = f'  echo "redis_version:{version}"' if version is not None else "  true"
    maxmemory_lines = (
        "  printf '# Memory\\r\\nused_memory:1048576\\r\\n"
        f"maxmemory:{maxmemory}\\r\\nmaxmemory_human:{maxmemory}B\\r\\n"
        "maxmemory_policy:noeviction\\r\\n'"
        if maxmemory is not None
        else "  true"
    )
    # %b, not %s: a multi-line `stderr` arrives here as a repr with an escaped
    # newline, and only %b expands it back into two lines.
    stderr_line = f'printf "%b\\n" {stderr!r} >&2\n' if stderr else ""
    exit_line = f"exit {exit_code}\n" if exit_code else ""
    (binder / name).write_text(
        "#!/usr/bin/env bash\n"
        'if [[ "$1" == "--help" ]]; then\n'
        f'  printf "usage: redis-cli\\n{help_tls}"\n'
        "  exit 0\n"
        "fi\n"
        f'calls="{tmp_path / "calls"}"\n'
        'n="$(find "${calls}" -name "*.argv" | wc -l)"\n'
        'printf "%s\\0" "$@" > "${calls}/${n}.argv"\n'
        f'printf "%s" {name} > "${{calls}}/${{n}}.name"\n'
        'if [ -n "${REDISCLI_AUTH+set}" ]; then\n'
        '  printf "%s" "${REDISCLI_AUTH}" > "${calls}/${n}.auth"\n'
        "fi\n"
        f"{sleep_line}"
        f"{stderr_line}"
        f"{exit_line}"
        'case "$*" in\n'
        "  *'INFO memory'*)\n"
        f"{maxmemory_lines}\n"
        "    ;;\n"
        "  *CONFIG*)\n"
        "    echo \"NOPERM this user has no permissions to run the 'config|get' command\" >&2\n"
        "    exit 1\n"
        "    ;;\n"
        "  *'INFO server'*)\n"
        f"{version_line}\n"
        "    ;;\n"
        "esac\n"
    )
    (binder / name).chmod(0o755)
    return binder


def _calls(tmp_path: Path) -> list[tuple[list[str], str | None]]:
    """Each recorded probe as (argv, REDISCLI_AUTH or None), in call order."""
    calls = tmp_path / "calls"
    recorded = []
    for n in range(len(list(calls.glob("*.argv")))):
        raw = (calls / f"{n}.argv").read_bytes().decode()
        argv = raw.split("\0")[:-1]
        auth_file = calls / f"{n}.auth"
        recorded.append((argv, auth_file.read_text() if auth_file.exists() else None))
    return recorded


def _called_names(tmp_path: Path) -> list[str]:
    """Which client each recorded probe ran, in call order."""
    calls = tmp_path / "calls"
    return [(calls / f"{n}.name").read_text() for n in range(len(list(calls.glob("*.argv"))))]


def _path(bindir: Path) -> str:
    """The stub dir, then the shell tools - never /usr/bin or /bin."""
    return f"{bindir}:{_tools(bindir.parent)}"


def _run(
    bindir: Path, env: dict[str, str], *, timeout: float | None = None
) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [shutil.which("bash") or "bash", str(SCRIPT)],
        env={"PATH": _path(bindir), **env},
        text=True,
        capture_output=True,
        timeout=timeout,
    )


def test_unset_url_skips(tmp_path: Path) -> None:
    """Bus dormant (URL unset) → exit 0, no broker contact."""
    bindir = _stub_redis_cli(tmp_path, version="7.0.15")
    result = _run(bindir, {})
    assert result.returncode == 0
    assert "dormant" in result.stdout


def test_version_at_floor_passes(tmp_path: Path) -> None:
    bindir = _stub_redis_cli(tmp_path, version="7.0.15")
    result = _run(bindir, {"ARCHIVER_REDIS_URL": "redis://localhost:6379/0"})
    assert result.returncode == 0, result.stderr
    assert "meets the >=7.0 floor" in result.stdout


def test_version_above_floor_passes(tmp_path: Path) -> None:
    bindir = _stub_redis_cli(tmp_path, version="8.2.0")
    result = _run(bindir, {"ARCHIVER_REDIS_URL": "redis://localhost:6379/0"})
    assert result.returncode == 0, result.stderr


def test_version_below_floor_blocks(tmp_path: Path) -> None:
    bindir = _stub_redis_cli(tmp_path, version="6.2.14")
    result = _run(bindir, {"ARCHIVER_REDIS_URL": "redis://localhost:6379/0"})
    assert result.returncode == 1
    assert "below the >=7.0" in result.stderr


def test_unreachable_broker_is_soft(tmp_path: Path) -> None:
    """No version readable (connection failed) → soft-skip, exit 0."""
    bindir = _stub_redis_cli(tmp_path, version=None)
    result = _run(bindir, {"ARCHIVER_REDIS_URL": "redis://localhost:6399/0"})
    assert result.returncode == 0
    assert "not blocking start" in result.stderr


def test_hanging_broker_is_bounded_by_timeout(tmp_path: Path) -> None:
    """A redis-cli that hangs must not stall the ExecStartPre: the timeout kills
    it and the check soft-skips. Regression for the rediss://-vs-plaintext hang."""
    bindir = _stub_redis_cli(tmp_path, version="7.0.15", sleep=30)
    result = _run(
        bindir,
        {"ARCHIVER_REDIS_URL": "redis://localhost:6379/0", "ARCHIVER_REDIS_FLOOR_TIMEOUT": "1"},
        timeout=15,  # far above the 1s floor timeout; fails loud if it hangs
    )
    assert result.returncode == 0
    assert "not blocking start" in result.stderr


def test_rediss_url_without_tls_cli_warns(tmp_path: Path) -> None:
    """A rediss:// URL against a non-TLS redis-cli warns (the check would no-op)."""
    bindir = _stub_redis_cli(tmp_path, version=None, tls=False)
    result = _run(bindir, {"ARCHIVER_REDIS_URL": "rediss://localhost:6379/0"})
    assert result.returncode == 0  # still soft
    assert "lacks TLS support" in result.stderr


def test_rediss_url_with_tls_cli_does_not_warn(tmp_path: Path) -> None:
    bindir = _stub_redis_cli(tmp_path, version="7.0.15", tls=True)
    result = _run(bindir, {"ARCHIVER_REDIS_URL": "rediss://localhost:6379/0"})
    assert result.returncode == 0, result.stderr
    assert "lacks TLS support" not in result.stderr


def test_no_client_on_path_is_soft(tmp_path: Path) -> None:
    """Neither client on PATH → cannot verify, do not block: the producer needs
    no CLI. The message names both clients and the package to install."""
    bindir = tmp_path / "bin"
    bindir.mkdir()
    result = _run(bindir, {"ARCHIVER_REDIS_URL": "redis://localhost:6379/0"})
    assert result.returncode == 0
    assert "neither valkey-cli nor redis-cli" in result.stderr
    assert "valkey-tools" in result.stderr
    assert "not blocking start" in result.stderr


def test_test_path_reaches_no_real_client(tmp_path: Path) -> None:
    """The guard on the guard: the PATH every test runs under resolves neither
    client unless a stub provides it, so no test can dial a real broker."""
    bindir = tmp_path / "bin"
    bindir.mkdir()
    result = subprocess.run(
        [shutil.which("bash") or "bash", "-c", "command -v valkey-cli redis-cli"],
        env={"PATH": _path(bindir)},
        text=True,
        capture_output=True,
    )
    assert result.stdout == ""


@pytest.mark.parametrize("present", [CLIENTS, ("valkey-cli",), ("redis-cli",)],
                         ids=["both", "valkey-only", "redis-only"])  # fmt: skip
def test_client_resolves_valkey_cli_first(tmp_path: Path, present: tuple[str, ...]) -> None:
    """archiver#564: `valkey-cli` if present, else `redis-cli`. Every probe runs
    the one client, and the success line names it, so the journal proves it."""
    for name in present:
        bindir = _stub_redis_cli(tmp_path, version="7.2.4", name=name)
    result = _run(bindir, {"ARCHIVER_REDIS_URL": "redis://localhost:6379/0"})

    assert result.returncode == 0, result.stderr
    assert _called_names(tmp_path) == [present[0]] * 2  # INFO server, INFO memory
    assert f"Redis 7.2.4 meets the >=7.0 floor (via {present[0]})" in result.stdout


def test_tls_probe_asks_the_resolved_client(tmp_path: Path) -> None:
    """The `--tls` check reads the client that will run, not `redis-cli` by name:
    a TLS-capable redis-cli beside a TLS-less valkey-cli must still warn."""
    _stub_redis_cli(tmp_path, version=None, tls=True, name="redis-cli")
    bindir = _stub_redis_cli(tmp_path, version=None, tls=False, name="valkey-cli")
    result = _run(bindir, {"ARCHIVER_REDIS_URL": "rediss://localhost:6379/0"})

    assert result.returncode == 0
    assert "valkey-cli lacks TLS support" in result.stderr
    assert "install a TLS-capable valkey-cli" in result.stderr


def test_uncapped_broker_warns_but_does_not_block(tmp_path: Path) -> None:
    """`maxmemory 0` makes noeviction inert — warn loudly, never block.

    archiver#128, CR finding 1. The file-level parity test moved to
    CannObserv/broker with the drop-in it compares (archiver#193 D6), and it
    could never see a broker whose *running* config was changed by `CONFIG SET`
    in any case - which is exactly how the cap is applied. This is the check
    that observes the live value, and it stays with each client.

    Warn-only, unlike the version floor: an uncapped broker does not break the
    producer, so refusing to start the API over it would turn a tuning drift into
    an outage.
    """
    bindir = _stub_redis_cli(tmp_path, version="7.0.15", maxmemory="0")
    result = _run(bindir, {"ARCHIVER_REDIS_URL": "redis://localhost:6379/0"})
    assert result.returncode == 0, result.stderr
    assert "maxmemory is 0" in result.stderr
    assert "noeviction" in result.stderr


def test_capped_broker_reports_the_cap(tmp_path: Path) -> None:
    bindir = _stub_redis_cli(tmp_path, version="7.0.15", maxmemory="536870912")
    result = _run(bindir, {"ARCHIVER_REDIS_URL": "redis://localhost:6379/0"})
    assert result.returncode == 0, result.stderr
    assert "maxmemory is 0" not in result.stderr
    assert "broker maxmemory is 536870912 bytes (capped)" in result.stdout


def test_maxmemory_is_read_without_config_get(tmp_path: Path) -> None:
    """No probe issues CONFIG (archiver#257, CannObserv/broker#50).

    `+config|get` cannot be narrowed to one parameter on Redis 7.0, so the grant
    that served `CONFIG GET maxmemory` also served `CONFIG GET requirepass`.
    Broker revokes it once this ships; `INFO memory` needs only `+info`, which
    the version probe already uses.
    """
    bindir = _stub_redis_cli(tmp_path, version="7.0.15", maxmemory="536870912")
    result = _run(bindir, {"ARCHIVER_REDIS_URL": "redis://localhost:6379/0"})
    assert result.returncode == 0, result.stderr
    assert "NOPERM" not in result.stderr
    assert [argv[-2:] for argv, _ in _calls(tmp_path)] == [
        ["INFO", "server"],
        ["INFO", "memory"],
    ]


def test_unreadable_maxmemory_is_soft(tmp_path: Path) -> None:
    """INFO memory returning nothing must not be mistaken for an uncapped broker.

    A restricted ACL or a killed probe yields an empty reply; warning "uncapped"
    there would train the operator to ignore the warning that matters.
    """
    bindir = _stub_redis_cli(tmp_path, version="7.0.15", maxmemory=None)
    result = _run(bindir, {"ARCHIVER_REDIS_URL": "redis://localhost:6379/0"})
    assert result.returncode == 0, result.stderr
    assert "maxmemory is 0" not in result.stderr
    assert "could not read maxmemory" in result.stderr


def test_dormant_bus_does_not_probe_maxmemory(tmp_path: Path) -> None:
    """URL unset → no broker contact at all, cap check included."""
    bindir = _stub_redis_cli(tmp_path, version="7.0.15", maxmemory="0")
    result = _run(bindir, {})
    assert result.returncode == 0
    assert "maxmemory" not in result.stderr


@pytest.mark.parametrize("tool", ["bash", "sed", "tr", "mktemp"])
def test_required_tools_exist(tool: str) -> None:
    """Guard against the stub-PATH tests silently passing because a tool the
    script relies on is missing from the environment."""
    assert shutil.which(tool) is not None


# --- auth failure vs unreachability (archiver#195) --------------------------
#
# Before this, `redis_probe` sent stderr to /dev/null and judged only stdout, so
# every no-output failure printed the same line: "could not read redis_version
# (broker unreachable?)". During CannObserv/broker#1's cutover that line was on
# every start of two services for days, describing an authentication problem
# while naming a network one - and it was believed, because the broker really
# had been briefly unreachable for an unrelated DNS reason.

_WRONGPASS = "AUTH failed: WRONGPASS invalid username-password pair or user is disabled."
_NOAUTH = "NOAUTH Authentication required."
_REFUSED = "Could not connect to Redis at broker:6379: Connection refused"
# valkey-cli 7.2.4's spelling of the same failure (archiver#564, measured by
# CannObserv/replicator#258).
_REFUSED_VALKEY = "Could not connect to Valkey at broker:6379: Connection refused"


@pytest.mark.parametrize("message", [_WRONGPASS, _NOAUTH], ids=["wrongpass", "noauth"])
def test_auth_failure_is_reported_as_authentication(tmp_path: Path, message: str) -> None:
    """The operator must be sent to the credential, not to the network."""
    bindir = _stub_redis_cli(tmp_path, version=None, stderr=message, exit_code=1)
    result = _run(bindir, {"ARCHIVER_REDIS_URL": "redis://:pw@broker:6379/0"})

    assert result.returncode == 0
    assert "authenticate" in result.stderr.lower()
    assert "unreachable" not in result.stderr.lower()


def test_auth_failure_names_the_empty_username_trap(tmp_path: Path) -> None:
    """The single most likely cause, and the one that costs the most time.

    `redis://:pw@host` authenticates for redis-py and fails for redis-cli: the
    latter sends a two-argument ``AUTH "" pw`` against a user that does not
    exist. So the service starts green while this probe cannot connect at all.
    Naming it in the message turns a post-cutover finding into a five-second
    one.
    """
    bindir = _stub_redis_cli(tmp_path, version=None, stderr=_WRONGPASS, exit_code=1)
    result = _run(bindir, {"ARCHIVER_REDIS_URL": "redis://:pw@broker:6379/0"})

    assert "default:" in result.stderr


def test_auth_failure_says_the_floor_is_unverified(tmp_path: Path) -> None:
    """Silence about the floor is what made this survive.

    A probe that cannot read the version has not *passed* the >=7.0 check, it
    has skipped it. Saying so is the difference between a guard that is known
    to be off and one that is assumed to be on.
    """
    bindir = _stub_redis_cli(tmp_path, version=None, stderr=_WRONGPASS, exit_code=1)
    result = _run(bindir, {"ARCHIVER_REDIS_URL": "redis://:pw@broker:6379/0"})

    assert "unverified" in result.stderr.lower()


def test_auth_failure_does_not_block_the_start(tmp_path: Path) -> None:
    """Deliberately NOT blocking, against #195's own suggestion.

    The reasoning that suggestion rests on - "a probe that cannot authenticate
    is evidence the service cannot either" - is exactly what this bug
    disproves. `redis://:pw@host` fails for redis-cli and **succeeds for
    redis-py**, so the probe's verdict is not the service's. Blocking on it
    would have converted this latent trap into a total outage of both archiver
    and replicator at the cutover, for a URL that worked.

    Blocking stays reserved for the one case where the shell client and the
    application client cannot disagree: a version string that was read, and is
    below 7.0.
    """
    bindir = _stub_redis_cli(tmp_path, version=None, stderr=_WRONGPASS, exit_code=1)
    result = _run(bindir, {"ARCHIVER_REDIS_URL": "redis://:pw@broker:6379/0"})

    assert result.returncode == 0


@pytest.mark.parametrize(
    ("name", "message"),
    [("redis-cli", _REFUSED), ("valkey-cli", _REFUSED_VALKEY)],
    ids=["redis-cli", "valkey-cli"],
)
def test_unreachable_broker_is_still_reported_as_unreachable(
    tmp_path: Path, name: str, message: str
) -> None:
    """The other half of the distinction: a real connection failure must not
    start blaming the credential. Both clients' spellings classify."""
    bindir = _stub_redis_cli(tmp_path, version=None, stderr=message, exit_code=1, name=name)
    result = _run(bindir, {"ARCHIVER_REDIS_URL": "redis://default:pw@broker:6379/0"})

    assert result.returncode == 0
    assert "unreachable" in result.stderr.lower()
    assert "authenticate" not in result.stderr.lower()


def test_silent_failure_claims_neither_cause(tmp_path: Path) -> None:
    """A timeout kill leaves no stderr at all. With nothing to classify, the
    message must not guess - naming a cause it cannot know is how the original
    line misled for days."""
    bindir = _stub_redis_cli(tmp_path, version=None, stderr="", exit_code=1)
    result = _run(bindir, {"ARCHIVER_REDIS_URL": "redis://default:pw@broker:6379/0"})

    assert result.returncode == 0
    assert "could not reach or authenticate" in result.stderr.lower()


def test_auth_failure_skips_the_cap_probe(tmp_path: Path) -> None:
    """A second probe against a broker that just refused authentication can
    only produce a second misleading line."""
    bindir = _stub_redis_cli(tmp_path, version=None, stderr=_WRONGPASS, exit_code=1)
    result = _run(bindir, {"ARCHIVER_REDIS_URL": "redis://:pw@broker:6379/0"})

    assert "maxmemory" not in result.stderr.lower()
    assert "maxmemory" not in result.stdout.lower()


_CLI_PASSWORD_WARNING = (
    "Warning: Using a password with '-a' or '-u' option on the command line "
    "interface may not be safe."
)


def test_the_cli_s_password_warning_is_no_longer_filtered(tmp_path: Path) -> None:
    """archiver#253: the filter that dropped this advisory is gone, on purpose.

    It was dropped because it fired on every `-u` call. With the password off
    the command line it cannot fire, so if it ever does again the password is
    back in argv - a regression the operator must see, not one we hide. Its
    absence from the script is the evidence the fix is real.
    """
    bindir = _stub_redis_cli(
        tmp_path,
        version=None,
        stderr=f"{_CLI_PASSWORD_WARNING}\n{_WRONGPASS}",
        exit_code=1,
    )
    result = _run(bindir, {"ARCHIVER_REDIS_URL": "redis://:pw@broker:6379/0"})

    assert "may not be safe" in result.stderr
    assert "WRONGPASS" in result.stderr


def test_the_cli_warning_surfaces_on_an_otherwise_healthy_probe(tmp_path: Path) -> None:
    """The reintroduction case: a probe that succeeds and still warns. Stderr on
    the success path used to be discarded, so the regression would be silent
    on exactly the starts that go green."""
    bindir = _stub_redis_cli(tmp_path, version="7.0.15", stderr=_CLI_PASSWORD_WARNING)
    result = _run(bindir, {"ARCHIVER_REDIS_URL": "redis://default:pw@broker:6379/0"})

    assert result.returncode == 0, result.stderr
    assert "may not be safe" in result.stderr


def test_the_cli_warning_alone_does_not_read_as_an_auth_failure(tmp_path: Path) -> None:
    """That advisory contains none of the auth tokens, so it classifies as
    `unknown` - a future pattern that matched it would turn every timed-out
    probe into a confident wrong diagnosis. Pin it, and pin that the unknown
    branch still quotes what redis-cli said rather than dropping it.
    """
    bindir = _stub_redis_cli(tmp_path, version=None, stderr=_CLI_PASSWORD_WARNING, exit_code=1)
    result = _run(bindir, {"ARCHIVER_REDIS_URL": "redis://default:pw@broker:6379/0"})

    assert "could not reach or authenticate" in result.stderr.lower()
    assert "may not be safe" in result.stderr


# --- the password never reaches argv (archiver#253) -------------------------
#
# `/proc/<pid>/cmdline` is mode 444: any local user reads every argument of
# every process. `/proc/<pid>/environ` is mode 400. `redis-cli -u URL` put the
# broker password in the first; REDISCLI_AUTH puts it in the second. These
# pin that - the URL form is one easy edit away from coming back.

_SECRET = "s3cr3t-Pa55"


def _all_args(tmp_path: Path) -> list[str]:
    return [arg for argv, _ in _calls(tmp_path) for arg in argv]


@pytest.mark.parametrize(
    "url",
    [
        f"redis://default:{_SECRET}@broker:6379/0",
        f"rediss://default:{_SECRET}@broker:6380/2",
        f"redis://:{_SECRET}@broker:6379/0",
        f"redis://{_SECRET}@broker:6379",
    ],
    ids=["user-pass", "tls", "empty-user", "password-only"],
)
def test_no_probe_argument_contains_the_password(tmp_path: Path, url: str) -> None:
    """The guard. Substring, not equality: `-u URL` is one argument that merely
    contains the password."""
    bindir = _stub_redis_cli(tmp_path, version="7.0.15")
    result = _run(bindir, {"ARCHIVER_REDIS_URL": url})

    assert result.returncode == 0, result.stderr
    calls = _calls(tmp_path)
    assert len(calls) == 2  # INFO server, INFO memory
    assert not [arg for arg in _all_args(tmp_path) if _SECRET in arg]
    assert all(auth == _SECRET for _, auth in calls)


def test_url_is_split_into_explicit_flags(tmp_path: Path) -> None:
    bindir = _stub_redis_cli(tmp_path, version="7.0.15")
    _run(bindir, {"ARCHIVER_REDIS_URL": f"redis://default:{_SECRET}@broker:6390/3"})

    argv, _ = _calls(tmp_path)[0]
    assert argv[: argv.index("INFO")] == [
        "-h",
        "broker",
        "-p",
        "6390",
        "--user",
        "default",
        "-n",
        "3",
    ]
    assert "-u" not in argv


def test_url_defaults_port_and_omits_db(tmp_path: Path) -> None:
    """No port → redis-cli's 6379; no path → no `-n` (db 0, redis-cli's own default)."""
    bindir = _stub_redis_cli(tmp_path, version="7.0.15")
    _run(bindir, {"ARCHIVER_REDIS_URL": "redis://broker"})

    argv, auth = _calls(tmp_path)[0]
    assert argv[: argv.index("INFO")] == ["-h", "broker", "-p", "6379"]
    assert auth is None


def test_empty_username_is_passed_through_not_defaulted(tmp_path: Path) -> None:
    """archiver#195's lesson, preserved rather than relearned.

    `redis://:pw@host` makes `redis-cli -u` send `AUTH "" pw`, which fails -
    and the probe's diagnostics exist to name that. Quietly substituting
    `default` would make the probe pass on a URL that its own messages, and
    deploy/README.md, call wrong. Same semantics as `-u`: the empty user is
    sent as an explicit `--user ""`.
    """
    bindir = _stub_redis_cli(tmp_path, version="7.0.15")
    _run(bindir, {"ARCHIVER_REDIS_URL": f"redis://:{_SECRET}@broker:6379/0"})

    argv, auth = _calls(tmp_path)[0]
    assert argv[argv.index("--user") + 1] == ""
    assert "default" not in argv
    assert auth == _SECRET


def test_password_without_colon_sends_no_user(tmp_path: Path) -> None:
    """`redis://pw@host` is `-u`'s legacy single-argument AUTH: no `--user`."""
    bindir = _stub_redis_cli(tmp_path, version="7.0.15")
    _run(bindir, {"ARCHIVER_REDIS_URL": f"redis://{_SECRET}@broker:6379"})

    argv, auth = _calls(tmp_path)[0]
    assert "--user" not in argv
    assert auth == _SECRET


def test_rediss_scheme_adds_tls(tmp_path: Path) -> None:
    bindir = _stub_redis_cli(tmp_path, version="7.0.15")
    _run(bindir, {"ARCHIVER_REDIS_URL": f"rediss://default:{_SECRET}@broker:6380/0"})

    assert all("--tls" in argv for argv, _ in _calls(tmp_path))


def test_redis_scheme_does_not_add_tls(tmp_path: Path) -> None:
    bindir = _stub_redis_cli(tmp_path, version="7.0.15")
    _run(bindir, {"ARCHIVER_REDIS_URL": f"redis://default:{_SECRET}@broker:6379/0"})

    assert not [argv for argv, _ in _calls(tmp_path) if "--tls" in argv]


def test_percent_encoded_credentials_are_decoded(tmp_path: Path) -> None:
    """`-u` and redis-py both percent-decode userinfo; the split must too, or a
    password with a reserved character authenticates for the service and not
    here - #195's disagreement again, by a different route."""
    bindir = _stub_redis_cli(tmp_path, version="7.0.15")
    _run(bindir, {"ARCHIVER_REDIS_URL": r"redis://us%3Aer:p%40ss%2Fw\n%25@broker:6379/0"})

    argv, auth = _calls(tmp_path)[0]
    assert argv[argv.index("--user") + 1] == "us:er"
    assert auth == r"p@ss/w\n%"


def test_bracketed_ipv6_host_is_unbracketed(tmp_path: Path) -> None:
    bindir = _stub_redis_cli(tmp_path, version="7.0.15")
    _run(bindir, {"ARCHIVER_REDIS_URL": f"redis://default:{_SECRET}@[::1]:6390/0"})

    argv, _ = _calls(tmp_path)[0]
    assert argv[argv.index("-h") + 1] == "::1"
    assert argv[argv.index("-p") + 1] == "6390"


def test_timeout_s_own_argv_does_not_carry_the_password(tmp_path: Path) -> None:
    """`timeout` is a process too, and every redis-cli argument rides on its
    command line. A wrapper records timeout's argv, then execs the real one -
    so the env assignment must reach redis-cli *through* it, not as an argument.
    """
    real_timeout = shutil.which("timeout")
    assert real_timeout is not None
    bindir = _stub_redis_cli(tmp_path, version="7.0.15")
    seen = tmp_path / "timeout.argv"
    (bindir / "timeout").write_text(
        f'#!/usr/bin/env bash\nprintf "%s\\0" "$@" >> "{seen}"\nexec {real_timeout} "$@"\n'
    )
    (bindir / "timeout").chmod(0o755)

    result = _run(bindir, {"ARCHIVER_REDIS_URL": f"redis://default:{_SECRET}@broker:6379/0"})

    assert result.returncode == 0, result.stderr
    timeout_args = seen.read_bytes().decode().split("\0")
    assert "redis-cli" in timeout_args  # the bounded branch ran
    assert not [arg for arg in timeout_args if _SECRET in arg]
    assert all(auth == _SECRET for _, auth in _calls(tmp_path))


def test_unsupported_scheme_is_soft_and_does_not_echo_the_url(tmp_path: Path) -> None:
    """`-u` rejected anything but redis:// and rediss://; the split must too,
    without quoting the URL - it carries the credential - into journald."""
    bindir = _stub_redis_cli(tmp_path, version="7.0.15")
    result = _run(bindir, {"ARCHIVER_REDIS_URL": f"unix://default:{_SECRET}@/run/redis.sock"})

    assert result.returncode == 0
    assert "unverified" in result.stderr.lower()
    assert _SECRET not in result.stderr + result.stdout
    assert _calls(tmp_path) == []


@pytest.mark.parametrize(
    "url",
    [
        f"default:{_SECRET}@broker:6379",
        f"redis:/default:{_SECRET}@broker",
        f"re dis://x:{_SECRET}@h",
    ],
    ids=["no-scheme", "one-slash", "garbage-scheme"],
)
def test_malformed_url_is_never_echoed(tmp_path: Path, url: str) -> None:
    """CR 1. With no `://` the "scheme" is the whole URL, credential included;
    quoting it would write the password to journald - retained, unlike argv."""
    bindir = _stub_redis_cli(tmp_path, version="7.0.15")
    result = _run(bindir, {"ARCHIVER_REDIS_URL": url})

    assert result.returncode == 0
    assert "unverified" in result.stderr.lower()
    assert _SECRET not in result.stderr + result.stdout
    assert _calls(tmp_path) == []


@pytest.mark.parametrize(
    ("encoded", "decoded"),
    [
        ("100%sure", "100%sure"),
        ("a%4gb", "a%4gb"),
        ("tail%", "tail%"),
        ("x%2", "x%2"),
        ("nl%0A", "nl\n"),
    ],
    ids=["non-hex", "half-hex", "trailing", "short", "trailing-newline"],
)
def test_invalid_percent_escapes_are_left_as_redis_py_leaves_them(
    tmp_path: Path, encoded: str, decoded: str
) -> None:
    """CR 2. Only a valid `%XX` decodes; anything else passes through literally,
    as `urllib.parse.unquote` (redis-py) does. Mangling it would hand the probe a
    different password from the service's - a false auth failure, #195 again."""
    bindir = _stub_redis_cli(tmp_path, version="7.0.15")
    result = _run(bindir, {"ARCHIVER_REDIS_URL": f"redis://default:{encoded}@broker:6379/0"})

    assert result.returncode == 0, result.stderr
    assert "hex digit" not in result.stderr
    assert _calls(tmp_path)[0][1] == decoded


@pytest.mark.parametrize(
    ("version", "exit_code"),
    [(None, 1), ("7.0.15", 0)],
    ids=["auth-failure", "healthy"],
)
def test_every_quoted_stderr_line_carries_the_prefix(
    tmp_path: Path, version: str | None, exit_code: int
) -> None:
    """CR 3. Unfiltered, the advisory plus WRONGPASS is two lines; echoed as one
    string, the second reached journald unlabelled - hard to find, and the
    burying the old filter existed to prevent."""
    bindir = _stub_redis_cli(
        tmp_path,
        version=version,
        stderr=f"{_CLI_PASSWORD_WARNING}\n{_WRONGPASS}",
        exit_code=exit_code,
    )
    result = _run(bindir, {"ARCHIVER_REDIS_URL": "redis://default:pw@broker:6379/0"})

    lines = [line for line in result.stderr.splitlines() if line]
    assert lines
    assert all(line.startswith("check_redis_floor: ") for line in lines), lines
    assert "WRONGPASS" in result.stderr


# --- valkey-cli gets the same treatment (archiver#564) ----------------------
#
# The resolved client is named wherever the script names a client, and the
# credential reaches it the way it reached redis-cli: REDISCLI_AUTH, never argv.
# valkey-cli 7.2.4 honours REDISCLI_AUTH [stated: CannObserv/replicator#258].


def test_valkey_cli_gets_the_password_by_environment_only(tmp_path: Path) -> None:
    """archiver#253's posture, unchanged for the other client."""
    bindir = _stub_redis_cli(tmp_path, version="7.2.4", name="valkey-cli")
    result = _run(bindir, {"ARCHIVER_REDIS_URL": f"redis://default:{_SECRET}@broker:6379/0"})

    assert result.returncode == 0, result.stderr
    assert _called_names(tmp_path) == ["valkey-cli", "valkey-cli"]
    assert not [arg for arg in _all_args(tmp_path) if _SECRET in arg]
    assert all(auth == _SECRET for _, auth in _calls(tmp_path))


def test_relayed_stderr_is_labelled_with_the_resolved_client(tmp_path: Path) -> None:
    bindir = _stub_redis_cli(
        tmp_path, version="7.2.4", stderr=_CLI_PASSWORD_WARNING, name="valkey-cli"
    )
    result = _run(bindir, {"ARCHIVER_REDIS_URL": "redis://default:pw@broker:6379/0"})

    assert "check_redis_floor: valkey-cli said: Warning" in result.stderr
    assert "redis-cli" not in result.stderr


def test_empty_username_diagnostic_names_the_resolved_client(tmp_path: Path) -> None:
    bindir = _stub_redis_cli(
        tmp_path, version=None, stderr=_WRONGPASS, exit_code=1, name="valkey-cli"
    )
    result = _run(bindir, {"ARCHIVER_REDIS_URL": "redis://:pw@broker:6379/0"})

    assert "valkey-cli sends a two-argument AUTH" in result.stderr
    assert "redis-cli" not in result.stderr


def test_uncapped_hint_names_the_resolved_client(tmp_path: Path) -> None:
    bindir = _stub_redis_cli(tmp_path, version="7.2.4", maxmemory="0", name="valkey-cli")
    result = _run(bindir, {"ARCHIVER_REDIS_URL": "redis://localhost:6379/0"})

    assert "via: valkey-cli CONFIG SET maxmemory" in result.stderr
    assert "redis-cli" not in result.stderr
