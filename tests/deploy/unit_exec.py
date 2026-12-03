"""How a unit starts python from the release it began on (archiver#594, skills#649).

``/srv/archiver/live/.venv/bin/python`` resolves ``sys.prefix`` through the
``live`` link, so a run that spans a deploy's switch imports the next release's
packages. The wrapper instead runs ``.venv/bin/<program>`` under the directory
``WorkingDirectory=`` resolved when the unit started. The program and its
arguments follow the script as ``$0`` and ``$@``, so systemd still parses them.
"""

#: The script part of a release-pinned ``ExecStart=``, as written in the unit
#: file: systemd hands the shell ``$$`` as ``$``.
RELEASE_EXEC = """/bin/sh -c 'exec "$$(pwd -P)/.venv/bin/$$0" "$$@"'"""


def release_exec(program: str, args: str) -> str:
    """The ``ExecStart=`` value that runs ``.venv/bin/<program> <args>`` from the release."""
    return f"{RELEASE_EXEC} {program} {args}"


def release_program(command: str, root: str = "/srv/archiver/live") -> str | None:
    """The release-relative path an ``Exec*=`` command runs, or None if not from the release.

    Mirrors ``entry_paths()`` in ``scripts/deploy.sh``: the wrapper's ``$0`` is
    ``.venv/bin/<program>``; otherwise the first word, if it sits under ``root``.
    """
    command = command.lstrip("-+@!:").strip()
    if not command:  # ``ExecStart=`` alone resets the list: it runs nothing
        return None
    if command.startswith(f"{RELEASE_EXEC} "):
        return f".venv/bin/{command.removeprefix(f'{RELEASE_EXEC} ').split()[0]}"
    first = command.split()[0]
    return first.removeprefix(f"{root}/") if first.startswith(f"{root}/") else None
