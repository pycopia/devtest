"""Simplify setting up a new Python virtual environment with additional packages for development.

Includes a base set of extra packages for Python development work.

    - setuptools -- package management and package building
    - wheel -- building wheel files
    - invoke -- meta tool for build, and other task, recipes
    - keyring -- secrets storage access for getting repo passwords
    - semver -- semantic versioning parser
    - jedi -- code introspection and REPL completions.
    - elicit -- Enhanced debugger
"""

import sys
import os
import venv
import subprocess


class CustomBuilder(venv.EnvBuilder):

    # You might call these meta-dependencies.
    ADDITIONAL_PACKAGES = ("pip", "setuptools", "setuptools_scm", "wheel", "invoke", "keyring",
                           "semver", "jedi", "elicit")

    def post_setup(self, context):
        print("Installing additional packages.")
        for pkgname in CustomBuilder.ADDITIONAL_PACKAGES:
            sys.stdout.write(f" {pkgname},")
            sys.stdout.flush()
            _pip_install(context, pkgname)
        sys.stdout.write("\b.\n")
        # Some of us have a development environment that requires PYTHONBIN to be set...
        activate_name = os.path.join(context.bin_path, "activate")
        print("Adding PYTHONBIN to activate scripts.")
        with open(activate_name, "a") as fo:
            fo.write(f'\nexport PYTHONBIN="{context.env_exe}"\n')
        activate_name = os.path.join(context.bin_path, "activate.csh")
        with open(activate_name, "a") as fo:
            fo.write(f'\nsetenv PYTHONBIN "{context.env_exe}"\n')


# install or upgrade a venv package.
def _pip_install(context, name):
    cmd = [context.env_exe, '-Im', 'pip', '--isolated', '--quiet', 'install', '--upgrade', name]
    subprocess.check_call(cmd)


def main(argv):
    """Create a Python virtual environment with additional packages installed.

    Usage:
        pyvenv <envdir>
    """

    # If PYTHONBIN is set, re-exec with that one.
    pythonbin = os.environ.get("PYTHONBIN")
    if pythonbin is not None:
        env = os.environ.copy()
        del env["PYTHONBIN"]
        newargv = [pythonbin] + argv
        print(f"Restarting with {pythonbin}.")
        return os.execve(pythonbin, newargv, env)

    envdir = argv[1] if len(argv) > 1 else None
    if not envdir:
        print(main.__doc__, file=sys.stderr)
        return 2
    builder = CustomBuilder(system_site_packages=False,
                            clear=False,
                            symlinks=True,
                            upgrade=False,
                            with_pip=True,
                            prompt=None)
    try:
        builder.create(envdir)
        print(f'Done. New venv in {envdir}. Be sure to "source {envdir}/bin/activate"')
    except Exception as err:
        print(err, file=sys.stderr)
        return 1
    return 0


def entry_point():
    sys.exit(main(sys.argv))


if __name__ == "__main__":
    entry_point()
