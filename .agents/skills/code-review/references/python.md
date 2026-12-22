# Python Review Checklist

Domain-specific review checklist for Python 3.12+ services, libraries, CLI
tools, and operator codebases across Canonical Identity Team repositories.

## Table of Contents

- [1. Modern Python 3.12+ Typing & Data Modeling](#1-modern-python-312-typing--data-modeling)
- [2. Error Handling, Control Flow & Resource Safety](#2-error-handling-control-flow--resource-safety)
- [3. Logging & Secret Redaction](#3-logging--secret-redaction)
- [4. Security & Input Validation](#4-security--input-validation)
- [5. Testing Quality (`pytest`)](#5-testing-quality-pytest)

---

## 1. Modern Python 3.12+ Typing & Data Modeling

- **Built-in generics & union syntax**: Prefer `list[str]`, `dict[str, Any]`,
  `X | None` over legacy `typing.List`, `typing.Dict`, `typing.Optional` in
  Python 3.10+ / 3.12+ codebases.
- **Explicit public signatures**: Public functions, methods, and class
  attributes should carry concrete parameter and return type annotations. Flag
  unjustified `Any` or blanket `# type: ignore` without an error code and
  reason.
- **Mutable default arguments (`🔴 BLOCKING`)**: Flag mutable defaults (`def f(x=[]):`,
  `def f(cfg={}):`) and mutable class attributes accidentally shared across
  instances; require `None` sentinel or `dataclasses.field(default_factory=...)`.
- **Immutable value objects**: Prefer `@dataclass(frozen=True, slots=True)` or
  validated Pydantic models for configuration, DTOs, and parsed external data.

## 2. Error Handling, Control Flow & Resource Safety

- **No silent exception swallowing**: Flag bare `except:` and broad
  `except Exception:` blocks that pass silently, return fallback values that
  mask bugs, or drop exception context (`raise NewError(...) from err`).
- **Narrow `try` blocks (EAFP)**: Keep `try` bodies minimal around the exact
  operation that can fail so unrelated `TypeError`/`KeyError`/`AttributeError`
  bugs are not misclassified as expected runtime errors.
- **Deterministic resource cleanup**: Files, network clients, DB sessions, and
  temporary directories must use context managers (`with` / `async with`),
  `ExitStack`, or `try...finally`.
- **Timeouts on external I/O**: HTTP requests (`requests`, `httpx`, `urllib`),
  subprocess calls (`subprocess.run`), and socket operations must set explicit
  timeouts — unbounded default timeouts can hang workers or hooks indefinitely.

## 3. Logging & Secret Redaction

- **Deferred logging formatting**: Standard `logging` calls (`logger.debug`,
  `info`, `warning`, `error`, `exception`) should use `%s` lazy interpolation
  (`logger.error("Failed to sync %s: %s", user_id, err)`) rather than f-strings
  or `.format()`, avoiding eager string allocation and complying with `ruff`
  `G004` where enabled.
- **Secret & PII hygiene (`🔴 BLOCKING` when exposed)**: Never log passwords,
  bearer tokens, cookies, OIDC/SAML assertions, Juju secret payloads, private
  keys, or raw request headers/bodies containing credentials — including inside
  `repr()` of dataclasses/models (mark secret fields `repr=False` or
  `SecretStr`).

## 4. Security & Input Validation

- **Command & code injection (`🔴 BLOCKING`)**:
  - Flag `subprocess.*(..., shell=True)` when any part of the command derives
    from external input, config, or filenames.
  - Flag `eval()`, `exec()`, `pickle.loads()`, and `yaml.load()` without
    `SafeLoader` (`yaml.safe_load`).
- **SQL & URL/template construction**: Require parameterized SQL queries (never
  f-string SQL), `urllib.parse` / `yarl` URL encoding, and Jinja2 autoescaping
  or strict input validation when rendering untrusted values.
- **Path traversal & tempfile safety**: Validate user-supplied paths with
  `Path.resolve()` + containment checks (`is_relative_to`), and use `tempfile`
  APIs instead of predictable `/tmp/...` paths.
- **Cryptography & token comparison**: Use `secrets` (not `random`) for token
  or nonce generation and `hmac.compare_digest` for secret/signature checks.
- **License header compliance**: If the repository enforces Canonical copyright
  headers (for example `ruff` rule `CPY` in `pyproject.toml`), verify newly
  added `.py` files include the expected `# Copyright <YEAR> Canonical Ltd.`
  header so CI does not fail.

## 5. Testing Quality (`pytest`)

- **Behavior over wiring**: Unit tests must assert observable outputs, state
  changes, or raised exceptions (`pytest.raises(SpecificError, match=...)`)
  rather than only asserting mock call counts on internal helpers.
- **Error-path & boundary coverage**: Verify new branches (empty inputs, HTTP
  4xx/5xx, malformed payloads, permission denials, timeouts) have deterministic
  tests.
- **Test isolation**: Flag tests that mutate global environment variables,
  module singletons, or the real filesystem without `monkeypatch` or `tmp_path`.
