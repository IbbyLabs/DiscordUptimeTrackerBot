"""The catalogues compile the way the Docker image compiles them.

The Dockerfile runs `pybabel compile -d locales`, which also runs babel's
format checks. A catalogue that passes every other guard can still fail there,
and then the release build fails.
"""

import shutil
from pathlib import Path

from babel.messages.frontend import CommandLineInterface

LOCALES = Path(__file__).resolve().parents[1] / "locales"


def _compile(locales: Path) -> int:
    return CommandLineInterface().run(["pybabel", "-q", "compile", "-d", str(locales)])


def test_every_catalogue_compiles_as_the_image_build_does(tmp_path) -> None:
    copy = tmp_path / "locales"
    shutil.copytree(LOCALES, copy)
    assert _compile(copy) == 0, "pybabel compile failed; the Docker build would too"
    for po in copy.glob("*/LC_MESSAGES/messages.po"):
        assert po.with_suffix(".mo").stat().st_size > 0, po


# A "%" beside a placeholder makes babel treat the msgid as printf, and a
# translation that moves the sign then fails the compile.
def test_the_compile_guard_catches_a_percent_sign_in_a_msgid(tmp_path) -> None:
    messages = tmp_path / "locales" / "xx" / "LC_MESSAGES"
    messages.mkdir(parents=True)
    (messages / "messages.po").write_text(
        'msgid ""\nmsgstr ""\n"Content-Type: text/plain; charset=UTF-8\\n"\n\n'
        'msgid "{percent}% over 30 days"\nmsgstr "30 günde %{percent}"\n'
    )
    assert _compile(tmp_path / "locales") != 0
