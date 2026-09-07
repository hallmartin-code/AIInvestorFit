"""Tests that the app can actually start the way it is deployed.

These exist because of a real production failure: every local test used
``python -m streamlit run``, which puts the working directory on ``sys.path``,
while the deploy used the bare ``streamlit run`` console script, which does not.
Streamlit's script runner adds the *script's* directory instead, so the package
containing ``app.py`` was not importable and the deploy died with
``ModuleNotFoundError: No module named 'investment_thesis_matcher'``.

The first test reproduces exactly that launch condition. The rest keep the
deployment manifests honest.
"""

from __future__ import annotations

import json
import os
import re
import subprocess
import sys
import textwrap
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
APP = REPO_ROOT / "investment_thesis_matcher" / "app.py"


class TestStartsUnderStreamlitsLoader:
    def test_imports_with_only_the_script_directory_on_the_path(self, tmp_path: Path):
        """The exact condition that broke the deploy.

        Streamlit puts the script's own directory on sys.path, never the repo
        root. Run from an unrelated working directory with PYTHONPATH cleared,
        so nothing but the app's own bootstrap can make the package importable.
        """
        script = tmp_path / "launch.py"
        script.write_text(
            textwrap.dedent(
                f"""
                import runpy, sys
                sys.path.insert(0, {str(APP.parent)!r})   # Streamlit's behaviour
                runpy.run_path({str(APP)!r}, run_name="__streamlit_test__")
                print("STARTED")
                """
            ),
            encoding="utf-8",
        )

        env = {k: v for k, v in os.environ.items() if k != "PYTHONPATH"}
        result = subprocess.run(
            [sys.executable, "-E", str(script)],
            capture_output=True,
            text=True,
            cwd=tmp_path,        # deliberately not the repo root
            env=env,
            timeout=180,
        )
        assert "ModuleNotFoundError" not in result.stderr, result.stderr[-800:]
        assert "STARTED" in result.stdout, result.stderr[-800:]

    def test_app_puts_the_repo_root_on_the_path_before_importing_itself(self):
        """The bootstrap must precede the first package import, or it is useless."""
        source = APP.read_text(encoding="utf-8")
        bootstrap = source.index("sys.path.insert")
        first_package_import = source.index("from investment_thesis_matcher")
        assert bootstrap < first_package_import

    def test_bootstrap_is_self_locating(self):
        """A hardcoded path would work on Railway and break everywhere else."""
        source = APP.read_text(encoding="utf-8")
        bootstrap = source[: source.index("import streamlit")]
        assert "Path(__file__).resolve().parent.parent" in bootstrap
        # No absolute path literal anywhere in the path setup.
        assert not re.search(r"""sys\.path\.insert\([^)]*['"]/""", bootstrap), bootstrap


class TestDeploymentManifests:
    def _start_commands(self):
        procfile = (REPO_ROOT / "Procfile").read_text(encoding="utf-8")
        railway = json.loads((REPO_ROOT / "railway.json").read_text(encoding="utf-8"))
        return {
            "Procfile": procfile.split(":", 1)[1].strip(),
            "railway.json": railway["deploy"]["startCommand"],
        }

    def test_both_manifests_agree(self):
        commands = self._start_commands()
        assert commands["Procfile"] == commands["railway.json"], commands

    @pytest.mark.parametrize("name", ["Procfile", "railway.json"])
    def test_launches_the_way_the_tests_do(self, name: str):
        """`python -m streamlit` and `streamlit` differ in sys.path handling."""
        assert self._start_commands()[name].startswith("python -m streamlit run")

    @pytest.mark.parametrize("name", ["Procfile", "railway.json"])
    def test_binds_to_the_platform_port_and_all_interfaces(self, name: str):
        command = self._start_commands()[name]
        assert "--server.port $PORT" in command
        assert "--server.address 0.0.0.0" in command
        assert "--server.headless true" in command

    @pytest.mark.parametrize("name", ["Procfile", "railway.json"])
    def test_points_at_the_real_entry_point(self, name: str):
        assert "investment_thesis_matcher/app.py" in self._start_commands()[name]
        assert APP.exists()

    def test_healthcheck_targets_streamlits_endpoint(self):
        railway = json.loads((REPO_ROOT / "railway.json").read_text(encoding="utf-8"))
        assert railway["deploy"]["healthcheckPath"] == "/_stcore/health"


class TestRuntimeDependencies:
    def test_every_top_level_import_of_the_app_is_declared(self):
        """A dependency that is only installed locally fails at deploy time."""
        requirements = (REPO_ROOT / "requirements.txt").read_text(encoding="utf-8").lower()
        declared = set(re.findall(r"^([a-z0-9][a-z0-9._-]+)", requirements, re.MULTILINE))
        # import name -> distribution name, where they differ
        for module, distribution in (
            ("streamlit", "streamlit"),
            ("PIL", "pillow"),
            ("pandas", "pandas"),
            ("anthropic", "anthropic"),
            ("requests", "requests"),
            ("reportlab", "reportlab"),
            ("pydantic", "pydantic"),
            ("docx", "python-docx"),
            ("pptx", "python-pptx"),
        ):
            assert distribution in declared, f"{module} is imported but {distribution} is not in requirements.txt"

    def test_python_version_is_pinned_for_the_builder(self):
        version = (REPO_ROOT / ".python-version").read_text(encoding="utf-8").strip()
        major, minor = (int(part) for part in version.split(".")[:2])
        assert (major, minor) >= (3, 11)
