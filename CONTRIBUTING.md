# Contributing to onedatafilerestclient

How to change the client. To use it, start from the [README](README.md).

## Setup

Clone the repo, or your fork of it when you plan a pull request (see
[Submitting a change](#submitting-a-change)). You need GNU make and
[uv](https://docs.astral.sh/uv/), which fetches a Python that fits when you
have none.

```bash
make sync     # create the .venv from uv.lock
make lint     # the formatting check, ruff's linter, and mypy
```

`make format` applies ruff's fixes and formats the code. `make help` lists
every target, the ones a release uses among them.

## Tests

Only the Onedata team can run the tests: they deploy images from
`docker.onedata.org`, which needs a login. Outside the team, `make lint` is
the check you can run.

The tests run against a live deployment: a Onezone and two Oneproviders, which
[one-env](https://github.com/onedata/one-env) deploys on Kubernetes from the
images that `tests/test_env_config.yaml` names. `ct_run.py`, in the repo's
root, deploys it and runs the tests in the container image
`docker.onedata.org/python_static_analyser:v9`. The tests need:

- a Kubernetes cluster that one-env deploys to, such as a minikube;
- Docker and `kubectl`;
- a `python3` on the `PATH` with `six` and PyYAML: `ct_run.py` and one-env
  run on it, outside the `.venv`;
- the submodules `bamboos`, the team's CI scripts that `ct_run.py` uses, and
  `one-env`. The repo's `.gitmodules` names them relative to the repo's
  remote, so a clone of the GitHub repo fetches them from GitHub.

```bash
make submodules              # fetch bamboos and one-env
make test                    # deploy, run the tests on Python 3.12, remove the deployment
make test TEST_PYTHON=3.10   # the same on another Python
make test-without-clean      # keep the deployment after the tests
./one-env/onenv clean        # remove a deployment that was kept
```

## Python 3.10

The client runs on Python 3.10 and newer, because Galaxy, which uses the
client, supports Python 3.10; the team's other Python repos start at 3.12. So
the code uses nothing that 3.10 lacks. `requires-python`, ruff's
`target-version`, and mypy's `python_version` in `pyproject.toml` are 3.10,
and the team's CI, a Bamboo plan, runs the tests on it.

## Versions

The version, `__version__` in `onedatafilerestclient/__init__.py`, is the
Onedata release's: a release sets it, and a change leaves it as it is.

## Submitting a change

The client is developed in Onedata's internal repository, which GitHub
mirrors. A change from outside the team comes through GitHub:

1. Fork the [repo](https://github.com/onedata/onedatafilerestclient) and
   create a branch from `develop`.
2. Make your change, and run `make format` and `make lint`.
3. Open a pull request against `develop`.

## Reporting issues

Open an
[issue on GitHub](https://github.com/onedata/onedatafilerestclient/issues) with
what you were doing, what happened instead, the steps to reproduce it, and the
versions of the client, of Onedata, and of Python.

## License

By contributing you agree that your contributions are licensed under the
[MIT license](LICENSE.txt).
